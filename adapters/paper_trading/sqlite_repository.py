"""Durable SQLite storage for the local paper-trading simulation.

This adapter persists state and applies already-decided fills. Entry, exit, ranking and
sizing rules live in ``core.paper_trading``; the application layer calls them.

Time is injected through ``clock`` so behaviour never depends on the wall clock in tests.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from core.paper_trading import constants as c
from core.paper_trading.paths import resolve_db_path
from core.paper_trading.universe import SEED_UNIVERSE, UNIVERSE_AS_OF, UNIVERSE_SOURCE

from .repo import (
    FillContext,
    LeaseRenewalResult,
    LeasesSnapshotMixin,
    MARK_FRESHNESS,
    OrdersFillsMixin,
    PaperTradingError,
    RiskMetricsMixin,
    SCHEMA_VERSION,
    STALE_AFTER_MINUTES,
    SYMBOL_PATTERN,
    SchemaVersionError,
    UniverseBarsMixin,
    _GUARDRAIL_NOTE,
    _MAX_MODIFIED_REASONS,
    _SCHEMA,
    bar_key,
    iso_time,
    market_day,
)

__all__ = [
    "FillContext",
    "LeaseRenewalResult",
    "MARK_FRESHNESS",
    "PaperTradingError",
    "PaperTradingRepository",
    "SCHEMA_VERSION",
    "STALE_AFTER_MINUTES",
    "SYMBOL_PATTERN",
    "SchemaVersionError",
    "bar_key",
    "iso_time",
    "market_day",
]


class PaperTradingRepository(
    UniverseBarsMixin,
    OrdersFillsMixin,
    RiskMetricsMixin,
    LeasesSnapshotMixin,
):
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

    @staticmethod
    def _wall_time() -> float:
        """Real wall-clock epoch seconds; kept here so tests can patch ``sqlite_repository.time``."""
        return time.time()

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
