"""Collector status, worker leases, and dashboard snapshot read-model mixin."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    CALENDAR_SOURCE,
    last_completed_minute,
    session_for,
    to_market_time,
)
from core.paper_trading.sizing import open_risk, stop_risk
from core.paper_trading.universe import SEED_UNIVERSE, UNIVERSE_AS_OF, UNIVERSE_SOURCE

from .schema import (
    LeaseRenewalResult,
    STALE_AFTER_MINUTES,
    _GUARDRAIL_NOTE,
    bar_key,
    iso_time,
    market_day,
)


class LeasesSnapshotMixin:
    """Collector telemetry, single-writer worker leases, and API snapshot assembly."""

    def record_gap(
        self, reason: str, symbol: str | None = None,
        start_at: str | None = None, end_at: str | None = None,
    ) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO gaps(symbol,start_at,end_at,reason,created_at) VALUES(?,?,?,?,?)",
                (symbol, start_at, end_at, reason, iso_time(self.now())),
            )

    def update_collector_status(self, **values) -> None:
        allowed = {
            "collector_running", "connected", "provider", "last_trade_at",
            "last_bar_at", "error", "market_status",
        }
        update = {key: value for key, value in values.items() if key in allowed}
        update["updated_at"] = iso_time(self.now())
        assignments = ",".join(f"{key}=?" for key in update)
        with self._connect() as db:
            db.execute(
                f"UPDATE collector_status SET {assignments} WHERE id=1", tuple(update.values())
            )

    # The lease guards against two live processes, so it always uses real time.

    def acquire_lease(self, owner: str, ttl_seconds: int = 60) -> bool:
        with self._transaction() as db:
            now = self._wall_time()
            row = db.execute("SELECT owner,expires_at FROM worker_lease WHERE id=1").fetchone()
            if row and row["expires_at"] > now and row["owner"] != owner:
                return False
            db.execute(
                """INSERT INTO worker_lease(id,owner,expires_at,heartbeat_at) VALUES(1,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,
                   expires_at=excluded.expires_at,heartbeat_at=excluded.heartbeat_at""",
                (owner, now + ttl_seconds, iso_time(self.now())),
            )
        return True

    def renew_lease(self, owner: str, ttl_seconds: int = 60) -> LeaseRenewalResult:
        with self._transaction() as db:
            now = self._wall_time()
            row = db.execute(
                "SELECT owner, expires_at, heartbeat_at FROM worker_lease WHERE id=1"
            ).fetchone()
            if row is None:
                return LeaseRenewalResult(
                    status="missing",
                    expected_owner=owner,
                    current_owner=None,
                    previous_expires_at=None,
                    previous_heartbeat_at=None,
                    now=now,
                    expired_by_seconds=None,
                )
            previous_expires_at = float(row["expires_at"])
            previous_heartbeat_at = row["heartbeat_at"]
            if row["owner"] != owner:
                return LeaseRenewalResult(
                    status="stolen",
                    expected_owner=owner,
                    current_owner=row["owner"],
                    previous_expires_at=previous_expires_at,
                    previous_heartbeat_at=previous_heartbeat_at,
                    now=now,
                    expired_by_seconds=now - previous_expires_at,
                )
            expired = previous_expires_at <= now
            db.execute(
                """UPDATE worker_lease SET expires_at=?, heartbeat_at=?
                   WHERE id=1 AND owner=?""",
                (now + ttl_seconds, iso_time(self.now()), owner),
            )
            if expired:
                return LeaseRenewalResult(
                    status="reclaimed_after_expiry",
                    expected_owner=owner,
                    current_owner=owner,
                    previous_expires_at=previous_expires_at,
                    previous_heartbeat_at=previous_heartbeat_at,
                    now=now,
                    expired_by_seconds=now - previous_expires_at,
                )
            return LeaseRenewalResult(
                status="renewed",
                expected_owner=owner,
                current_owner=owner,
                previous_expires_at=previous_expires_at,
                previous_heartbeat_at=previous_heartbeat_at,
                now=now,
                expired_by_seconds=0.0,
            )

    def release_lease(self, owner: str) -> bool:
        with self._connect() as db:
            cursor = db.execute("DELETE FROM worker_lease WHERE id=1 AND owner=?", (owner,))
        return cursor.rowcount == 1

    def start_worker_run(self, run_id: str) -> None:
        with self._connect() as db:
            db.execute(
                """INSERT INTO worker_runs
                   (run_id,strategy_version,started_at,status,slippage_rate,commission_rate)
                   VALUES(?,?,?,'running',?,?)""",
                (run_id, c.STRATEGY_VERSION, iso_time(self.now()), c.SLIPPAGE_RATE,
                 c.COMMISSION_RATE),
            )

    def finish_worker_run(self, run_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as db:
            db.execute(
                """UPDATE worker_runs SET stopped_at=?,status=?,error=?
                   WHERE run_id=? AND status='running'""",
                (iso_time(self.now()), status, error, run_id),
            )

    # Read model for the API

    @staticmethod
    def _latest_check(db: sqlite3.Connection) -> tuple[dict | None, list[dict]]:
        cycle = db.execute("SELECT * FROM cycles ORDER BY bar_at DESC LIMIT 1").fetchone()
        if not cycle:
            return None, []
        rows = db.execute(
            """SELECT * FROM check_signals WHERE bar_at=?
               ORDER BY rank IS NULL, rank, symbol""",
            (cycle["bar_at"],),
        ).fetchall()
        signals = [
            {
                "rank": row["rank"],
                "symbol": row["symbol"],
                "score": None if row["score"] is None else round(row["score"], 6),
                "label": row["label"],
                "why": row["why"],
                "flags": [
                    {"severity": item["severity"], "message": item["message"]}
                    for item in json.loads(row["flags_json"])
                ],
                "bar_at": row["bar_at"],
                # Aliases for the pre-v3 dashboard table.
                "decision": row["label"],
                "reason": row["why"],
            }
            for row in rows
        ]
        return dict(cycle), signals

    def _stale_symbols(self, latest: Mapping[str, str | None], symbols: Sequence[str]) -> list[str]:
        """Symbols without a recent bar. Empty outside the regular session."""
        last = last_completed_minute(self.now())
        session = session_for(last.date())
        window = timedelta(minutes=STALE_AFTER_MINUTES)
        if not session or not session.open_at + window <= last < session.close_at:
            return []
        oldest = bar_key(last - window)
        return [symbol for symbol in symbols if (latest.get(symbol) or "") < oldest]

    def get_snapshot(self) -> dict:
        now = self.now()
        with self._connect() as db:
            db.execute("BEGIN")  # one consistent read
            account = db.execute("SELECT * FROM account WHERE id=1").fetchone()
            collector = db.execute("SELECT * FROM collector_status WHERE id=1").fetchone()
            watch_rows = db.execute("SELECT * FROM universe ORDER BY symbol").fetchall()
            position_rows = db.execute("SELECT * FROM positions ORDER BY symbol").fetchall()
            trades_rows = db.execute(
                "SELECT * FROM trades ORDER BY created_at DESC LIMIT 100"
            ).fetchall()
            equity_rows = db.execute(
                "SELECT * FROM equity ORDER BY timestamp DESC LIMIT 1000"
            ).fetchall()
            latest = {
                symbol: self._latest_bar(db, symbol)
                for symbol in {row["symbol"] for row in (*watch_rows, *position_rows)}
            }
            latest_at = {
                symbol: (row["timestamp"] if row else None) for symbol, row in latest.items()
            }
            cycle, signals = self._latest_check(db)
            gap_count = db.execute("SELECT COUNT(*) FROM gaps").fetchone()[0]
            collected_days = db.execute("SELECT COUNT(*) FROM collected_days").fetchone()[0]
            trading_days = db.execute("SELECT COUNT(*) FROM trading_days").fetchone()[0]
            complete_days = db.execute("SELECT COUNT(*) FROM complete_trading_days").fetchone()[0]
            metrics = self._cohort_metrics(db)
            cohort = db.execute("SELECT start_at FROM frozen_cohort WHERE id=1").fetchone()
            cohort_fills = (
                db.execute(
                    "SELECT COUNT(*) FROM fills WHERE created_at>=?", (cohort["start_at"],)
                ).fetchone()[0]
                if cohort else 0
            )
            metadata = {
                row["key"]: row["value"] for row in db.execute("SELECT key,value FROM metadata")
            }
            entries_today = self._entry_history(db, market_day(now))[0]

            positions = []
            held = self._positions(db)
            unrealized = positions_value = gross_exposure = 0.0
            for row, position in zip(position_rows, held, strict=True):
                symbol = row["symbol"]
                price = self._mark(db, row)
                liquidation = price * (1 - c.EXIT_COST_RATE)
                pnl = (liquidation - row["avg_entry_price"]) * row["quantity"]
                unrealized += pnl
                positions_value += liquidation * row["quantity"]
                gross_exposure += price * row["quantity"]
                opened = to_market_time(row["opened_at"])
                positions.append({
                    "symbol": symbol,
                    "quantity": row["quantity"],
                    "in_universe": symbol in SEED_UNIVERSE,
                    "out_of_universe": symbol not in SEED_UNIVERSE,
                    "legacy": symbol not in SEED_UNIVERSE,
                    "avg_entry_price": row["avg_entry_price"],
                    "market_price": price,
                    "unrealized_pnl": pnl,
                    "sector": row["sector"],
                    "last_bar_at": latest_at.get(symbol),
                    "risk_method": (
                        "Stop fixed at entry from recent volatility; not a guaranteed price"
                    ),
                    "stop_fraction": row["stop_fraction"],
                    "stop_price": position.stop_price,
                    "estimated_stop_price": position.stop_price,
                    "estimated_stop_risk": stop_risk(position),
                    "opened_at": row["opened_at"],
                    "min_hold_until": iso_time(opened + timedelta(minutes=c.MIN_HOLD_MINUTES)),
                    "exit_requested": f"exit_requested:{symbol}" in metadata,
                })

            guardrails = self._guardrails(db, iso_time(now), persist=False)
            if self._data_loss_halt_active(db, market_day(now)):
                guardrails["entry_halted"] = True
                guardrails["status"] = "entry halted"
                guardrails["halt_reasons"].append("some price updates were lost today")
            guardrails["guardrail_note"] = _GUARDRAIL_NOTE
            lease = db.execute("SELECT expires_at FROM worker_lease WHERE id=1").fetchone()
            worker_alive = bool(lease and lease["expires_at"] > self._wall_time())
            latest_run = db.execute(
                """SELECT run_id,strategy_version,started_at,stopped_at,status,error
                   FROM worker_runs ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()
            latest_evaluation = db.execute(
                "SELECT timestamp FROM evaluation_snapshots ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()

        equity_now = account["cash"] + positions_value
        held_symbols = {item.symbol for item in held}
        collected = [
            row["symbol"] for row in watch_rows
            if row["active"] or row["symbol"] in held_symbols
        ]
        return {
            "account": {
                "cash": account["cash"],
                "equity": equity_now,
                "realized_pnl": account["realized_pnl"],
                "unrealized_pnl": unrealized,
                "starting_cash": self.starting_cash,
                "mode": "local_paper_simulation_only",
                "automation_enabled": bool(account["automation_enabled"]),
                "entry_halted": guardrails["entry_halted"],
                "strategy_version": metadata.get("strategy_version", c.STRATEGY_VERSION),
                "created_at": account["created_at"],
            },
            "data": {
                "data_loss_halt_enabled": metadata.get("data_loss_halt_enabled") != "0",
                "data_lost_today": metadata.get("data_lost_day") == market_day(now),
                "vwap_disabled_today": metadata.get("vwap_disabled_day") == market_day(now),
                "collector_running": worker_alive,
                "connected": bool(collector["connected"] and worker_alive),
                "provider": collector["provider"],
                "entitlement_note": (
                    "Finnhub WebSocket trade-feed entitlement and rate limits are unverified."
                ),
                "last_trade_at": collector["last_trade_at"],
                "last_bar_at": collector["last_bar_at"],
                "stale_symbols": self._stale_symbols(latest_at, collected),
                "gap_count": gap_count,
                "error": collector["error"],
                "market_status": collector["market_status"],
            },
            "watchlist": [
                {
                    "symbol": row["symbol"],
                    "active": bool(row["active"]),
                    "source": row["source"],
                    "added_at": row["added_at"],
                    "in_universe": row["symbol"] in SEED_UNIVERSE,
                    "out_of_universe": row["symbol"] not in SEED_UNIVERSE,
                    "legacy": row["symbol"] not in SEED_UNIVERSE,
                    "sector": row["sector"],
                    "last_price": latest[row["symbol"]]["close"] if latest[row["symbol"]] else None,
                    "last_bar_at": latest_at[row["symbol"]],
                }
                for row in watch_rows
            ],
            "positions": positions,
            "signals": signals,
            "latest_check": cycle,
            "risk_guardrails": {
                **guardrails,
                "entries_today": entries_today,
                "daily_entry_limit": c.MAX_NEW_ENTRIES_PER_DAY,
                "max_positions": c.MAX_POSITIONS,
                "stop_min_fraction": c.STOP_MIN_FRACTION,
                "stop_max_fraction": c.STOP_MAX_FRACTION,
                "max_position_stop_risk_fraction": c.MAX_POSITION_STOP_RISK_FRACTION,
                "max_portfolio_stop_risk_fraction": c.MAX_PORTFOLIO_STOP_RISK_FRACTION,
                "estimated_open_stop_risk": open_risk(tuple(held)),
                "method": (
                    "Volatility-scaled stop fixed at entry; size includes exit cost. "
                    "Execution at the stop price is not guaranteed."
                ),
            },
            "trades": [
                {
                    key: row[key]
                    for key in (
                        "id", "symbol", "side", "quantity", "price", "fees", "slippage",
                        "created_at", "net_pnl", "reason",
                    )
                }
                for row in trades_rows
            ],
            "equity": [
                {"timestamp": row["timestamp"], "equity": row["equity"], "cash": row["cash"]}
                for row in reversed(equity_rows)
            ],
            "evaluation": {
                "phase": "screening" if cohort else "operational_shakeout",
                "days_collected": collected_days,
                "trading_days_collected": trading_days,
                "closed_trades": metrics["closed_trades"],
                "complete_trading_days": complete_days,
                "strategy_metrics": metrics,
                "entry_halted": guardrails["entry_halted"],
                "risk_guardrails": guardrails,
                "target_days": [40, 60],
                "target_closed_trades": 100,
                "warning": (
                    "Simulation only; no profitability claim. The first five complete observed "
                    "trading dates are operations-only. Strategy evidence starts on a later "
                    "trading date, with a frozen universe and start equity. Screening targets "
                    "are 40-60+ future trading days and about 100 later closed trades. A "
                    "complete date requires the first and last regular-session minute bars."
                ),
                "total_fills": cohort_fills,
                "turnover": metrics["turnover"],
                "current_exposure": metrics["current_exposure"],
                "current_exposure_fraction": gross_exposure / equity_now if equity_now > 0 else 0,
                "max_drawdown": metrics["max_drawdown"],
                "max_drawdown_percent": metrics["max_drawdown_percent"],
                "strategy_label": metadata.get("strategy_label", c.STRATEGY_LABEL),
                "slippage_assumption_per_side": c.SLIPPAGE_RATE,
                "commission_rate": c.COMMISSION_RATE,
                "universe_as_of": metadata.get("universe_as_of", UNIVERSE_AS_OF),
                "universe_source": metadata.get("universe_source", UNIVERSE_SOURCE),
                "calendar_source": CALENDAR_SOURCE,
                "baselines": {
                    "cash": metrics.get("cash_comparator"),
                    "equal_weight_frozen_universe": metrics.get("equal_weight_comparator"),
                },
                "last_persisted_evaluation_at": (
                    latest_evaluation["timestamp"] if latest_evaluation else None
                ),
                "last_worker_run": dict(latest_run) if latest_run else None,
            },
        }
