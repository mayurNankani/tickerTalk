"""Pre-market T-1 daily context provider for TickerTradeLab shadow ranking.

Bridges ``MarketDataAdapter`` daily candles and ``core.analysis.technical.analyze_technical``
into read-only ``DailyContextSnapshot`` records consumed by
``DailyContextOverlayShadowRanker``.

Zero-lookahead & fail-open guarantees:
- Every fetched candle is filtered strictly to ``candle_day < session_date`` before
  running technical analysis; ``DailyContextSnapshot.as_of_date`` is always the last
  completed prior-day bar strictly before ``session_date``.
- Snapshots are cached per ``session_date`` (in memory + optional JSON file) so network
  refreshes happen at most once per session, outside the 1-minute decision loop.
- Any per-symbol, benchmark, earnings, or cache I/O failure is caught and skipped cleanly
  so ``DailyContextOverlayShadowRanker`` falls back to its neutral ``1.0`` multiplier and
  never blocks or stalls the live trading loop.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any

from adapters.market_data.interface import MarketDataAdapter
from core.analysis.technical import CleanBar, analyze_technical
from core.analysis.technical.indicators import clean_candles
from core.analysis.technical.regime import DateLike
from core.models.price import Candle
from core.paper_trading.calendar import MARKET_TZ, to_market_time
from core.paper_trading.shadow_rankers import DailyContextSnapshot

logger = logging.getLogger("paper_trading")

DEFAULT_HISTORY_PERIOD = "1y"
DEFAULT_BENCHMARK_SYMBOL = "SPY"
_EMPTY_SNAPSHOTS: Mapping[str, DailyContextSnapshot] = MappingProxyType({})


def _normalize_session_date(
    value: date | datetime | str | None, clock: Callable[[], datetime]
) -> date:
    if value is None:
        now = clock()
        if now.tzinfo is not None:
            return to_market_time(now).date()
        return now.date()
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return to_market_time(value).date()
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value.strip()[:10])


def _is_strictly_prior_candle(candle: Candle | CleanBar, session_date: date) -> bool:
    """True iff candle's calendar date is strictly earlier than ``session_date``."""
    ts = candle.timestamp
    if not isinstance(ts, datetime):
        return False
    if ts.date() >= session_date:
        return False
    if ts.tzinfo is not None and to_market_time(ts).date() >= session_date:
        return False
    return True


def filter_prior_day_candles(
    candles: Sequence[Candle | CleanBar] | None,
    session_date: date,
) -> list[CleanBar]:
    """Filter candles strictly to ``timestamp.date() < session_date`` and sanitize."""
    if not candles:
        return []
    prior_raw = [candle for candle in candles if _is_strictly_prior_candle(candle, session_date)]
    if not prior_raw:
        return []
    cleaned = clean_candles(prior_raw)
    return [bar for bar in cleaned if bar.day < session_date]


def _map_trend_regime(trend_regime: str | None) -> str:
    normalized = (trend_regime or "").strip().lower()
    if normalized in {"uptrend", "downtrend"}:
        return normalized
    return "neutral"


