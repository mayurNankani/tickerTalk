"""Marks, equity, loss guardrails, checks/outcomes, and cohort metrics mixin."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import risk_period_keys, to_market_time
from core.paper_trading.sizing import loss_limit_reached

from .schema import PaperTradingError, _GUARDRAIL_NOTE, bar_key, iso_time, market_day


class RiskMetricsMixin:
    """Position marks, equity snapshots, loss guardrails, check outcomes, and cohort metrics."""

    def _mark(self, db: sqlite3.Connection, position: sqlite3.Row) -> float:
        """Latest observed market price; the raw fill price until a newer bar exists."""
        latest = self._latest_bar(db, position["symbol"])
        if latest and to_market_time(latest["timestamp"]) + timedelta(minutes=1) > to_market_time(
            position["opened_at"]
        ):
            return float(latest["close"])
        return float(position["avg_entry_price"]) / (
            (1 + c.SLIPPAGE_RATE) * (1 + c.COMMISSION_RATE)
        )

    def _liquidation_equity(self, db: sqlite3.Connection) -> float:
        """Cash plus open positions at market less exit cost. Gains and losses both count."""
        cash = db.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"]
        return float(cash) + sum(
            row["quantity"] * self._mark(db, row) * (1 - c.EXIT_COST_RATE)
            for row in db.execute("SELECT * FROM positions").fetchall()
        )

    def liquidation_equity(self) -> float:
        with self._connect() as db:
            return self._liquidation_equity(db)

    def cash(self) -> float:
        with self._connect() as db:
            return float(db.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"])

    def _guardrails(self, db: sqlite3.Connection, timestamp: str, persist: bool) -> dict:
        daily_key, weekly_key = risk_period_keys(timestamp)
        equity = self._liquidation_equity(db)
        result = {}
        for period_type, period_key, limit in (
            ("daily", daily_key, c.DAILY_EQUITY_LOSS_LIMIT),
            ("weekly", weekly_key, c.WEEKLY_EQUITY_LOSS_LIMIT),
        ):
            if persist:
                db.execute(
                    """INSERT OR IGNORE INTO equity_loss_guardrails
                       (period_type,period_key,baseline_equity) VALUES(?,?,?)""",
                    (period_type, period_key, equity),
                )
            row = db.execute(
                """SELECT baseline_equity,breached_at FROM equity_loss_guardrails
                   WHERE period_type=? AND period_key=?""",
                (period_type, period_key),
            ).fetchone()
            baseline = float(row["baseline_equity"]) if row else None
            loss = max(0.0, (baseline - equity) / baseline) if baseline and baseline > 0 else 0.0
            breached_at = row["breached_at"] if row else None
            if persist and breached_at is None and loss_limit_reached(baseline, equity, limit):
                breached_at = timestamp
                db.execute(
                    """UPDATE equity_loss_guardrails SET breached_at=?,loss_fraction=?
                       WHERE period_type=? AND period_key=?""",
                    (timestamp, loss, period_type, period_key),
                )
            result[period_type] = {
                "period": period_key,
                "baseline_equity": baseline,
                "equity": equity,
                "loss_fraction": loss,
                "loss_limit": limit,
                "entry_halted": breached_at is not None,
                "breached_at": breached_at,
                "status": "entry halted" if breached_at else "active",
            }
        halted = [name for name, item in result.items() if item["entry_halted"]]
        return {
            "daily": result["daily"],
            "weekly": result["weekly"],
            "entry_halted": bool(halted),
            "status": "entry halted" if halted else "active",
            "halt_reasons": [f"{name} equity-loss limit reached" for name in halted],
        }

    def update_risk_guardrails(self, timestamp: str) -> dict:
        """Persist New York day and week baselines and latch loss halts."""
        with self._transaction() as db:
            return self._guardrails(db, timestamp, persist=True)

    def risk_guardrail_status(self, timestamp: str | None = None) -> dict:
        """Read persisted status for the current daily and weekly periods."""
        with self._connect() as db:
            status = self._guardrails(db, timestamp or iso_time(self.now()), persist=False)
        status["guardrail_note"] = _GUARDRAIL_NOTE
        return status

    def mark_data_lost(self, at: datetime) -> None:
        """Record today's data loss and cancel entries based on interrupted data."""
        with self._transaction() as db:
            self._set_metadata(db, "data_lost_day", market_day(at))
            self._cancel_buys(db, "Canceled: some price updates were lost")

    @classmethod
    def _data_loss_halt_active(cls, db: sqlite3.Connection, day: str) -> bool:
        return (
            cls._metadata(db, "data_loss_halt_enabled") != "0"
            and cls._metadata(db, "data_lost_day") == day
        )

    def set_data_loss_halt(self, enabled: bool) -> None:
        if not isinstance(enabled, bool):
            raise PaperTradingError("'enabled' must be a boolean.")
        with self._transaction() as db:
            previous = self._metadata(db, "data_loss_halt_enabled") != "0"
            if previous != enabled:
                self._mark_cohort_modified(db, "data-loss halt setting changed")
            self._set_metadata(db, "data_loss_halt_enabled", "1" if enabled else "0")
            if enabled and self._data_loss_halt_active(db, market_day(self.now())):
                self._cancel_buys(db, "Canceled: data-loss halt re-enabled")

    def data_lost(self, at: datetime) -> bool:
        with self._connect() as db:
            return self._data_loss_halt_active(db, market_day(at))

    def disable_vwap_today(self) -> None:
        day = market_day(self.now())
        with self._transaction() as db:
            if self._metadata(db, "vwap_disabled_day") != day:
                self._mark_cohort_modified(db, "VWAP rules disabled for one session")
            self._set_metadata(db, "vwap_disabled_day", day)

    def vwap_disabled(self, at: datetime) -> bool:
        with self._connect() as db:
            return self._metadata(db, "vwap_disabled_day") == market_day(at)

    # Checks, point-in-time features and later outcomes

    def check_exists(self, bar_at: str | datetime) -> bool:
        with self._connect() as db:
            return db.execute(
                "SELECT 1 FROM cycles WHERE bar_at=?", (bar_key(bar_at),)
            ).fetchone() is not None

    def record_check(
        self,
        cycle: Mapping,
        signals: Sequence[Mapping],
        outcomes: Sequence[Mapping],
        shadow_scores: Mapping[str, Mapping[str, float]],
        orders: Sequence[Mapping],
    ) -> bool:
        """Persist one check and its entry orders atomically; False if already recorded."""
        bar_at = cycle["bar_at"]
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM cycles WHERE bar_at=?", (bar_at,)).fetchone():
                return False
            self._insert(db, "cycles", cycle)
            for row in signals:
                self._insert(db, "check_signals", {"bar_at": bar_at, **row})
            for row in outcomes:
                self._insert(db, "outcomes", {"bar_at": bar_at, **row})
            for ranker_id, scores in shadow_scores.items():
                for symbol, score in scores.items():
                    self._insert(
                        db, "shadow_scores",
                        {"bar_at": bar_at, "symbol": symbol, "ranker_id": ranker_id,
                         "score": score},
                    )
            for order in orders:
                self._insert_order(db, side="BUY", code="entry", bar_at=bar_at, **order)
        return True

    @staticmethod
    def _insert(db: sqlite3.Connection, table: str, row: Mapping) -> None:
        # Table and column names come only from this package, never from user input.
        columns = ",".join(row)
        marks = ",".join("?" for _ in row)
        db.execute(f"INSERT INTO {table}({columns}) VALUES({marks})", tuple(row.values()))

    def resolve_outcomes(self, last_bar: str | datetime, resolved_at: datetime) -> None:
        """Label outcomes whose target bar is complete. Exact bar only; else missing."""
        cost = 2 * (c.SLIPPAGE_RATE + c.COMMISSION_RATE)
        with self._transaction() as db:
            due = db.execute(
                "SELECT * FROM outcomes WHERE status='pending' AND target_at<=?",
                (bar_key(last_bar),),
            ).fetchall()
            for row in due:
                bar = db.execute(
                    "SELECT close FROM bars WHERE symbol=? AND timestamp=?",
                    (row["symbol"], row["target_at"]),
                ).fetchone()
                end = bar["close"] if bar else None
                gross = end / row["reference_price"] - 1 if bar else None
                db.execute(
                    """UPDATE outcomes SET end_price=?,gross_return=?,net_return=?,status=?,
                       resolved_at=? WHERE bar_at=? AND symbol=? AND horizon=?""",
                    (
                        end, gross, gross - cost if bar else None,
                        "observed" if bar else "missing", iso_time(resolved_at),
                        row["bar_at"], row["symbol"], row["horizon"],
                    ),
                )

    # Equity history and evaluation

    def _snapshot_equity(self, db: sqlite3.Connection, timestamp: str) -> None:
        cash = db.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"]
        equity = self._liquidation_equity(db)
        db.execute(
            "INSERT OR REPLACE INTO equity(timestamp,equity,cash) VALUES(?,?,?)",
            (timestamp, equity, cash),
        )
        if db.execute("SELECT 1 FROM frozen_cohort WHERE id=1").fetchone():
            exposure = sum(
                row["quantity"] * self._mark(db, row)
                for row in db.execute("SELECT * FROM positions").fetchall()
            )
            db.execute(
                """INSERT OR REPLACE INTO cohort_equity(timestamp,equity,cash,exposure)
                   VALUES(?,?,?,?)""",
                (timestamp, equity, cash, exposure),
            )

    def record_equity(self, timestamp: str | None = None) -> None:
        with self._transaction() as db:
            self._snapshot_equity(db, timestamp or iso_time(self.now()))

    def record_evaluation(self, timestamp: str) -> None:
        with self._transaction() as db:
            cohort = db.execute("SELECT 1 FROM frozen_cohort WHERE id=1").fetchone()
            trading_days = db.execute("SELECT COUNT(*) FROM complete_trading_days").fetchone()[0]
            metrics = self._cohort_metrics(db)
            metrics.update({
                "strategy_version": c.STRATEGY_VERSION,
                "slippage_assumption_per_side": c.SLIPPAGE_RATE,
                "commission_rate": c.COMMISSION_RATE,
            })
            db.execute(
                """INSERT OR REPLACE INTO evaluation_snapshots
                   (timestamp,phase,trading_days,closed_trades,metrics_json)
                   VALUES(?,?,?,?,?)""",
                (
                    timestamp, "screening" if cohort else "operational_shakeout", trading_days,
                    metrics["closed_trades"], json.dumps(metrics, sort_keys=True),
                ),
            )

    def _maybe_freeze_cohort(
        self, db: sqlite3.Connection, session_date: str, timestamp: str
    ) -> None:
        if db.execute("SELECT 1 FROM frozen_cohort WHERE id=1").fetchone():
            return
        complete_days = db.execute(
            "SELECT COUNT(*) FROM complete_trading_days WHERE day<?", (session_date,)
        ).fetchone()[0]
        if complete_days < 5:
            return
        eligible = [
            row["symbol"]
            for row in db.execute("SELECT symbol FROM universe WHERE active=1 ORDER BY symbol")
        ]
        positions = [
            dict(row)
            for row in db.execute(
                "SELECT symbol,quantity,avg_entry_price,sector FROM positions ORDER BY symbol"
            )
        ]
        db.execute(
            """INSERT INTO frozen_cohort
               (id,start_at,start_equity,strategy_version,universe_json,initial_positions_json)
               VALUES(1,?,?,?,?,?)""",
            (
                timestamp, self._liquidation_equity(db), c.STRATEGY_VERSION,
                json.dumps(eligible), json.dumps(positions, sort_keys=True),
            ),
        )
        if self._metadata(db, "data_loss_halt_enabled") == "0":
            self._mark_cohort_modified(db, "data-loss halt disabled at cohort start")
        if self._metadata(db, "vwap_disabled_day") == session_date:
            self._mark_cohort_modified(db, "VWAP rules disabled at cohort start")
        self._snapshot_equity(db, timestamp)

    def _cohort_metrics(self, db: sqlite3.Connection) -> dict:
        cohort = db.execute("SELECT * FROM frozen_cohort WHERE id=1").fetchone()
        if not cohort:
            return {
                "available": False,
                "phase": "operational_shakeout",
                "note": (
                    "Operations-only: strategy evidence is unavailable until five complete "
                    "observed trading dates have passed and a later trading date begins."
                ),
                "closed_trades": 0,
                "trading_days": 0,
                "net_return": None,
                "max_drawdown": None,
                "max_drawdown_percent": None,
                "turnover": None,
                "average_exposure": None,
                "current_exposure": None,
            }
        start_at = cohort["start_at"]
        points = db.execute(
            "SELECT timestamp,equity,exposure FROM cohort_equity ORDER BY timestamp"
        ).fetchall()
        start_equity = float(cohort["start_equity"])
        closed_trades = db.execute(
            "SELECT COUNT(*) FROM trades WHERE side='SELL' AND created_at>=?", (start_at,)
        ).fetchone()[0]
        turnover = db.execute(
            "SELECT COALESCE(SUM(price*quantity),0) FROM trades WHERE created_at>=?", (start_at,)
        ).fetchone()[0]
        trading_days = db.execute(
            "SELECT COUNT(*) FROM complete_trading_days WHERE day>?", (market_day(start_at),)
        ).fetchone()[0]
        values = [float(row["equity"]) for row in points]
        peak = start_equity
        drawdown = 0.0
        drawdown_percent = 0.0
        for equity in values:
            peak = max(peak, equity)
            drop = max(0.0, peak - equity)
            drawdown = max(drawdown, drop)
            if peak > 0:
                drawdown_percent = max(drawdown_percent, drop / peak)
        end_at = points[-1]["timestamp"] if points else start_at
        has_period = len(points) > 1 and end_at > start_at
        end_equity = values[-1] if values else start_equity
        current_exposure = float(points[-1]["exposure"]) if points else 0.0
        average_exposure = (
            sum(float(row["exposure"]) for row in points) / len(points) if points else 0.0
        )
        fixed_universe = json.loads(cohort["universe_json"])
        benchmark_returns = []
        for symbol in fixed_universe:
            first = db.execute(
                """SELECT timestamp,close FROM bars WHERE symbol=? AND timestamp>=?
                   ORDER BY timestamp LIMIT 1""",
                (symbol, start_at),
            ).fetchone()
            last = db.execute(
                """SELECT timestamp,close FROM bars WHERE symbol=? AND timestamp<=?
                   ORDER BY timestamp DESC LIMIT 1""",
                (symbol, end_at),
            ).fetchone()
            if first and last and first["timestamp"] <= last["timestamp"]:
                # Match the strategy's entry and liquidation costs.
                benchmark_returns.append(
                    float(last["close"]) * (1 - c.SLIPPAGE_RATE)
                    / (float(first["close"]) * (1 + c.SLIPPAGE_RATE)) - 1
                )
        coverage = len(benchmark_returns)
        benchmark_return = sum(benchmark_returns) / coverage if coverage else None
        return {
            "available": has_period,
            "phase": "screening",
            "start_at": start_at,
            "end_at": end_at,
            "start_equity": start_equity,
            "end_equity": end_equity if has_period else None,
            "net_return": (
                end_equity / start_equity - 1 if has_period and start_equity else None
            ),
            "max_drawdown": drawdown if has_period else None,
            "max_drawdown_percent": drawdown_percent if has_period else None,
            "turnover": float(turnover),
            "average_exposure": average_exposure,
            "current_exposure": current_exposure,
            "closed_trades": closed_trades,
            "trading_days": trading_days,
            "fixed_universe": fixed_universe,
            "initial_positions": json.loads(cohort["initial_positions_json"]),
            "cohort_modified": bool(cohort["modified"]),
            "modified_reason": cohort["modified_reason"],
            "strategy_version": cohort["strategy_version"],
            "cash_comparator": {
                "return": 0.0 if has_period else None,
                "start_at": start_at,
                "end_at": end_at,
                "note": "Uninvested cash; no interest assumed and no transaction costs.",
            },
            "equal_weight_comparator": {
                "available": benchmark_return is not None and has_period,
                "return": benchmark_return if has_period else None,
                "covered_symbols": coverage,
                "universe_size": len(fixed_universe),
                "coverage_complete": coverage == len(fixed_universe),
                "start_at": start_at,
                "end_at": end_at,
                "cost_per_side": c.SLIPPAGE_RATE,
                "note": (
                    "Fractional-share buy-and-hold of the fixed eligible universe; per-side "
                    "conservative cost applied at entry and exit. Forward-only prices use each "
                    "symbol's first observation on/after cohort start and last observation by "
                    "cohort end. Coverage is incomplete unless every frozen symbol is covered."
                ),
            },
            "screening_target": {
                "trading_days": [40, 60],
                "closed_trades": 100,
                "screening_only": True,
                "target_reached": trading_days >= 40 and closed_trades >= 100,
                "note": "Targets are screening thresholds, not profitability claims.",
            },
            "cost_assumption_per_side": c.SLIPPAGE_RATE,
            "commission_rate": c.COMMISSION_RATE,
            "note": (
                "Forward-only simulated net equity; position marks are at market less exit "
                "cost and fills include adverse execution costs. No profitability claim is "
                "made. Initial shakeout holdings, if any, are listed separately."
            ),
        }
