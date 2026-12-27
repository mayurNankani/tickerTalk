"""Forward-only Finnhub WebSocket trade collector (no quote or history fallback)."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from core.paper_trading.calendar import is_regular_session_bar

logger = logging.getLogger("paper_trading")

try:
    import websocket
except ImportError:  # surfaced as a clear collector error when explicitly started
    websocket = None

DEFAULT_GRACE_SECONDS = 8
_ONE_MINUTE = timedelta(minutes=1)


def _utc_text(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


class MinuteTradeAggregator:
    """Aggregates received regular-session trades; never constructs missing candles.

    A minute is closed by ``finalize`` once its end plus a grace period has passed. Ticks
    for a closed minute are dropped. Owned by one thread, so it takes no locks.
    """

    def __init__(
        self,
        on_bar: Callable[[str, dict], None],
        on_trade: Callable[[str, dict], None],
        on_gap: Callable[[str, str, str, str], None],
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ):
        self.on_bar = on_bar
        self.on_trade = on_trade
        self.on_gap = on_gap
        self.grace = timedelta(seconds=grace_seconds)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._open: dict[tuple[datetime, str], dict] = {}
        self._finalized: dict[str, datetime] = {}
        self._closed_through: datetime | None = None

    def push(self, symbol: str, price: float, volume: float, timestamp_ms: int) -> bool:
        """Add one trade. Returns False if it is outside the session or too late."""
        if not math.isfinite(price) or price <= 0 or not math.isfinite(volume) or volume < 0:
            raise ValueError("Trade price/volume must be finite and non-negative.")
        event_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)
        if event_at > self._clock() + timedelta(seconds=5):
            raise ValueError("Trade timestamp is more than five seconds in the future.")
        minute = event_at.replace(second=0, microsecond=0)
        if not is_regular_session_bar(minute):
            return False
        if self._closed_through and minute <= self._closed_through:
            return False
        bar = self._open.get((minute, symbol))
        if bar is None:
            bar = self._open[(minute, symbol)] = {
                "timestamp": _utc_text(minute),
                "open": price, "high": price, "low": price, "close": price,
                "volume": 0.0, "trade_value": 0.0,
                "first_at": event_at, "last_at": event_at,
            }
        # Open and close follow trade time, not delivery order.
        if event_at < bar["first_at"]:
            bar["first_at"], bar["open"] = event_at, price
        if event_at >= bar["last_at"]:
            bar["last_at"], bar["close"] = event_at, price
        bar["high"] = max(bar["high"], price)
        bar["low"] = min(bar["low"], price)
        bar["volume"] += volume
        bar["trade_value"] += price * volume
        self.on_trade(
            symbol,
            {"timestamp": _utc_text(event_at), "price": price, "volume": volume},
        )
        return True

    def finalize(self, now: datetime) -> None:
        """Emit every bar whose minute ended at least the grace period ago."""
        current = (now - self.grace).astimezone(timezone.utc).replace(second=0, microsecond=0)
        closed = current - _ONE_MINUTE
        if self._closed_through is None or closed > self._closed_through:
            self._closed_through = closed
        for minute, symbol in sorted(key for key in self._open if key[0] <= self._closed_through):
            bar = self._open.pop((minute, symbol))
            previous = self._finalized.get(symbol)
            if previous and previous.date() == minute.date():
                missing = int((minute - previous) / _ONE_MINUTE) - 1
                if missing > 0:
                    self.on_gap(
                        symbol, _utc_text(previous), _utc_text(minute),
                        f"{missing} minute(s) without received trades; bars are not made up",
                    )
            self._finalized[symbol] = minute
            del bar["first_at"], bar["last_at"]
            self.on_bar(symbol, bar)

    def discard_open(self) -> int:
        """Drop unfinished minutes (after a disconnect they are incomplete)."""
        count = len(self._open)
        self._open.clear()
        return count


class FinnhubTradeFeed:
    def __init__(
        self,
        api_key: str,
        symbols: Callable[[], list[str]],
        on_trade: Callable[[str, float, float, int], None],
        status: Callable[..., None],
    ):
        """``on_trade`` and ``status`` run on network threads and must only enqueue."""
        self.api_key = api_key
        self.symbols = symbols
        self.on_trade = on_trade
        self.status = status
        self._ws = None
        self._subscribed: set[str] = set()
        self._sync_lock = threading.Lock()
        self._stop = threading.Event()
        self._sync_thread: threading.Thread | None = None
        self._error: str | None = None
        self._last_status_monotonic = 0.0
        self._status_lock = threading.Lock()

    def run(self) -> None:
        if websocket is None:
            raise RuntimeError("websocket-client is required to run the Finnhub collector.")
        if not self.api_key:
            raise RuntimeError("FINNHUB_API_KEY is required; paper trading will not use a fallback provider.")
        self._stop.clear()
        self._sync_thread = threading.Thread(target=self._sync_subscriptions, daemon=True)
        self._sync_thread.start()
        url = f"wss://ws.finnhub.io?token={quote(self.api_key, safe='')}"
        self._ws = websocket.WebSocketApp(
            url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._ws.run_forever(ping_interval=20, ping_timeout=10)
        self._stop.set()

    def stop(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws:
            ws.close()

    def _on_open(self, ws) -> None:
        self._error = None
        self.status(connected=True, error=None)
        self._sync()

    def _on_close(self, ws, status_code, message) -> None:
        with self._sync_lock:
            self._subscribed.clear()
        self.status(connected=False)

    def _on_error(self, ws, error) -> None:
        self._error = self.safe_error(error)
        self.status(connected=False, error=self._error)

    def _on_message(self, ws, message: str) -> None:
        try:
            payload = json.loads(message)
            if isinstance(payload, dict) and payload.get("type") == "error":
                raw_detail = payload.get("msg") or payload.get("message")
                detail = str(raw_detail).strip() if raw_detail is not None else ""
                if not detail:
                    detail = "Unknown Finnhub WebSocket error"
                self._error = self.safe_error(f"Finnhub WebSocket error: {detail}")
                logger.error("%s", self._error)
                self.status(error=self._error)
                return
            if not isinstance(payload, dict) or payload.get("type") != "trade":
                return
            latest_trade_at = None
            for trade in payload.get("data", []):
                symbol = str(trade["s"]).upper()
                price = float(trade["p"])
                volume = float(trade.get("v") or 0)
                timestamp_ms = int(trade["t"])
                if not (math.isfinite(price) and math.isfinite(volume)) or price <= 0 or volume < 0:
                    continue
                received_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)
                if latest_trade_at is None or received_at > latest_trade_at:
                    latest_trade_at = received_at
                self.on_trade(symbol, price, volume, timestamp_ms)
            if latest_trade_at:
                monotonic_now = time.monotonic()
                with self._status_lock:
                    if monotonic_now - self._last_status_monotonic >= 1:
                        self._last_status_monotonic = monotonic_now
                        self.status(
                            last_trade_at=latest_trade_at.isoformat().replace("+00:00", "Z")
                        )
        except (
            KeyError,
            OSError,
            OverflowError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            self._error = f"Invalid Finnhub trade message: {exc}"
            self.status(error=self._error)

    def _sync_subscriptions(self) -> None:
        while not self._stop.wait(5):
            try:
                self._sync()
            except Exception as exc:
                self._error = f"Subscription update failed: {self.safe_error(exc)}"
                self.status(error=self._error)

    def safe_error(self, error: Exception | str) -> str:
        message = str(error)
        for secret in (self.api_key, quote(self.api_key, safe="")):
            if secret:
                message = message.replace(secret, "[redacted]")
        return message[:500]

    def _sync(self) -> None:
        with self._sync_lock:
            ws = self._ws
            if not ws or not getattr(ws, "sock", None) or not ws.sock.connected:
                return
            wanted = set(self.symbols())
            for symbol in sorted(self._subscribed - wanted):
                ws.send(json.dumps({"type": "unsubscribe", "symbol": symbol}))
                self._subscribed.discard(symbol)
            for symbol in sorted(wanted - self._subscribed):
                ws.send(json.dumps({"type": "subscribe", "symbol": symbol}))
                self._subscribed.add(symbol)
