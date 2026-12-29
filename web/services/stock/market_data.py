"""Company info, market overview, and broad-market pulse mixin for StockAnalysisService."""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Dict, List, Optional

from core.analysis.market_pulse import assemble_market_pulse_report
from core.models.market import MarketOverview
from core.models.market_pulse import MarketPulseReport
from utils.cache import market_pulse_cache


class MarketDataMixin:
    """Repository passthroughs, market overview fallback, and cached US Market Pulse."""

    def get_ownership_breakdown(self, ticker: str):
        """Get ownership breakdown for a ticker."""
        return self.repository.get_ownership_breakdown(ticker)

    def get_insider_transactions(self, ticker: str):
        """Get insider transactions for a ticker."""
        return self.repository.get_insider_transactions(ticker)

    def get_peer_comparison(self, ticker: str):
        """Get peer comparison for a ticker."""
        return self.repository.get_peer_comparison(ticker)

    def get_dividend_history(self, ticker: str):
        """Get dividend history for a ticker."""
        return self.repository.get_dividend_history(ticker)

    def get_earnings(self, ticker: str) -> Dict[str, Any]:
        """Get earnings data for ticker."""
        return self.repository.get_earnings(ticker)

    def get_stock_info(self, ticker: str) -> Dict[str, Any]:
        """Get comprehensive stock info."""
        info = self.repository.get_stock_info(ticker)
        if isinstance(info, dict):
            try:
                ownership = self.get_ownership_breakdown(ticker)
                if ownership:
                    info["ownership"] = ownership
            except Exception as e:
                print(f"[WARN] Failed to fetch ownership for info snapshot: {e}")
        return info

    def get_market_overview(self) -> MarketOverview:
        """Fetch market-wide overview (top movers, gainers, losers, most active, indices)."""
        try:
            overview = self.screener.get_market_overview()
            if not overview.indices and not overview.most_active:
                raise ValueError("Screener returned empty market overview")
            return overview
        except Exception as e:
            print(f"[WARN] Error fetching market overview: {e}")

            fallback_indices = []
            fallback_active = []

            try:
                for symbol in ["^GSPC", "^DJI", "^IXIC"]:
                    quote = self.repository.get_quote(symbol)
                    if isinstance(quote, dict) and quote.get("status") == "ok" and quote.get("data"):
                        fallback_indices.append(quote["data"])

                for symbol in ["AAPL", "NVDA", "TSLA", "MSFT", "AMZN"]:
                    quote = self.repository.get_quote(symbol)
                    if isinstance(quote, dict) and quote.get("status") == "ok" and quote.get("data"):
                        fallback_active.append(quote["data"])
            except Exception as fallback_e:
                print(f"[WARN] Fallback market fetch failed: {fallback_e}")

            return MarketOverview(
                movers=[],
                gainers=[],
                losers=[],
                most_active=fallback_active,
                indices=fallback_indices,
            )

    @staticmethod
    def _serialize_movers_overview(
        overview: Optional[MarketOverview],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Convert MarketOverview top movers into lightweight JSON-friendly dicts."""
        if overview is None:
            return {}

        def _pack(items: Any) -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for item in (items or [])[:3]:
                if isinstance(item, dict):
                    sym = (item.get("symbol") or "").strip().upper()
                    price = item.get("price")
                    chg = item.get("change_percent")
                    vol = item.get("volume")
                    name = item.get("name") or sym
                else:
                    sym = (getattr(item, "symbol", "") or "").strip().upper()
                    price = getattr(item, "price", None)
                    chg = getattr(item, "change_percent", None)
                    vol = getattr(item, "volume", None)
                    name = getattr(item, "name", None) or sym
                if not sym:
                    continue
                out.append({
                    "symbol": sym,
                    "name": name,
                    "price": round(float(price), 2)
                    if isinstance(price, (int, float)) and math.isfinite(price)
                    else None,
                    "change_pct": round(float(chg), 2)
                    if isinstance(chg, (int, float)) and math.isfinite(chg)
                    else None,
                    "volume": round(float(vol), 0)
                    if isinstance(vol, (int, float)) and math.isfinite(vol)
                    else None,
                })
            return out

        return {
            "gainers": _pack(getattr(overview, "gainers", [])),
            "losers": _pack(getattr(overview, "losers", [])),
            "most_active": _pack(getattr(overview, "most_active", [])),
        }

    def get_market_pulse(self, force_refresh: bool = False) -> MarketPulseReport:
        """Fetch and synthesize a cached US broad-market pulse report.

        Warm cache hits return in < 5ms. Cold fetches execute market data,
        movers, and general headlines in parallel with strict timeouts (< 4s)
        and fail open per section. Unavailable results are never cached.
        """
        cache_key = "market_pulse:us"
        if not force_refresh:
            cached = market_pulse_cache.get(cache_key)
            if isinstance(cached, MarketPulseReport) and cached.available:
                return cached

        raw_pulse: Dict[str, Any] = {"candles_by_symbol": {}, "live_quotes": {}}
        movers_dict: Dict[str, List[Dict[str, Any]]] = {}
        headlines_list: List[Dict[str, str]] = []

        def _fetch_pulse() -> Dict[str, Any]:
            adapter = getattr(self, "market_pulse_adapter", None)
            if adapter is None:
                return {"candles_by_symbol": {}, "live_quotes": {}}
            return adapter.fetch_market_pulse_data()

        def _fetch_movers() -> Dict[str, List[Dict[str, Any]]]:
            screener = getattr(self, "screener", None)
            if screener is None or not hasattr(screener, "get_market_overview"):
                return {}
            overview = screener.get_market_overview()
            return self._serialize_movers_overview(overview)

        def _fetch_headlines() -> List[Dict[str, str]]:
            if hasattr(self.repository, "get_market_news"):
                return self.repository.get_market_news(limit=3) or []
            return []

        pool = ThreadPoolExecutor(max_workers=3)
        deadline = time.monotonic() + 3.8
        try:
            fut_pulse = pool.submit(_fetch_pulse)
            fut_movers = pool.submit(_fetch_movers)
            fut_news = pool.submit(_fetch_headlines)

            try:
                rem = max(0.05, min(3.5, deadline - time.monotonic()))
                res = fut_pulse.result(timeout=rem)
                if isinstance(res, dict):
                    raw_pulse = res
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse core fetch failed/timed out: {exc}")

            try:
                rem = max(0.05, min(2.0, deadline - time.monotonic()))
                res_movers = fut_movers.result(timeout=rem)
                if isinstance(res_movers, dict):
                    movers_dict = res_movers
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse movers fetch failed/timed out: {exc}")

            try:
                rem = max(0.05, min(2.0, deadline - time.monotonic()))
                res_news = fut_news.result(timeout=rem)
                if isinstance(res_news, list):
                    headlines_list = res_news
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse headlines fetch failed/timed out: {exc}")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        report = assemble_market_pulse_report(
            candles_by_symbol=raw_pulse.get("candles_by_symbol") or {},
            live_quotes=raw_pulse.get("live_quotes") or {},
            movers=movers_dict,
            headlines=headlines_list,
        )

        if report.available:
            ttl = 90 if (report.session and report.session.is_open) else 120
            market_pulse_cache.set(cache_key, report, ttl=ttl)

        return report
