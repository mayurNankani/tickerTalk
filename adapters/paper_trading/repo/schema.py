"""Schema DDL, constants, exceptions, dataclasses, and time helpers for paper trading."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from core.paper_trading.calendar import to_market_time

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
