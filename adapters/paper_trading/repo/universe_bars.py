"""Watchlist, automation, and minute-bar persistence mixin."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timedelta

from core.paper_trading.calendar import session_for, to_market_time
from core.paper_trading.universe import MAX_SYMBOLS, SEED_UNIVERSE, UNIVERSE_AS_OF

from .schema import PaperTradingError, SYMBOL_PATTERN, bar_key, iso_time


class UniverseBarsMixin:
    """Watchlist, automation flag, exit-request metadata, and OHLCV bar storage."""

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

    @staticmethod
    def _latest_bar(db: sqlite3.Connection, symbol: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT close,timestamp FROM bars WHERE symbol=? ORDER BY timestamp DESC LIMIT 1",
            (symbol,),
        ).fetchone()
