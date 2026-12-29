"""Durable SQLite storage for the local paper-trading simulation.

This adapter persists state and applies already-decided fills. Entry, exit, ranking and
sizing rules live in ``core.paper_trading``; the application layer calls them.

Time is injected through ``clock`` so behaviour never depends on the wall clock in tests.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    CALENDAR_SOURCE,
    last_completed_minute,
    risk_period_keys,
    session_for,
    to_market_time,
)
from core.paper_trading.models import Position
from core.paper_trading.paths import resolve_db_path
from core.paper_trading.sizing import SizingResult, loss_limit_reached, open_risk, stop_risk
from core.paper_trading.universe import (
    MAX_SYMBOLS,
    SEED_UNIVERSE,
    UNIVERSE_AS_OF,
    UNIVERSE_SOURCE,
)

SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?$")
SCHEMA_VERSION = 3
# A held position's newest bar must end within this long of a buy's observed trade.
MARK_FRESHNESS = timedelta(seconds=180)
STALE_AFTER_MINUTES = 3
_MAX_MODIFIED_REASONS = 5
_GUARDRAIL_NOTE = (
    "Risk limits are simulation guardrails, not guarantees; exits use the first "
    "subsequent observed trade and can execute beyond a threshold."
)

_SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    cash REAL NOT NULL,
    realized_pnl REAL NOT NULL DEFAULT 0,
    automation_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS universe (
    symbol TEXT PRIMARY KEY,
    active INTEGER NOT NULL,
    source TEXT NOT NULL,
    added_at TEXT NOT NULL,
    sector TEXT,
    snapshot_date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    trade_value REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(symbol, timestamp)
);
CREATE INDEX IF NOT EXISTS bars_time_idx ON bars(timestamp);
CREATE TABLE IF NOT EXISTS collected_days (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS trading_days (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS complete_trading_days (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS session_observations (
    day TEXT PRIMARY KEY,
    observed_open INTEGER NOT NULL DEFAULT 0,
    observed_close INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    code TEXT NOT NULL,
    reason TEXT NOT NULL,
    bar_at TEXT,
    created_at TEXT NOT NULL,
    filled_at TEXT,
    cancel_reason TEXT,
    details_json TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS orders_one_pending_idx
    ON orders(symbol) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS fills (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(id),
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    price REAL NOT NULL,
    fees REAL NOT NULL,
    slippage REAL NOT NULL,
    created_at TEXT NOT NULL,
    session_date TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS fills_day_idx ON fills(session_date, side);
CREATE INDEX IF NOT EXISTS fills_time_idx ON fills(created_at);
CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    price REAL NOT NULL,
    fees REAL NOT NULL,
    slippage REAL NOT NULL,
    created_at TEXT NOT NULL,
    net_pnl REAL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trades_time_idx ON trades(created_at);
CREATE TABLE IF NOT EXISTS positions (
    symbol TEXT PRIMARY KEY,
    quantity REAL NOT NULL,
    avg_entry_price REAL NOT NULL,
    sector TEXT,
    stop_fraction REAL NOT NULL,
    opened_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS equity (
    timestamp TEXT PRIMARY KEY,
    equity REAL NOT NULL,
    cash REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS equity_loss_guardrails (
    period_type TEXT NOT NULL,
    period_key TEXT NOT NULL,
    baseline_equity REAL NOT NULL,
    breached_at TEXT,
    loss_fraction REAL,
    PRIMARY KEY(period_type, period_key)
);
CREATE TABLE IF NOT EXISTS collector_status (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    collector_running INTEGER NOT NULL DEFAULT 0,
    connected INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT 'Finnhub WebSocket',
    last_trade_at TEXT,
    last_bar_at TEXT,
    error TEXT,
    market_status TEXT NOT NULL DEFAULT 'Unknown',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT,
    start_at TEXT,
    end_at TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_lease (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    owner TEXT NOT NULL,
    expires_at REAL NOT NULL,
    heartbeat_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_runs (
    run_id TEXT PRIMARY KEY,
    strategy_version TEXT NOT NULL,
    started_at TEXT NOT NULL,
    stopped_at TEXT,
    status TEXT NOT NULL,
    error TEXT,
    slippage_rate REAL NOT NULL,
    commission_rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluation_snapshots (
    timestamp TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    trading_days INTEGER NOT NULL,
    closed_trades INTEGER NOT NULL,
    metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS frozen_cohort (
    id INTEGER PRIMARY KEY CHECK(id=1),
    start_at TEXT NOT NULL,
    start_equity REAL NOT NULL,
    strategy_version TEXT NOT NULL,
    universe_json TEXT NOT NULL,
    initial_positions_json TEXT NOT NULL,
    modified INTEGER NOT NULL DEFAULT 0,
    modified_reason TEXT
);
CREATE TABLE IF NOT EXISTS cohort_equity (
    timestamp TEXT PRIMARY KEY,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    exposure REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cycles (
    bar_at TEXT PRIMARY KEY,
    session_date TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    status_label TEXT NOT NULL,
    reason TEXT NOT NULL,
    covered INTEGER NOT NULL,
    required INTEGER NOT NULL,
    watched INTEGER NOT NULL,
    breadth_above_vwap REAL NOT NULL,
    ranker_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS check_signals (
    bar_at TEXT NOT NULL REFERENCES cycles(bar_at),
    symbol TEXT NOT NULL,
    rank INTEGER,
    score REAL,
    qualifies INTEGER NOT NULL,
    selected INTEGER NOT NULL,
    sector TEXT,
    label TEXT NOT NULL,
    why TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    features_json TEXT,
    feature_schema_version TEXT NOT NULL,
    reference_price REAL,
    PRIMARY KEY(bar_at, symbol)
);
CREATE TABLE IF NOT EXISTS outcomes (
    bar_at TEXT NOT NULL REFERENCES cycles(bar_at),
    symbol TEXT NOT NULL,
    horizon TEXT NOT NULL,
    target_at TEXT,
    reference_price REAL,
    end_price REAL,
    gross_return REAL,
    net_return REAL,
    status TEXT NOT NULL,
    resolved_at TEXT,
    PRIMARY KEY(bar_at, symbol, horizon)
);
CREATE INDEX IF NOT EXISTS outcomes_due_idx ON outcomes(status, target_at);
CREATE TABLE IF NOT EXISTS shadow_scores (
    bar_at TEXT NOT NULL REFERENCES cycles(bar_at),
    symbol TEXT NOT NULL,
    ranker_id TEXT NOT NULL,
    score REAL NOT NULL,
    PRIMARY KEY(bar_at, symbol, ranker_id)
);
PRAGMA user_version = {SCHEMA_VERSION};
COMMIT;
"""