def _pct_to_fraction(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return numeric / 100.0


class PreMarketDailyContextProvider:
    """Pre-market T-1 daily context loader with per-session caching and fail-open behavior.

    Intended usage:
    1. Call ``provider.refresh(session_date)`` once pre-market (outside the 1-minute
       decision loop) to load/compute T-1 snapshots for the watchlist.
    2. Pass ``provider`` as ``daily_context_provider`` to ``default_shadow_rankers(provider)``
       or ``DailyContextOverlayShadowRanker(provider)``. Calling ``provider()`` performs
       an O(1) in-memory lookup (zero network I/O unless ``auto_refresh=True``).
    """

    def __init__(
        self,
        market_data: MarketDataAdapter,
        symbols: Sequence[str],
        *,
        history_period: str = DEFAULT_HISTORY_PERIOD,
        benchmark_symbol: str = DEFAULT_BENCHMARK_SYMBOL,
        cache_path: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
        earnings_date_provider: Callable[[str], DateLike] | None = None,
        auto_refresh: bool = False,
    ) -> None:
        self._market_data = market_data
        seen: set[str] = set()
        normalized: list[str] = []
        for raw in symbols:
            if not isinstance(raw, str):
                continue
            sym = raw.strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                normalized.append(sym)
        self._symbols: tuple[str, ...] = tuple(normalized)
        self._history_period = history_period
        self._benchmark_symbol = benchmark_symbol.strip().upper()
        self._cache_path = Path(cache_path).expanduser() if cache_path is not None else None
        self._clock = clock or (lambda: datetime.now(MARKET_TZ))
        self._earnings_date_provider = earnings_date_provider
        self._auto_refresh = bool(auto_refresh)
        self._cache: dict[date, Mapping[str, DailyContextSnapshot]] = {}

    @property
    def symbols(self) -> tuple[str, ...]:
        return self._symbols

    def __call__(self) -> Mapping[str, DailyContextSnapshot]:
        """Return read-only snapshots for the current market date without blocking the loop."""
        session_day = _normalize_session_date(None, self._clock)
        if self._auto_refresh:
            return self.refresh(session_day)
        return self.snapshots_for(session_day)

    def snapshots_for(
        self, session_date: date | datetime | str | None = None
    ) -> Mapping[str, DailyContextSnapshot]:
        """Non-blocking read of already-cached snapshots for ``session_date``."""
        session_day = _normalize_session_date(session_date, self._clock)
        cached = self._cache.get(session_day)
        if cached is not None:
            return cached
        loaded = self._load_disk_cache(session_day)
        if loaded is not None:
            frozen = MappingProxyType(loaded)
            self._cache[session_day] = frozen
            return frozen
        return _EMPTY_SNAPSHOTS

    def refresh(
        self,
        session_date: date | datetime | str | None = None,
        *,
        force: bool = False,
    ) -> Mapping[str, DailyContextSnapshot]:
        """Load or compute T-1 snapshots for ``session_date`` at most once per session."""
        session_day = _normalize_session_date(session_date, self._clock)
        if not force:
            cached = self._cache.get(session_day)
            if cached is not None:
                return cached
            loaded = self._load_disk_cache(session_day)
            if loaded is not None:
                frozen = MappingProxyType(loaded)
                self._cache[session_day] = frozen
                return frozen

        spy_bars = self._fetch_prior_bars(self._benchmark_symbol, session_day)
        snapshots: dict[str, DailyContextSnapshot] = {}

        for symbol in self._symbols:
            snapshot = self._build_symbol_snapshot(symbol, session_day, spy_bars)
            if snapshot is not None:
                snapshots[symbol] = snapshot

        frozen = MappingProxyType(snapshots)
        self._cache[session_day] = frozen
        self._save_disk_cache(session_day, snapshots)
        return frozen

    def _fetch_prior_bars(self, symbol: str, session_day: date) -> list[CleanBar]:
        try:
            history = self._market_data.get_price_history(symbol, period=self._history_period)
        except Exception as exc:
            logger.warning(
                "Pre-market daily context fetch failed for %s (%s): %s",
                symbol,
                session_day.isoformat(),
                exc,
            )
            return []
        candles = getattr(history, "candles", None) if history is not None else None
        return filter_prior_day_candles(candles, session_day)

    def _safe_next_earnings(self, symbol: str) -> DateLike:
        if self._earnings_date_provider is None:
            return None
        try:
            return self._earnings_date_provider(symbol)
        except Exception as exc:
            logger.warning("Pre-market earnings lookup failed for %s: %s", symbol, exc)
            return None

    def _build_symbol_snapshot(
        self,
        symbol: str,
        session_day: date,
        spy_bars: Sequence[CleanBar],
    ) -> DailyContextSnapshot | None:
        bars = self._fetch_prior_bars(symbol, session_day)
        if not bars:
            return None
        try:
            report = analyze_technical(
                bars,
                symbol=symbol,
                spy_candles=spy_bars if spy_bars else None,
                next_earnings_date=self._safe_next_earnings(symbol),
            )
        except Exception as exc:
            logger.warning(
                "Pre-market technical analysis failed for %s (%s): %s",
                symbol,
                session_day.isoformat(),
                exc,
            )
            return None

        if not report.has_data:
            return None

        last_day = bars[-1].day
        if last_day >= session_day:
            return None

        rs_spy_3m = (
            _pct_to_fraction(report.indicators.rs_spy.rs_3m)
            if report.indicators.rs_spy is not None
            else None
        )
        atr_pct = _pct_to_fraction(report.indicators.atr_pct)
        earnings_soon = any(flag.code == "earnings_soon" for flag in report.regime.risk_flags)

        return DailyContextSnapshot(
            symbol=symbol,
            as_of_date=last_day.isoformat(),
            trend_regime=_map_trend_regime(report.regime.trend_regime),
            rs_spy_3m=rs_spy_3m,
            atr_pct=atr_pct,
            earnings_soon=earnings_soon,
        )

    def _load_disk_cache(self, session_day: date) -> dict[str, DailyContextSnapshot] | None:
        if self._cache_path is None or not self._cache_path.exists():
            return None
        try:
            payload = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            if payload.get("session_date") != session_day.isoformat():
                return None
            raw_snapshots = payload.get("snapshots")
            if not isinstance(raw_snapshots, dict):
                return None
            loaded: dict[str, DailyContextSnapshot] = {}
            for key, item in raw_snapshots.items():
                if not isinstance(item, dict):
                    continue
                symbol = str(item.get("symbol", "")).strip().upper()
                as_of_str = str(item.get("as_of_date", "")).strip()
                if not symbol or symbol != str(key).strip().upper():
                    continue
                try:
                    as_of_day = date.fromisoformat(as_of_str)
                except ValueError:
                    continue
                if as_of_day >= session_day:
                    # Refuse any non-T-1 entry from disk cache.
                    continue
                rs_raw = item.get("rs_spy_3m")
                atr_raw = item.get("atr_pct")
                rs_val = (
                    float(rs_raw)
                    if rs_raw is not None and math.isfinite(float(rs_raw))
                    else None
                )
                atr_val = (
                    float(atr_raw)
                    if atr_raw is not None and math.isfinite(float(atr_raw))
                    else None
                )
                loaded[symbol] = DailyContextSnapshot(
                    symbol=symbol,
                    as_of_date=as_of_day.isoformat(),
                    trend_regime=_map_trend_regime(str(item.get("trend_regime", "neutral"))),
                    rs_spy_3m=rs_val,
                    atr_pct=atr_val,
                    earnings_soon=bool(item.get("earnings_soon", False)),
                )
            return loaded
        except Exception as exc:
            logger.warning("Ignoring unreadable daily-context cache %s: %s", self._cache_path, exc)
            return None

    def _save_disk_cache(
        self,
        session_day: date,
        snapshots: Mapping[str, DailyContextSnapshot],
    ) -> None:
        if self._cache_path is None:
            return
        payload: dict[str, Any] = {
            "session_date": session_day.isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "benchmark_symbol": self._benchmark_symbol,
            "snapshots": {
                symbol: asdict(snapshot) for symbol, snapshot in sorted(snapshots.items())
            },
        }
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._cache_path.with_name(f"{self._cache_path.name}.tmp.{os.getpid()}")
            tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp_path, self._cache_path)
        except OSError as exc:
            logger.warning("Could not persist daily-context cache %s: %s", self._cache_path, exc)


__all__ = [
    "DEFAULT_BENCHMARK_SYMBOL",
    "DEFAULT_HISTORY_PERIOD",
    "PreMarketDailyContextProvider",
    "filter_prior_day_candles",
]
