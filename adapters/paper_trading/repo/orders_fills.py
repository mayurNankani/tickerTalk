"""Positions, pending orders, and atomic fill persistence mixin."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import to_market_time
from core.paper_trading.models import Position
from core.paper_trading.sizing import SizingResult

from .schema import FillContext, MARK_FRESHNESS, bar_key, iso_time, market_day


class OrdersFillsMixin:
    """Position queries, order lifecycle, and atomic entry/exit fills."""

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