class PaperTradingError(ValueError):
    """Expected invalid user action or unavailable simulation constraint."""


class SchemaVersionError(PaperTradingError):
    """The configured database was not created by this version and is left untouched."""


@dataclass(frozen=True)
class LeaseRenewalResult:
    """Outcome of attempting to renew the single-writer SQLite worker lease."""

    status: str
    expected_owner: str
    current_owner: str | None
    previous_expires_at: float | None
    previous_heartbeat_at: str | None
    now: float
    expired_by_seconds: float | None

    @property
    def ok(self) -> bool:
        return self.status in {"renewed", "reclaimed_after_expiry"}

    def __bool__(self) -> bool:
        return self.ok


@dataclass(frozen=True)
class FillContext:
    """State read inside the buy transaction, for the application to judge the fill."""

    details: dict
    symbol: str
    automation_enabled: bool
    symbol_active: bool
    data_lost: bool
    daily_loss_halted: bool
    weekly_loss_halted: bool
    held_symbols: frozenset[str]
    entries_today: int
    cash: float
    marks_fresh: bool


def iso_time(value: datetime) -> str:
    """Fixed-width UTC text, so stored instants compare correctly as strings."""
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def bar_key(value: str | datetime) -> str:
    """Canonical UTC text for a bar label."""
    return to_market_time(value).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def market_day(value: str | datetime) -> str:
    return to_market_time(value).date().isoformat()


