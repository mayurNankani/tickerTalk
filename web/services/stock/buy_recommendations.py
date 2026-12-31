"""Home-page Multi-Horizon Buy Recommendations service, cache, and background worker.

Evaluates a curated US large-cap universe concurrently using the same
fundamental, daily technical, and news sentiment scoring pipeline as
``StockAnalysisUseCase``, without LLM calls or auxiliary ownership/peer fetches.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

from application.use_cases.run_stock_analysis import (
    _compute_daily_price_delta,
    _extract_candles,
)
from core.analysis.buy_recommendations import (
    DEFAULT_BUY_CANDIDATES,
    HORIZON_ORDER,
    MAX_PICKS_PER_HORIZON,
    BuyRecommendationCandidate,
    build_horizon_buy_recommendations,
    build_horizon_sell_recommendations,
)
from core.analysis.technical import (
    analyze_technical,
    reconcile_candles_with_live_price,
    to_legacy_technical_dict,
)
from services.formatting.constants import RULES_DISCLAIMER
from utils.cache import TTLCache

DEFAULT_CACHE_TTL_SECONDS = 900  # 15 minutes
MANUAL_REFRESH_COOLDOWN_SECONDS = 60
MAX_EVAL_WORKERS = 6

buy_recommendations_cache = TTLCache(default_ttl=DEFAULT_CACHE_TTL_SECONDS)

_state_lock = threading.Lock()
_last_good_snapshot: Optional[Dict[str, Any]] = None
_refresh_in_progress = False
_last_refresh_attempt_ts = 0.0
_last_refresh_failed = False
_worker_started = False


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_cache_seconds(cache_seconds: int) -> int:
    return max(60, min(3600, int(cache_seconds)))


def _empty_payload(status: str, *, stale: bool = False) -> Dict[str, Any]:
    return {
        "status": status,
        "horizons": {h: [] for h in HORIZON_ORDER},
        "counts": {h: 0 for h in HORIZON_ORDER},
        "sell_horizons": {h: [] for h in HORIZON_ORDER},
        "sell_counts": {h: 0 for h in HORIZON_ORDER},
        "universe_size": len(DEFAULT_BUY_CANDIDATES),
        "evaluated_count": 0,
        "timestamp": _utc_iso_now(),
        "stale": stale,
        "disclaimer": RULES_DISCLAIMER,
    }


def _fetch_benchmark_candles_safe(repository: Any, symbol: str) -> List[Any]:
    try:
        if hasattr(repository, "get_benchmark_candles"):
            return _extract_candles(repository.get_benchmark_candles(symbol, period="2y"))
        market_data = getattr(repository, "market_data", None)
        if market_data is not None and hasattr(market_data, "get_price_history"):
            return _extract_candles(market_data.get_price_history(symbol, period="2y"))
    except Exception:
        pass
    return []


def _evaluate_candidate(
    symbol: str,
    repository: Any,
    spy_candles: List[Any],
    vix_candles: List[Any],
    sentiment_enabled: bool,
) -> Optional[BuyRecommendationCandidate]:
    """Evaluate a single symbol into a BuyRecommendationCandidate."""
    agent = getattr(repository, "analysis_agent", None)
    if agent is None:
        return None

    # 1. Quote
    quote_price: Optional[float] = None
    company_name = symbol
    try:
        quote_resp = repository.get_quote(symbol)
        quote_data = quote_resp.get("data") if isinstance(quote_resp, dict) else None
        if isinstance(quote_data, dict):
            raw_price = quote_data.get("price")
            if raw_price is not None:
                quote_price = float(raw_price)
            if quote_data.get("name"):
                company_name = str(quote_data["name"])
    except Exception:
        pass

    # 2. Fundamental analysis
    fundamental_data: Dict[str, Any] = {}
    fundamental_rec: Dict[str, Any] = {"score": 50.0, "has_data": False, "summary": ""}
    sector: Optional[str] = None
    try:
        fund_obj = agent.fundamental_analyzer.analyze(symbol)
        fundamental_data = (
            fund_obj.data if hasattr(fund_obj, "data") and isinstance(fund_obj.data, dict) else {}
        )
        if isinstance(fundamental_data, dict) and not fundamental_data.get("error"):
            fundamental_rec = agent.get_fundamental_recommendation(fundamental_data)
            raw_sector = fundamental_data.get("sector")
            if isinstance(raw_sector, str) and raw_sector.strip():
                sector = raw_sector.strip()
            if company_name == symbol:
                for name_key in ("longName", "shortName", "company_name", "name"):
                    val = fundamental_data.get(name_key)
                    if isinstance(val, str) and val.strip():
                        company_name = val.strip()
                        break
    except Exception:
        pass

    # 3. Daily candles + pure technical engine
    candles: List[Any] = []
    technical_rec: Dict[str, Any] = {"score": 50.0, "has_data": False, "summary": ""}
    try:
        if hasattr(repository, "get_daily_candles"):
            candles = _extract_candles(repository.get_daily_candles(symbol, period="2y"))
        elif hasattr(repository, "market_data") and hasattr(
            repository.market_data, "get_price_history"
        ):
            candles = _extract_candles(repository.market_data.get_price_history(symbol, period="2y"))

        if len(candles) >= 50:
            reconciled_candles = reconcile_candles_with_live_price(candles, quote_price)
            tech_report = analyze_technical(
                reconciled_candles,
                symbol=symbol,
                spy_candles=spy_candles or None,
                vix_candles=vix_candles or None,
                sector=sector,
            )
            technical_rec = to_legacy_technical_dict(tech_report)
    except Exception:
        pass

    # Derive price & daily change_percent
    if quote_price is None and candles:
        try:
            quote_price = float(getattr(candles[-1], "close"))
        except Exception:
            quote_price = None

    if quote_price is None:
        return None

    daily_delta = _compute_daily_price_delta(quote_price, candles)
    change_percent = daily_delta.get("change_pct", 0.0)

    # 4. News sentiment (skipped fast when unavailable)
    sentiment_rec: Dict[str, Any] = {"score": 50.0, "has_data": False, "summary": ""}
    if sentiment_enabled:
        try:
            sentiment_rec = agent._get_sentiment_recommendation(symbol)
        except Exception:
            pass

    horizon_tech_scores = (
        technical_rec.get("horizon_scores")
        if isinstance(technical_rec.get("horizon_scores"), dict)
        else {}
    )
    horizon_tech_summaries = (
        technical_rec.get("horizon_summaries")
        if isinstance(technical_rec.get("horizon_summaries"), dict)
        else {}
    )

    return BuyRecommendationCandidate(
        symbol=symbol,
        name=company_name,
        price=quote_price,
        change_percent=change_percent,
        fundamental_score=float(fundamental_rec.get("score", 50.0)),
        fundamental_has_data=bool(fundamental_rec.get("has_data", False)),
        fundamental_summary=str(fundamental_rec.get("summary", "") or ""),
        technical_score=float(technical_rec.get("score", 50.0)),
        technical_has_data=bool(technical_rec.get("has_data", False)),
        technical_summary=str(technical_rec.get("summary", "") or ""),
        horizon_tech_scores={
            k: float(v) for k, v in horizon_tech_scores.items() if v is not None
        },
        horizon_tech_summaries={
            k: str(v) for k, v in horizon_tech_summaries.items() if v
        },
        sentiment_score=float(sentiment_rec.get("score", 50.0)),
        sentiment_has_data=bool(sentiment_rec.get("has_data", False)),
        sentiment_summary=str(sentiment_rec.get("summary", "") or ""),
        sector=sector,
    )


def compute_buy_recommendations(
    stock_service: Any,
    *,
    symbols: Sequence[str] = DEFAULT_BUY_CANDIDATES,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
    max_workers: int = MAX_EVAL_WORKERS,
) -> Dict[str, Any]:
    """Scan ``symbols`` concurrently and build the serialized API payload."""
    repository = getattr(stock_service, "repository", None)
    if repository is None:
        return _empty_payload("unavailable")

    unique_symbols: List[str] = []
    seen = set()
    for sym in symbols:
        clean = (sym or "").strip().upper()
        if clean and clean not in seen:
            seen.add(clean)
            unique_symbols.append(clean)

    if not unique_symbols:
        return _empty_payload("ready")

    # Fetch shared market benchmarks once for all candidates
    spy_candles = _fetch_benchmark_candles_safe(repository, "SPY")
    vix_candles = _fetch_benchmark_candles_safe(repository, "^VIX")

    agent = getattr(repository, "analysis_agent", None)
    sentiment_enabled = False
    if agent is not None and hasattr(agent, "sentiment_analyzer"):
        try:
            sentiment_enabled = bool(agent.sentiment_analyzer.is_available())
        except Exception:
            sentiment_enabled = False

    candidates: List[BuyRecommendationCandidate] = []
    worker_count = max(1, min(int(max_workers), len(unique_symbols)))
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        future_map = {
            pool.submit(
                _evaluate_candidate,
                sym,
                repository,
                spy_candles,
                vix_candles,
                sentiment_enabled,
            ): sym
            for sym in unique_symbols
        }
        for future in as_completed(future_map):
            try:
                candidate = future.result()
                if candidate is not None:
                    candidates.append(candidate)
            except Exception:
                continue

    if not candidates:
        return _empty_payload("unavailable")

    horizons = build_horizon_buy_recommendations(
        candidates,
        max_per_horizon=max_per_horizon,
    )
    sell_horizons = build_horizon_sell_recommendations(
        candidates,
        max_per_horizon=max_per_horizon,
    )
    return {
        "status": "ready",
        "horizons": horizons,
        "counts": {h: len(horizons[h]) for h in HORIZON_ORDER},
        "sell_horizons": sell_horizons,
        "sell_counts": {h: len(sell_horizons[h]) for h in HORIZON_ORDER},
        "universe_size": len(unique_symbols),
        "evaluated_count": len(candidates),
        "timestamp": _utc_iso_now(),
        "stale": False,
        "disclaimer": RULES_DISCLAIMER,
    }


def warm_buy_recommendations_cache(
    stock_service: Any,
    cache_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
) -> bool:
    """Compute and cache buy recommendations without clobbering a valid snapshot."""
    global _last_good_snapshot, _refresh_in_progress, _last_refresh_attempt_ts, _last_refresh_failed

    ttl = _normalize_cache_seconds(cache_seconds)
    with _state_lock:
        if _refresh_in_progress:
            return False
        _refresh_in_progress = True
        _last_refresh_attempt_ts = time.monotonic()

    try:
        payload = compute_buy_recommendations(stock_service)
        if payload.get("status") == "ready":
            buy_recommendations_cache.set("buy_recommendations", payload, ttl=ttl)
            with _state_lock:
                _last_good_snapshot = payload
                _last_refresh_failed = False
            return True
        with _state_lock:
            _last_refresh_failed = True
        return False
    except Exception as exc:
        print(f"[WARN] Buy recommendations warm-up failed: {exc}")
        with _state_lock:
            _last_refresh_failed = True
        return False
    finally:
        with _state_lock:
            _refresh_in_progress = False


def trigger_async_refresh(
    stock_service: Any,
    cache_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
) -> bool:
    """Launch a single-flight background refresh thread if none is running."""
    with _state_lock:
        if _refresh_in_progress:
            return False

    threading.Thread(
        target=warm_buy_recommendations_cache,
        args=(stock_service, cache_seconds),
        name="buy-recommendations-ondemand",
        daemon=True,
    ).start()
    return True


def get_buy_recommendations_payload(
    stock_service: Any,
    *,
    force_refresh: bool = False,
    cache_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
) -> Dict[str, Any]:
    """Return cached recommendations immediately, triggering async refresh when needed."""
    cached = buy_recommendations_cache.get("buy_recommendations")

    if force_refresh:
        with _state_lock:
            elapsed = time.monotonic() - _last_refresh_attempt_ts
            can_refresh = (not _refresh_in_progress) and (
                elapsed >= MANUAL_REFRESH_COOLDOWN_SECONDS or _last_refresh_attempt_ts == 0.0
            )
        if can_refresh:
            trigger_async_refresh(stock_service, cache_seconds=cache_seconds)

    if cached is not None:
        return cached

    with _state_lock:
        snapshot = dict(_last_good_snapshot) if _last_good_snapshot is not None else None
        warming = _refresh_in_progress
        failed_recently = (
            _last_refresh_failed
            and _last_refresh_attempt_ts > 0.0
            and (time.monotonic() - _last_refresh_attempt_ts) < MANUAL_REFRESH_COOLDOWN_SECONDS
        )

    if snapshot is not None:
        if not warming and not failed_recently:
            trigger_async_refresh(stock_service, cache_seconds=cache_seconds)
        snapshot["stale"] = True
        return snapshot

    if failed_recently and not force_refresh and not warming:
        return _empty_payload("unavailable")

    # Cache cold or explicit retry: kick off non-blocking refresh
    trigger_async_refresh(stock_service, cache_seconds=cache_seconds)
    return _empty_payload("warming")


def start_buy_recommendations_refresh_worker(
    stock_service: Any,
    cache_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    refresh_interval_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
) -> bool:
    """Start a daemon worker that periodically refreshes buy recommendations."""
    global _worker_started

    ttl = _normalize_cache_seconds(cache_seconds)
    interval = max(120, int(refresh_interval_seconds))

    with _state_lock:
        if _worker_started:
            return False
        _worker_started = True

    def _loop() -> None:
        warm_buy_recommendations_cache(stock_service, cache_seconds=ttl)
        while True:
            time.sleep(interval)
            warm_buy_recommendations_cache(stock_service, cache_seconds=ttl)

    threading.Thread(
        target=_loop,
        name="buy-recommendations-refresh",
        daemon=True,
    ).start()
    return True


def reset_buy_recommendations_state() -> None:
    """Reset in-memory cache and state (intended for unit tests)."""
    global _last_good_snapshot, _refresh_in_progress, _last_refresh_attempt_ts, _last_refresh_failed, _worker_started
    buy_recommendations_cache.clear()
    with _state_lock:
        _last_good_snapshot = None
        _refresh_in_progress = False
        _last_refresh_attempt_ts = 0.0
        _last_refresh_failed = False
        _worker_started = False
