"""Standalone process owner for the Finnhub collector and paper strategy.

Three threads: the websocket feed, which only enqueues; a lease heartbeat; and the
calling thread, which is the single decision thread doing all database and strategy work.
"""

from __future__ import annotations

import logging
import queue
import sqlite3
import threading
import time
import uuid
from collections.abc import Sequence

from adapters.paper_trading import finnhub_feed
from adapters.paper_trading.finnhub_feed import DEFAULT_GRACE_SECONDS, FinnhubTradeFeed
from adapters.paper_trading.sqlite_repository import LeaseRenewalResult, PaperTradingRepository
from application.paper_trading.engine import PaperTradingEngine
from core.paper_trading.calendar import session_for, to_market_time
from core.paper_trading.ranking import Ranker
from core.paper_trading.shadow_rankers import default_shadow_rankers

logger = logging.getLogger("paper_trading")

QUEUE_SIZE = 50_000
SYMBOL_REFRESH_SECONDS = 5
HEARTBEAT_INTERVAL_SECONDS = 10
LEASE_TTL_SECONDS = 60
RENEW_RETRY_ATTEMPTS = 3
RENEW_RETRY_DELAY_SECONDS = 2.0
_DISCONNECT = None


class PaperTradingWorker:
    def __init__(
        self,
        repository: PaperTradingRepository,
        api_key: str,
        *,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        queue_size: int = QUEUE_SIZE,
        shadow_rankers: Sequence[Ranker] | None = None,
        extra_engines: Sequence[PaperTradingEngine] = (),
    ):
        self.repository = repository
        resolved_shadow_rankers = (
            default_shadow_rankers() if shadow_rankers is None else tuple(shadow_rankers)
        )
        self.engine = PaperTradingEngine(
            repository,
            grace_seconds=grace_seconds,
            shadow_rankers=resolved_shadow_rankers,
        )
        self.engines: tuple[PaperTradingEngine, ...] = (self.engine, *tuple(extra_engines))
        self._repositories: tuple[PaperTradingRepository, ...] = tuple(
            engine.repository for engine in self.engines
        )
        self.api_key = api_key
        self.owner = str(uuid.uuid4())
        self._stop = threading.Event()
        self._feed: FinnhubTradeFeed | None = None
        self._feed_lock = threading.Lock()
        self._events: queue.Queue = queue.Queue(maxsize=queue_size)
        self._overflowed = threading.Event()
        self._status: dict = {}
        self._status_lock = threading.Lock()
        self._lease_pause_lock = threading.Lock()
        self._lease_pause: tuple[float, float] | None = None
        self._symbols: tuple[str, ...] = ()
        self._symbols_read_at = float("-inf")
        self._lease_failure: str | None = None

    def stop(self) -> None:
        self._stop.set()
        with self._feed_lock:
            feed = self._feed
        if feed:
            feed.stop()

    # Called on network threads: enqueue or remember only, never touch the database.

    def enqueue_trade(self, symbol: str, price: float, volume: float, timestamp_ms: int) -> None:
        try:
            self._events.put_nowait((symbol, price, volume, timestamp_ms))
        except queue.Full:
            self._overflowed.set()

    def enqueue_status(self, **values) -> None:
        with self._status_lock:
            self._status.update(values)

    def symbols(self) -> list[str]:
        return list(self._symbols)

    # Decision thread

    def process_once(self, timeout: float = 0.0) -> None:
        """Drain what is queued, then close due minutes and run any due cycle."""
        events = []
        try:
            events.append(self._events.get(timeout=timeout) if timeout else
                          self._events.get_nowait())
            for _ in range(self._events.qsize()):
                events.append(self._events.get_nowait())
        except queue.Empty:
            pass
        with self._lease_pause_lock:
            lease_pause, self._lease_pause = self._lease_pause, None
        if lease_pause is not None:
            wall_delta_s, expired_by_s = lease_pause
            for engine in self.engines:
                engine.handle_pause(wall_delta_s=wall_delta_s, expired_by_s=expired_by_s)
        if self._overflowed.is_set():
            self._overflowed.clear()
            logger.error("Trade queue overflowed; some price updates were lost")
            for engine in self.engines:
                engine.data_lost()
        for event in events:
            if event is _DISCONNECT:
                for engine in self.engines:
                    engine.disconnected()
            else:
                for engine in self.engines:
                    engine.handle_trade(*event)
        self._apply_status()
        for engine in self.engines:
            engine.tick()
        if time.monotonic() - self._symbols_read_at >= SYMBOL_REFRESH_SECONDS:
            self._refresh_symbols()

    def _refresh_symbols(self) -> None:
        combined: set[str] = set()
        for repo in self._repositories:
            combined.update(repo.list_collection_symbols())
        self._symbols = tuple(sorted(combined))
        self._symbols_read_at = time.monotonic()

    def _market_status(self) -> str:
        now = to_market_time(self.repository.now())
        session = session_for(now.date())
        if session and session.open_at <= now < session.close_at:
            return "Regular session open"
        return "Outside the regular session"

    def _apply_status(self) -> None:
        with self._status_lock:
            values, self._status = self._status, {}
        if values:
            values.setdefault("market_status", self._market_status())
            for repo in self._repositories:
                repo.update_collector_status(**values)

    def run(self) -> None:
        if not self.repository.acquire_lease(self.owner):
            raise RuntimeError("Another paper-trading collector owns the SQLite process lease.")
        for extra_repo in self._repositories[1:]:
            extra_repo.acquire_lease(self.owner)
        try:
            self.repository.start_worker_run(self.owner)
        except Exception:
            self.repository.release_lease(self.owner)
            raise
        if not self.api_key:
            self._fail_start(
                "FINNHUB_API_KEY is missing; no market-data fallback is configured.",
                "The Finnhub API key is missing, so no market data is collected. "
                "Add it to config/.env and restart the collector.",
            )
        if finnhub_feed.websocket is None:
            message = "websocket-client is required; install requirements.txt before starting."
            self._fail_start(message, message)

        heartbeat_stop = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat, args=(heartbeat_stop,), name="paper-trading-lease", daemon=True
        )
        feed_thread = threading.Thread(target=self._run_feed, name="paper-trading-feed", daemon=True)
        run_status = "stopped"
        run_error = None
        try:
            heartbeat.start()
            for engine in self.engines:
                engine.start()
            self._refresh_symbols()
            market_status = self._market_status()
            for repo in self._repositories:
                repo.update_collector_status(
                    collector_running=True,
                    connected=False,
                    error=None,
                    market_status=market_status,
                )
            feed_thread.start()
            while not self._stop.is_set():
                self.process_once(timeout=0.25)
            if self._lease_failure:
                raise RuntimeError(self._lease_failure)
        except Exception as exc:
            run_status = "failed"
            with self._feed_lock:
                feed = self._feed
            run_error = feed.safe_error(exc) if feed else str(exc)
            raise
        finally:
            self._stop.set()
            with self._feed_lock:
                feed = self._feed
            if feed:
                feed.stop()
            if feed_thread.is_alive():
                feed_thread.join(timeout=5)
            heartbeat_stop.set()
            if heartbeat.is_alive():
                heartbeat.join(timeout=2)
            if not self._lease_failure:
                self._apply_status()
            released = self.repository.release_lease(self.owner)
            for extra_repo in self._repositories[1:]:
                extra_repo.release_lease(self.owner)
            self.repository.finish_worker_run(self.owner, run_status, run_error)
            if released:
                for repo in self._repositories:
                    repo.update_collector_status(collector_running=False, connected=False)

    def _fail_start(self, message: str, plain: str) -> None:
        for repo in self._repositories:
            repo.update_collector_status(
                collector_running=False, connected=False, error=plain
            )
        self.repository.finish_worker_run(self.owner, "failed", plain)
        self.repository.release_lease(self.owner)
        raise RuntimeError(message)

    def _run_feed(self) -> None:
        while not self._stop.is_set():
            feed = FinnhubTradeFeed(
                api_key=self.api_key,
                symbols=self.symbols,
                on_trade=self.enqueue_trade,
                status=self.enqueue_status,
            )
            with self._feed_lock:
                self._feed = feed
            try:
                feed.run()
            except Exception as exc:
                message = feed.safe_error(exc)
                logger.error("Finnhub collector connection failed: %s", message)
                self.enqueue_status(connected=False, error=message)
            try:
                self._events.put_nowait(_DISCONNECT)
            except queue.Full:
                self._overflowed.set()
            self._stop.wait(5)

    def _renew_lease_with_retry(self, stop: threading.Event) -> LeaseRenewalResult | bool | None:
        for attempt in range(1, RENEW_RETRY_ATTEMPTS + 1):
            try:
                return self.repository.renew_lease(self.owner)
            except sqlite3.OperationalError as exc:
                if attempt >= RENEW_RETRY_ATTEMPTS:
                    raise
                logger.warning(
                    "Transient SQLite error renewing paper-trading lease "
                    "(attempt %d/%d; retrying in %.1fs): %s",
                    attempt,
                    RENEW_RETRY_ATTEMPTS,
                    RENEW_RETRY_DELAY_SECONDS,
                    exc,
                )
                if stop.wait(RENEW_RETRY_DELAY_SECONDS):
                    return None
        return None

    def _heartbeat(self, stop: threading.Event) -> None:
        last_wall = time.time()
        last_mono = time.monotonic()
        while not stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            now_wall = time.time()
            now_mono = time.monotonic()
            wall_delta = now_wall - last_wall
            mono_delta = now_mono - last_mono
            try:
                result = self._renew_lease_with_retry(stop)
            except sqlite3.Error:
                self._lease_failure = "Could not renew paper-trading SQLite lease; stopping collector"
                logger.exception(self._lease_failure)
                self.stop()
                return
            if result is None:
                return
            if isinstance(result, bool):
                if result:
                    last_wall = time.time()
                    last_mono = time.monotonic()
                    continue
                self._lease_failure = "Lost paper-trading SQLite lease; stopping collector"
                logger.error(self._lease_failure)
                self.stop()
                return
            if result.status == "renewed":
                for extra_repo in self._repositories[1:]:
                    try:
                        extra_repo.renew_lease(self.owner)
                    except sqlite3.Error:
                        pass
                last_wall = time.time()
                last_mono = time.monotonic()
                continue
            if result.status == "reclaimed_after_expiry":
                expired_by_s = (
                    result.expired_by_seconds if result.expired_by_seconds is not None else 0.0
                )
                logger.warning(
                    "Reclaimed expired paper-trading SQLite lease uncontested "
                    "(owner=%s, wall_delta_s=%.2f, monotonic_delta_s=%.2f, "
                    "expired_by_s=%.2f, previous_heartbeat_at=%s); "
                    "discarding open minutes and nudging feed reconnect",
                    self.owner,
                    wall_delta,
                    mono_delta,
                    expired_by_s,
                    result.previous_heartbeat_at,
                )
                with self._lease_pause_lock:
                    if self._lease_pause is None:
                        self._lease_pause = (wall_delta, expired_by_s)
                    else:
                        prev_wall, prev_expired = self._lease_pause
                        self._lease_pause = (
                            max(prev_wall, wall_delta),
                            max(prev_expired, expired_by_s),
                        )
                with self._feed_lock:
                    feed = self._feed
                if feed:
                    feed.stop()
                last_wall = time.time()
                last_mono = time.monotonic()
                continue
            expired_text = (
                f"{result.expired_by_seconds:.2f}"
                if result.expired_by_seconds is not None
                else "none"
            )
            details = (
                f"status={result.status}, expected_owner={result.expected_owner}, "
                f"current_owner={result.current_owner}, "
                f"previous_heartbeat_at={result.previous_heartbeat_at}, "
                f"expired_by_s={expired_text}, "
                f"wall_delta_s={wall_delta:.2f}, monotonic_delta_s={mono_delta:.2f}"
            )
            self._lease_failure = (
                f"Lost paper-trading SQLite lease ({result.status}); stopping collector"
            )
            logger.error(
                "Lost paper-trading SQLite lease (%s); stopping collector [%s]",
                result.status,
                details,
            )
            self.stop()
            return