class PaperTradingRepository:
    def __init__(
        self,
        db_path: str | None = None,
        starting_cash: float = 1000.0,
        clock: Callable[[], datetime] | None = None,
    ):
        self.db_path = resolve_db_path(db_path)
        self.starting_cash = float(starting_cash)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._init_lock = threading.Lock()
        self._check_schema()
        self._initialize()

    def now(self) -> datetime:
        return self._clock().astimezone(timezone.utc)

    @contextmanager
    def _connect(self):
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _transaction(self):
        """Commit on success; an exception closes the connection, which rolls back."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.commit()

    def _check_schema(self) -> None:
        """Refuse, without writing, a database made by another schema."""
        if not os.path.exists(self.db_path) or os.path.getsize(self.db_path) == 0:
            return
        message = (
            f"The database at {self.db_path} was not created by this version of paper "
            "trading (it uses an older or unknown format). It has not been changed. Point "
            "PAPER_TRADING_DB_PATH at a new file, or unset it to use the default."
        )
        try:
            connection = sqlite3.connect(
                f"{Path(self.db_path).as_uri()}?mode=ro", uri=True, timeout=10
            )
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                tables = connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                ).fetchone()[0]
            finally:
                connection.close()
        except sqlite3.OperationalError:
            raise
        except sqlite3.DatabaseError as exc:
            raise SchemaVersionError(message) from exc
        if version != SCHEMA_VERSION and (version != 0 or tables):
            raise SchemaVersionError(message)

    def _initialize(self) -> None:
        with self._init_lock:
            with self._connect() as db:
                db.execute("PRAGMA journal_mode = WAL")
                db.executescript(_SCHEMA)
            with self._transaction() as db:
                self._seed(db)
                self._reconcile_universe(db)

    def _seed(self, db: sqlite3.Connection) -> None:
        now = iso_time(self.now())
        db.execute(
            """INSERT OR IGNORE INTO account(id, cash, automation_enabled, created_at)
               VALUES(1, ?, 1, ?)""",
            (self.starting_cash, now),
        )
        db.execute(
            """INSERT INTO equity(timestamp,equity,cash)
               SELECT created_at,cash,cash FROM account WHERE id=1
               AND NOT EXISTS (SELECT 1 FROM equity)"""
        )
        db.execute(
            "INSERT OR IGNORE INTO collector_status(id, updated_at) VALUES(1, ?)", (now,)
        )
        for key, value in (
            ("strategy_version", c.STRATEGY_VERSION),
            ("strategy_label", c.STRATEGY_LABEL),
            ("commission_rate", str(c.COMMISSION_RATE)),
            ("slippage_rate", str(c.SLIPPAGE_RATE)),
            ("universe_as_of", UNIVERSE_AS_OF),
            ("universe_source", UNIVERSE_SOURCE),
        ):
            self._set_metadata(db, key, value)
        for symbol, sector in SEED_UNIVERSE.items():
            db.execute(
                """INSERT OR IGNORE INTO universe
                   (symbol, active, source, added_at, sector, snapshot_date)
                   VALUES(?, 1, ?, ?, ?, ?)""",
                (symbol, f"S&P-derived seed ({UNIVERSE_AS_OF})", now, sector, UNIVERSE_AS_OF),
            )
        cohort = db.execute("SELECT strategy_version FROM frozen_cohort WHERE id=1").fetchone()
        if cohort and cohort["strategy_version"] != c.STRATEGY_VERSION:
            self._mark_cohort_modified(
                db,
                f"strategy version changed from {cohort['strategy_version']} "
                f"to {c.STRATEGY_VERSION}",
            )

    def _reconcile_universe(self, db: sqlite3.Connection) -> None:
        """Stop entries for symbols no longer supported; queue exits for any held."""
        unsupported = [
            row["symbol"]
            for row in db.execute("SELECT symbol FROM universe WHERE active=1")
            if row["symbol"] not in SEED_UNIVERSE
        ]
        for symbol in unsupported:
            db.execute("UPDATE universe SET active=0 WHERE symbol=?", (symbol,))
        canceled = 0
        for row in db.execute(
            "SELECT id,symbol FROM orders WHERE status='pending' AND side='BUY'"
        ).fetchall():
            if row["symbol"] not in SEED_UNIVERSE:
                canceled += self._cancel(db, row["id"], "Canceled: stock is no longer supported")
        requested = 0
        for row in db.execute("SELECT symbol FROM positions").fetchall():
            key = f"exit_requested:{row['symbol']}"
            if row["symbol"] not in SEED_UNIVERSE and not self._metadata(db, key):
                self._set_metadata(db, key, iso_time(self.now()))
                requested += 1
        if unsupported or canceled or requested:
            self._mark_cohort_modified(
                db,
                "unsupported stocks removed, entries canceled and open positions queued for exit",
            )

    @staticmethod
    def _metadata(db: sqlite3.Connection, key: str) -> str | None:
        row = db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    @staticmethod
    def _set_metadata(db: sqlite3.Connection, key: str, value: str) -> None:
        db.execute(
            """INSERT INTO metadata(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
            (key, value),
        )

    @staticmethod
    def _mark_cohort_modified(db: sqlite3.Connection, reason: str) -> None:
        """Keep only the last few distinct reasons so the text cannot grow without bound."""
        row = db.execute("SELECT modified_reason FROM frozen_cohort WHERE id=1").fetchone()
        if not row:
            return
        reasons = row["modified_reason"].split("; ") if row["modified_reason"] else []
        reasons = [item for item in reasons if item != reason] + [reason]
        db.execute(
            "UPDATE frozen_cohort SET modified=1, modified_reason=? WHERE id=1",
            ("; ".join(reasons[-_MAX_MODIFIED_REASONS:]),),
        )

    # Watchlist and automation

    def add_symbol(self, symbol: str) -> dict:
        symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
        if len(symbol) > 10 or not SYMBOL_PATTERN.fullmatch(symbol):
            raise PaperTradingError(
                "Symbol must be a valid ticker of at most 10 characters (for example AAPL or BRK.B)."
            )
        if symbol not in SEED_UNIVERSE:
            raise PaperTradingError(
                f"{symbol} is not in the supported {MAX_SYMBOLS}-stock S&P-derived universe "
                f"(as of {UNIVERSE_AS_OF}). Choose a symbol from the listed universe."
            )
        with self._transaction() as db:
            row = db.execute("SELECT * FROM universe WHERE symbol=?", (symbol,)).fetchone()
            if row and row["active"]:
                raise PaperTradingError(f"{symbol} is already on the watchlist.")
            count = db.execute("SELECT COUNT(*) FROM universe WHERE active=1").fetchone()[0]
            if count >= MAX_SYMBOLS:
                raise PaperTradingError(
                    f"Watchlist is limited to {MAX_SYMBOLS} active symbols; remove one before adding another."
                )
            now = iso_time(self.now())
            if row:
                db.execute(
                    "UPDATE universe SET active=1, source='user', added_at=? WHERE symbol=?",
                    (now, symbol),
                )
            else:
                db.execute(
                    """INSERT INTO universe(symbol,active,source,added_at,sector,snapshot_date)
                       VALUES(?, 1, 'user', ?, ?, ?)""",
                    (symbol, now, SEED_UNIVERSE[symbol], UNIVERSE_AS_OF),
                )
            self._mark_cohort_modified(db, f"watchlist changed: added {symbol}")
            return dict(db.execute("SELECT * FROM universe WHERE symbol=?", (symbol,)).fetchone())

    def remove_symbol(self, symbol: str) -> None:
        symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
        if len(symbol) > 10 or not SYMBOL_PATTERN.fullmatch(symbol):
            raise PaperTradingError("Invalid ticker symbol.")
        with self._transaction() as db:
            row = db.execute("SELECT active FROM universe WHERE symbol=?", (symbol,)).fetchone()
            if not row or not row["active"]:
                raise PaperTradingError(f"{symbol} is not on the active watchlist.")
            db.execute("UPDATE universe SET active=0 WHERE symbol=?", (symbol,))
            db.execute(
                """UPDATE orders SET status='canceled', cancel_reason=?
                   WHERE symbol=? AND side='BUY' AND status='pending'""",
                ("Canceled: removed from watchlist", symbol),
            )
            self._mark_cohort_modified(db, f"watchlist changed: removed {symbol}")
            # A removal must not strand an open long position.
            if db.execute("SELECT 1 FROM positions WHERE symbol=?", (symbol,)).fetchone():
                self._set_metadata(db, f"exit_requested:{symbol}", iso_time(self.now()))

    def set_automation(self, enabled: bool) -> None:
        with self._transaction() as db:
            previous = db.execute("SELECT automation_enabled FROM account WHERE id=1").fetchone()[0]
            if bool(previous) != bool(enabled):
                self._mark_cohort_modified(db, "automation setting changed")
            db.execute("UPDATE account SET automation_enabled=? WHERE id=1", (int(enabled),))
            if not enabled:
                self._cancel_buys(db, "Canceled: automatic entries turned off")

    def automation_enabled(self) -> bool:
        with self._connect() as db:
            return bool(db.execute("SELECT automation_enabled FROM account WHERE id=1").fetchone()[0])

    def list_active_symbols(self) -> list[str]:
        with self._connect() as db:
            rows = db.execute("SELECT symbol FROM universe WHERE active=1 ORDER BY symbol")
            return [row["symbol"] for row in rows]

    def list_collection_symbols(self) -> list[str]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT symbol FROM universe WHERE active=1
                   UNION SELECT symbol FROM positions ORDER BY symbol"""
            )
            return [row["symbol"] for row in rows]

    def watchlist_sectors(self) -> dict[str, str | None]:
        with self._connect() as db:
            rows = db.execute("SELECT symbol,sector FROM universe WHERE active=1 ORDER BY symbol")
            return {row["symbol"]: row["sector"] for row in rows}

    def exit_requests(self) -> set[str]:
        with self._connect() as db:
            rows = db.execute("SELECT key FROM metadata WHERE key LIKE 'exit_requested:%'")
            return {row["key"].split(":", 1)[1] for row in rows}

    def has_exit_request(self, symbol: str) -> bool:
        return symbol in self.exit_requests()

    # Bars

    def store_bar(self, symbol: str, bar: dict) -> None:
        """Insert once: a later duplicate can never amend a stored bar."""
        try:
            instant = to_market_time(bar["timestamp"])
            values = {key: float(bar[key]) for key in ("open", "high", "low", "close", "volume")}
            trade_value = float(bar.get("trade_value", values["close"] * values["volume"]))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise PaperTradingError("Completed bar has invalid timestamp or OHLCV values.") from exc
        if (
            any(not math.isfinite(value) for value in (*values.values(), trade_value))
            or min(values["open"], values["high"], values["low"], values["close"]) <= 0
            or values["volume"] < 0
            or trade_value < 0
            or values["high"] < max(values["open"], values["low"], values["close"])
            or values["low"] > min(values["open"], values["high"], values["close"])
        ):
            raise PaperTradingError("Completed bar has invalid timestamp or OHLCV values.")
        timestamp = bar_key(instant)
        day = instant.date().isoformat()
        with self._transaction() as db:
            cursor = db.execute(
                """INSERT OR IGNORE INTO bars
                   (symbol,timestamp,open,high,low,close,volume,trade_value)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    symbol, timestamp, values["open"], values["high"], values["low"],
                    values["close"], values["volume"], trade_value,
                ),
            )
            if not cursor.rowcount:
                return
            db.execute("INSERT OR IGNORE INTO collected_days(day) VALUES(?)", (day,))
            session = session_for(instant.date())
            if session and session.open_at <= instant < session.close_at:
                db.execute("INSERT OR IGNORE INTO trading_days(day) VALUES(?)", (day,))
                db.execute(
                    """INSERT INTO session_observations(day,observed_open,observed_close)
                       VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET
                       observed_open=MAX(observed_open,excluded.observed_open),
                       observed_close=MAX(observed_close,excluded.observed_close)""",
                    (
                        day,
                        int(instant == session.open_at),
                        int(instant == session.close_at - timedelta(minutes=1)),
                    ),
                )
                db.execute(
                    """INSERT OR IGNORE INTO complete_trading_days(day)
                       SELECT day FROM session_observations
                       WHERE day=? AND observed_open=1 AND observed_close=1""",
                    (day,),
                )
                self._maybe_freeze_cohort(db, day, bar_key(instant + timedelta(minutes=1)))
            db.execute(
                """UPDATE collector_status SET
                   last_bar_at=MAX(COALESCE(last_bar_at,''),?), updated_at=? WHERE id=1""",
                (timestamp, iso_time(self.now())),
            )

    def get_bars(self, symbol: str, limit: int = 1000) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM (SELECT * FROM bars WHERE symbol=? ORDER BY timestamp DESC LIMIT ?)
                   ORDER BY timestamp ASC""",
                (symbol, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def session_bars(
        self, symbols: Sequence[str], first: str | datetime, last: str | datetime
    ) -> dict[str, list[dict]]:
        """Bars labelled within [first, last] for the given symbols, in one indexed query."""
        result: dict[str, list[dict]] = {symbol: [] for symbol in symbols}
        if not result:
            return result
        marks = ",".join("?" for _ in result)
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT * FROM bars WHERE symbol IN ({marks})
                    AND timestamp>=? AND timestamp<=? ORDER BY symbol,timestamp""",
                (*result, bar_key(first), bar_key(last)),
            )
            for row in rows:
                result[row["symbol"]].append(dict(row))
        return result

    # Marks, equity and loss guardrails

    @staticmethod
    def _latest_bar(db: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT close,timestamp FROM bars WHERE symbol=? ORDER BY timestamp DESC LIMIT 1",
            (symbol,),
        ).fetchone()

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

    # Positions and orders

    @staticmethod
    def _positions(db: sqlite3.Connection) -> list[Position]:
        return [
            Position(
                symbol=row["symbol"],
                quantity=row["quantity"],
                entry_price=row["avg_entry_price"],
                opened_at=row["opened_at"],
                stop_fraction=row["stop_fraction"],
                sector=row["sector"],
            )
            for row in db.execute("SELECT * FROM positions ORDER BY symbol")
        ]

    def load_positions(self) -> list[Position]:
        """Open positions with their current mark, as the core expects them."""
        with self._connect() as db:
            marks = {
                row["symbol"]: self._mark(db, row)
                for row in db.execute("SELECT * FROM positions").fetchall()
            }
            return [replace(item, mark_price=marks[item.symbol]) for item in self._positions(db)]

    def entry_history(self, at: datetime) -> tuple[int, frozenset[str]]:
        """Filled buys (count, symbols) for the New York day of ``at``."""
        with self._connect() as db:
            return self._entry_history(db, market_day(at))

    @staticmethod
    def _entry_history(db: sqlite3.Connection, day: str) -> tuple[int, frozenset[str]]:
        rows = db.execute(
            "SELECT symbol FROM fills WHERE session_date=? AND side='BUY'", (day,)
        ).fetchall()
        return len(rows), frozenset(row["symbol"] for row in rows)

    def pending_orders(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM orders WHERE status='pending' ORDER BY created_at,symbol"
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _insert_order(
        db: sqlite3.Connection, symbol: str, side: str, code: str, reason: str,
        decided_at: str, bar_at: str | None, details: dict | None,
    ) -> str:
        order_id = str(uuid.uuid4())
        db.execute(
            """INSERT INTO orders(id,symbol,side,status,code,reason,bar_at,created_at,details_json)
               VALUES(?,?,?,'pending',?,?,?,?,?)""",
            (
                order_id, symbol, side, code, reason, bar_at, decided_at,
                json.dumps(details) if details is not None else None,
            ),
        )
        return order_id

    def create_exit_order(
        self, symbol: str, code: str, reason: str, decided_at: datetime, bar_at: str
    ) -> str:
        with self._transaction() as db:
            return self._insert_order(
                db, symbol, "SELL", code, reason, iso_time(decided_at), bar_key(bar_at), None
            )

    def update_exit_reason(self, order_id: str, code: str, reason: str) -> None:
        """Record a higher-priority reason; the decision time is deliberately unchanged."""
        with self._connect() as db:
            db.execute(
                "UPDATE orders SET code=?,reason=? WHERE id=? AND status='pending' AND side='SELL'",
                (code, reason, order_id),
            )

    @staticmethod
    def _cancel(db: sqlite3.Connection, order_id: str, reason: str) -> int:
        return db.execute(
            "UPDATE orders SET status='canceled',cancel_reason=? WHERE id=? AND status='pending'",
            (reason, order_id),
        ).rowcount

    def cancel_order(self, order_id: str, reason: str) -> None:
        with self._connect() as db:
            self._cancel(db, order_id, reason)

    @staticmethod
    def _cancel_buys(db: sqlite3.Connection, reason: str) -> None:
        db.execute(
            """UPDATE orders SET status='canceled',cancel_reason=?
               WHERE status='pending' AND side='BUY'""",
            (reason,),
        )

    def cancel_pending_buys(self, reason: str) -> None:
        with self._connect() as db:
            self._cancel_buys(db, reason)

    # Fills

    def fill_entry(
        self,
        order_id: str,
        trade_at: datetime,
        decide: Callable[[FillContext], tuple[SizingResult | None, str | None]],
    ) -> bool:
        """Fill or cancel a pending buy atomically. ``decide`` returns (sizing, cancel reason)."""
        with self._transaction() as db:
            order = db.execute(
                "SELECT * FROM orders WHERE id=? AND status='pending' AND side='BUY'", (order_id,)
            ).fetchone()
            if not order:
                return False
            symbol = order["symbol"]
            day = market_day(trade_at)
            details = json.loads(order["details_json"])
            account = db.execute("SELECT * FROM account WHERE id=1").fetchone()
            universe = db.execute(
                "SELECT active FROM universe WHERE symbol=?", (symbol,)
            ).fetchone()
            guardrails = self._guardrails(db, iso_time(trade_at), persist=False)
            positions = self._positions(db)
            fresh = True
            for held in positions:
                latest = self._latest_bar(db, held.symbol)
                seen = to_market_time(held.opened_at)
                if latest:
                    seen = max(seen, to_market_time(latest["timestamp"]) + timedelta(minutes=1))
                fresh = fresh and to_market_time(trade_at) - seen <= MARK_FRESHNESS
            sizing, cancel_reason = decide(
                FillContext(
                    details=details,
                    symbol=symbol,
                    automation_enabled=bool(account["automation_enabled"]),
                    symbol_active=bool(universe and universe["active"]),
                    data_lost=self._data_loss_halt_active(db, day),
                    daily_loss_halted=guardrails["daily"]["entry_halted"],
                    weekly_loss_halted=guardrails["weekly"]["entry_halted"],
                    held_symbols=frozenset(item.symbol for item in positions),
                    entries_today=self._entry_history(db, day)[0],
                    cash=float(account["cash"]),
                    marks_fresh=fresh,
                )
            )
            if cancel_reason or sizing is None:
                self._cancel(db, order_id, cancel_reason or "Canceled")
                return False
            fees = sizing.notional * c.COMMISSION_RATE
            raw_price = sizing.fill_price / (1 + c.SLIPPAGE_RATE)
            db.execute("UPDATE account SET cash=cash-? WHERE id=1", (sizing.notional + fees,))
            db.execute(
                """INSERT INTO positions
                   (symbol,quantity,avg_entry_price,sector,stop_fraction,opened_at)
                   VALUES(?,?,?,?,?,?)""",
                (
                    symbol, sizing.quantity, sizing.fill_price * (1 + c.COMMISSION_RATE),
                    details["order"]["sector"], sizing.stop_fraction, iso_time(trade_at),
                ),
            )
            self._record_fill(
                db, order, sizing.quantity, sizing.fill_price, fees,
                (sizing.fill_price - raw_price) * sizing.quantity, trade_at, None,
            )
            return True

    def fill_exit(self, order_id: str, price: float, trade_at: datetime) -> bool:
        if not math.isfinite(price) or price <= 0:
            return False
        with self._transaction() as db:
            order = db.execute(
                "SELECT * FROM orders WHERE id=? AND status='pending' AND side='SELL'", (order_id,)
            ).fetchone()
            if not order:
                return False
            position = db.execute(
                "SELECT * FROM positions WHERE symbol=?", (order["symbol"],)
            ).fetchone()
            if not position:
                self._cancel(db, order_id, "Canceled: no open position")
                return False
            quantity = position["quantity"]
            fill_price = price * (1 - c.SLIPPAGE_RATE)
            fees = fill_price * quantity * c.COMMISSION_RATE
            pnl = (fill_price - position["avg_entry_price"]) * quantity - fees
            db.execute(
                "UPDATE account SET cash=cash+?,realized_pnl=realized_pnl+? WHERE id=1",
                (fill_price * quantity - fees, pnl),
            )
            db.execute("DELETE FROM positions WHERE symbol=?", (order["symbol"],))
            db.execute("DELETE FROM metadata WHERE key=?", (f"exit_requested:{order['symbol']}",))
            self._record_fill(
                db, order, quantity, fill_price, fees, (price - fill_price) * quantity,
                trade_at, pnl,
            )
            return True

    def _record_fill(
        self, db, order, quantity, price, fees, slippage, trade_at: datetime, pnl
    ) -> None:
        at = iso_time(trade_at)
        fill_id = str(uuid.uuid4())
        db.execute(
            "UPDATE orders SET quantity=?,status='filled',filled_at=? WHERE id=?",
            (quantity, at, order["id"]),
        )
        db.execute(
            """INSERT INTO fills
               (id,order_id,symbol,side,quantity,price,fees,slippage,created_at,session_date)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (fill_id, order["id"], order["symbol"], order["side"], quantity, price, fees,
             slippage, at, market_day(trade_at)),
        )
        db.execute(
            """INSERT INTO trades
               (id,symbol,side,quantity,price,fees,slippage,created_at,net_pnl,reason)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (fill_id, order["symbol"], order["side"], quantity, price, fees, slippage, at, pnl,
             order["reason"]),
        )
        self._snapshot_equity(db, at)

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

    # Collector process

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
            now = time.time()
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
            now = time.time()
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
            worker_alive = bool(lease and lease["expires_at"] > time.time())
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
