"""Unified stock analysis use-case.

Coordinates adapters (market data, news, sentiment, company lookup) and
legacy analysis agent to produce a domain-level RecommendationReport plus
supporting raw sections. This is an incremental integration layer that
allows the web routes to migrate away from direct agent/repository calls.
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import asdict
from datetime import date, datetime, timezone
import math
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from core.models import RecommendationReport, RecommendationDetail
from core.analysis.recommendation_engine import (
    ComponentScores,
    evaluate_horizon_recommendation,
)
from core.analysis.technical import (
    analyze_technical,
    reconcile_candles_with_live_price,
    resolve_sector_etf,
    to_brief_dict,
    to_legacy_technical_dict,
)
from adapters.market_data.interface import MarketDataAdapter
from adapters.news.interface import NewsAdapter
from adapters.sentiment.interface import SentimentAdapter
from adapters.company_lookup.interface import CompanyLookupAdapter
from src.agent_improved import (
    NOT_ENOUGH_DATA,
    StockAnalysisAgentImproved,
    has_horizon_data,
)

_AUX_FETCH_TIMEOUT_SECONDS = 4.0


def _extract_candles(history_obj: Any) -> List[Any]:
    """Safely extract a list of candle-like objects from a PriceHistory result."""
    candles = getattr(history_obj, "candles", None)
    if not isinstance(candles, (list, tuple)) or not candles:
        return []
    first = candles[0]
    if not (hasattr(first, "timestamp") and hasattr(first, "close")):
        return []
    return list(candles)


def _extract_next_earnings_date(earnings_payload: Any) -> Optional[str]:
    """Extract an ISO YYYY-MM-DD next earnings date from repository.get_earnings output."""
    if not isinstance(earnings_payload, dict):
        return None
    data = earnings_payload.get("data")
    if not isinstance(data, dict):
        return None
    next_earn = data.get("next_earnings")
    if not isinstance(next_earn, dict):
        return None

    for key in ("Earnings Date", "earningsDate", "earnings_date"):
        val = next_earn.get(key)
        if isinstance(val, list) and val:
            val = val[0]
        if isinstance(val, str) and len(val.strip()) >= 10:
            return val.strip()[:10]

    for ts_key in ("earningsTimestamp", "earningsCallTimestampStart"):
        raw_ts = next_earn.get(ts_key)
        if raw_ts is None:
            continue
        try:
            ts_num = float(raw_ts)
            if ts_num > 0:
                return datetime.fromtimestamp(ts_num, tz=timezone.utc).date().isoformat()
        except (TypeError, ValueError, OSError):
            continue
    return None


def _compute_daily_price_delta(
    live_price: Optional[float],
    candles: List[Any],
) -> Dict[str, float]:
    """Derive previous_close, change, and change_pct from daily candles + live quote."""
    valid_by_day: Dict[date, float] = {}
    for candle in candles or []:
        ts = getattr(candle, "timestamp", None)
        close_raw = getattr(candle, "close", None)
        if ts is None or close_raw is None:
            continue
        try:
            close_val = float(close_raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(close_val) or close_val <= 0:
            continue
        day = ts.date() if isinstance(ts, datetime) else ts
        if isinstance(day, date):
            valid_by_day[day] = close_val

    if not valid_by_day:
        return {}

    ordered = sorted(valid_by_day.items(), key=lambda item: item[0])
    last_day, last_close = ordered[-1]

    live_val: Optional[float] = None
    if live_price is not None:
        try:
            cand = float(live_price)
            if math.isfinite(cand) and cand > 0:
                live_val = cand
        except (TypeError, ValueError):
            live_val = None

    try:
        today_et = datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        today_et = datetime.now(timezone.utc).date()

    current_price = live_val if live_val is not None else last_close
    prev_close: Optional[float] = None
    if live_val is not None and last_day < today_et and abs(live_val - last_close) > 1e-4:
        prev_close = last_close
    elif len(ordered) >= 2:
        prev_close = ordered[-2][1]
    elif live_val is not None and last_day < today_et:
        prev_close = last_close

    if prev_close is None or prev_close <= 0:
        return {}

    change = current_price - prev_close
    change_pct = (change / prev_close) * 100.0
    return {
        "previous_close": round(prev_close, 4),
        "change": round(change, 4),
        "change_pct": round(change_pct, 2),
    }


class StockAnalysisUseCase:
    """High-level orchestrator for performing a full stock analysis query."""

    def __init__(
        self,
        market_data: MarketDataAdapter,
        news_adapter: NewsAdapter,
        sentiment_adapter: SentimentAdapter,
        company_lookup: CompanyLookupAdapter,
        repository=None,
        legacy_agent: Optional[StockAnalysisAgentImproved] = None,
    ) -> None:
        self.market_data = market_data
        self.news_adapter = news_adapter
        self.sentiment_adapter = sentiment_adapter
        self.company_lookup = company_lookup
        self.repository = repository
        self.legacy_agent = legacy_agent or StockAnalysisAgentImproved()

    def resolve_symbol(self, query: str) -> Optional[str]:
        identities = self.company_lookup.search(query, limit=1)
        if identities:
            return identities[0].symbol
        # Fallback: if user typed something ticker-like
        if query.strip().upper() == query.strip() and 1 <= len(query.strip()) <= 5:
            return query.strip().upper()
        return None

    def _fetch_target_candles(self, symbol: str) -> Tuple[bool, List[Any]]:
        """Fetch 2y daily candles for ``symbol``; returns (source_available, candles)."""
        if self.repository is not None and hasattr(self.repository, "get_daily_candles"):
            try:
                hist = self.repository.get_daily_candles(symbol, period="2y")
                return True, _extract_candles(hist)
            except Exception:
                return True, []
        if hasattr(self.market_data, "get_price_history"):
            try:
                hist = self.market_data.get_price_history(symbol, period="2y")
                return True, _extract_candles(hist)
            except Exception:
                return True, []
        return False, []

    def _fetch_benchmark_candles(self, benchmark_symbol: str) -> List[Any]:
        """Fetch 2y daily candles for a benchmark symbol, failing open."""
        if self.repository is not None and hasattr(self.repository, "get_benchmark_candles"):
            try:
                return _extract_candles(self.repository.get_benchmark_candles(benchmark_symbol, period="2y"))
            except Exception:
                return []
        if hasattr(self.market_data, "get_price_history"):
            try:
                return _extract_candles(self.market_data.get_price_history(benchmark_symbol, period="2y"))
            except Exception:
                return []
        return []

    def _run_technical_engine(
        self,
        symbol: str,
        *,
        sector: Optional[str],
        legacy_technical: Dict[str, Any],
        live_price: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[Any]]:
        """Run pure daily technical engine with parallel benchmark/earnings fetch.

        Falls back to ``legacy_technical`` when fewer than 50 candles are returned
        and ``legacy_technical`` already holds valid data (preserving mocked unit tests).
        """
        source_available, target_candles = self._fetch_target_candles(symbol)
        if not source_available:
            return legacy_technical, None, None, []

        reconciled_candles = reconcile_candles_with_live_price(target_candles, live_price)

        legacy_has_data = bool(isinstance(legacy_technical, dict) and legacy_technical.get("has_data"))
        if len(target_candles) < 50:
            if legacy_has_data or not target_candles:
                return legacy_technical, None, None, target_candles
            tech_report = analyze_technical(reconciled_candles, symbol=symbol, sector=sector)
            tech_dict = to_legacy_technical_dict(tech_report)
            brief_dict = to_brief_dict(tech_report)
            tech_dict["technical_brief"] = brief_dict
            return tech_dict, tech_dict["technical_report"], brief_dict, target_candles

        sym_upper = symbol.upper()
        sector_etf = resolve_sector_etf(sector)
        spy_candles: List[Any] = []
        sector_candles: List[Any] = []
        vix_candles: List[Any] = []
        next_earnings_date: Optional[str] = None

        futures: Dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            if sym_upper != "SPY":
                futures["spy"] = pool.submit(self._fetch_benchmark_candles, "SPY")
            if sector_etf and sector_etf != sym_upper:
                futures["sector"] = pool.submit(self._fetch_benchmark_candles, sector_etf)
            if sym_upper != "^VIX":
                futures["vix"] = pool.submit(self._fetch_benchmark_candles, "^VIX")
            if self.repository is not None and hasattr(self.repository, "get_earnings"):
                futures["earnings"] = pool.submit(self.repository.get_earnings, symbol)

            for key, fut in futures.items():
                try:
                    val = fut.result(timeout=_AUX_FETCH_TIMEOUT_SECONDS)
                except (FuturesTimeoutError, Exception):
                    val = None
                if key == "spy" and isinstance(val, list):
                    spy_candles = val
                elif key == "sector" and isinstance(val, list):
                    sector_candles = val
                elif key == "vix" and isinstance(val, list):
                    vix_candles = val
                elif key == "earnings":
                    next_earnings_date = _extract_next_earnings_date(val)

        tech_report = analyze_technical(
            reconciled_candles,
            symbol=symbol,
            spy_candles=spy_candles or None,
            sector_candles=sector_candles or None,
            vix_candles=vix_candles or None,
            sector=sector,
            sector_etf=sector_etf,
            next_earnings_date=next_earnings_date,
        )
        tech_dict = to_legacy_technical_dict(tech_report)
        brief_dict = to_brief_dict(tech_report)
        tech_dict["technical_brief"] = brief_dict
        return tech_dict, tech_dict["technical_report"], brief_dict, target_candles

    def run(self, query: str) -> Dict[str, Any]:
        """Execute unified analysis flow.

        Steps:
        1. Resolve ticker
        2. Fetch quote (market data) for name enrichment
        3. Run legacy fundamental/sentiment + new pure daily technical engine
        4. Compute horizon recommendations using per-horizon technical sub-scores
        5. Produce RecommendationReport + presentation dict
        """
        symbol = self.resolve_symbol(query)
        if not symbol:
            return {"error": f"Could not resolve symbol for '{query}'"}

        # Quote (for company name display)
        quote = self.market_data.get_quote(symbol)
        company_name = quote.name or symbol

        # Legacy detailed analysis (fundamental + technical + sentiment integration)
        legacy_recs = self.legacy_agent.get_recommendation(symbol)
        fundamental = legacy_recs["fundamental"]
        legacy_technical = legacy_recs["technical"]
        sentiment = legacy_recs["sentiment"]

        company_profile = legacy_recs.get("company_profile") or {}
        if not isinstance(company_profile, dict):
            company_profile = {}
        sector = company_profile.get("sector") if isinstance(company_profile.get("sector"), str) else None

        # Pure deterministic daily technical engine (falls back cleanly when candles unavailable)
        technical, tech_report_dict, tech_brief_dict, target_candles = self._run_technical_engine(
            symbol,
            sector=sector,
            legacy_technical=legacy_technical,
            live_price=quote.price,
        )

        # Build headline component scores
        comp_scores = ComponentScores(
            fundamental=float(fundamental.get("score", 50.0)),
            technical=float(technical.get("score", 50.0)),
            sentiment=float(sentiment.get("score", 50.0)),
            fundamental_has_data=bool(fundamental.get("has_data", True)),
            technical_has_data=bool(technical.get("has_data", True)),
            sentiment_has_data=bool(sentiment.get("has_data", False)),
            fundamental_confidence=(
                float(fundamental["confidence"])
                if fundamental.get("confidence") is not None
                else None
            ),
            technical_confidence=(
                float(technical["confidence"])
                if technical.get("confidence") is not None
                else None
            ),
            sentiment_confidence=(
                float(sentiment["confidence"])
                if sentiment.get("has_data") and sentiment.get("confidence") is not None
                else None
            ),
        )

        horizon_tech_scores = (
            technical.get("horizon_scores")
            if isinstance(technical.get("horizon_scores"), dict)
            else {}
        )
        horizon_tech_summaries = (
            technical.get("horizon_summaries")
            if isinstance(technical.get("horizon_summaries"), dict)
            else {}
        )
        horizon_fund_scores = (
            fundamental.get("horizon_scores")
            if isinstance(fundamental.get("horizon_scores"), dict)
            else {}
        )
        horizon_fund_summaries = (
            fundamental.get("horizon_summaries")
            if isinstance(fundamental.get("horizon_summaries"), dict)
            else {}
        )

        # Collect combined risk flag codes from technical regime + fundamental engine
        combined_risk_codes: List[str] = []
        if isinstance(tech_report_dict, dict):
            regime_dict = tech_report_dict.get("regime")
            if isinstance(regime_dict, dict):
                for rf in regime_dict.get("risk_flags") or []:
                    code = rf.get("code") if isinstance(rf, dict) else getattr(rf, "code", None)
                    if code:
                        combined_risk_codes.append(str(code))
        for rf in fundamental.get("risk_flags") or []:
            code = rf.get("code") if isinstance(rf, dict) else getattr(rf, "code", None)
            if code:
                combined_risk_codes.append(str(code))
        for code in fundamental.get("risk_flag_codes") or []:
            if code and str(code) not in combined_risk_codes:
                combined_risk_codes.append(str(code))

        # Horizons using recommendation_engine with horizon-specific sub-scores,
        # missing-sentiment re-normalization, low-confidence shrinkage, and guardrails
        horizons = {}
        for horizon in ("short", "medium", "long"):
            if not has_horizon_data(horizon, fundamental, technical):
                # Unrated: a neutral placeholder score must not surface as a HOLD
                horizons[horizon] = RecommendationDetail(
                    horizon=horizon, rating="n/a", score=None, reasons=[NOT_ENOUGH_DATA]
                )
                continue
            h_tech_raw = horizon_tech_scores.get(horizon)
            h_tech_score = float(h_tech_raw) if h_tech_raw is not None else comp_scores.technical
            h_fund_raw = horizon_fund_scores.get(horizon)
            h_fund_score = float(h_fund_raw) if h_fund_raw is not None else comp_scores.fundamental
            horizon_comp_scores = ComponentScores(
                fundamental=h_fund_score,
                technical=h_tech_score,
                sentiment=comp_scores.sentiment,
                fundamental_has_data=comp_scores.fundamental_has_data,
                technical_has_data=comp_scores.technical_has_data,
                sentiment_has_data=comp_scores.sentiment_has_data,
                fundamental_confidence=comp_scores.fundamental_confidence,
                technical_confidence=comp_scores.technical_confidence,
                sentiment_confidence=comp_scores.sentiment_confidence,
            )
            evaluated = evaluate_horizon_recommendation(
                horizon,
                horizon_comp_scores,
                risk_flags=combined_risk_codes,
            )
            tech_reason = horizon_tech_summaries.get(horizon) or technical.get("summary", "")
            fund_reason = horizon_fund_summaries.get(horizon) or fundamental.get("summary", "")
            if horizon == "short":
                reasons = [tech_reason, sentiment.get("summary", "")]
            elif horizon == "medium":
                reasons = [fund_reason, tech_reason, sentiment.get("summary", "")]
            else:  # long
                reasons = [fund_reason, tech_reason]
            # Filter empties
            reasons = [r for r in reasons if r]
            horizons[horizon] = RecommendationDetail(
                horizon=horizon,
                rating=evaluated["rating"],
                score=evaluated["score"],
                reasons=reasons,
                confidence=evaluated["confidence"],
                effective_weights=evaluated["effective_weights"],
                risk_flags=evaluated["risk_flags"],
                guardrail=evaluated["guardrail"],
            )

        report = RecommendationReport(
            ticker=symbol,
            company_name=company_name,
            horizons=horizons,
            fundamental_score=comp_scores.fundamental,
            technical_score=comp_scores.technical,
            sentiment_score=comp_scores.sentiment,
        )

        # Fetch new data for card sections
        if self.repository:
            ownership = self.repository.get_ownership_breakdown(symbol) if hasattr(self.repository, 'get_ownership_breakdown') else {}
            insiders = self.repository.get_insider_transactions(symbol) if hasattr(self.repository, 'get_insider_transactions') else []
            dividends = self.repository.get_dividend_history(symbol) if hasattr(self.repository, 'get_dividend_history') else []
            peers = self.repository.get_peer_comparison(symbol) if hasattr(self.repository, 'get_peer_comparison') else []
        else:
            ownership = self.market_data.get_ownership_breakdown(symbol) if hasattr(self.market_data, 'get_ownership_breakdown') else {}
            insiders = self.market_data.get_insider_transactions(symbol) if hasattr(self.market_data, 'get_insider_transactions') else []
            dividends = self.market_data.get_dividend_history(symbol) if hasattr(self.market_data, 'get_dividend_history') else []
            peers = self.market_data.get_peer_comparison(symbol) if hasattr(self.market_data, 'get_peer_comparison') else []

        quote_payload: Dict[str, Any] = {
            "price": quote.price,
            "currency": quote.currency,
            "name": quote.name,
        }
        daily_delta = _compute_daily_price_delta(quote.price, target_candles)
        if daily_delta:
            quote_payload.update(daily_delta)
        for profile_key in ("business_summary", "sector", "industry"):
            if company_profile.get(profile_key):
                quote_payload[profile_key] = company_profile[profile_key]

        fundamental_report_dict = (
            fundamental.get("fundamental_report")
            if isinstance(fundamental, dict) and isinstance(fundamental.get("fundamental_report"), dict)
            else None
        )

        # Presentation dict (still used by existing formatting service)
        presentation = {
            "ticker": symbol,
            "company_name": company_name,
            "quote": quote_payload,
            "company_profile": company_profile,
            "recommendation_report": self._serialize_report(report),
            "fundamental_report": fundamental_report_dict,
            "technical_report": tech_report_dict,
            "technical_brief": tech_brief_dict,
            "legacy_components": {
                "fundamental": fundamental,
                "technical": technical,
                "sentiment": sentiment,
            },
            "ownership": ownership,
            "insiders": insiders,
            "dividends": dividends,
            "peers": peers,
        }
        return presentation

    def _serialize_report(self, report: RecommendationReport) -> Dict[str, Any]:
        return {
            "ticker": report.ticker,
            "company_name": report.company_name,
            "horizons": {h: asdict(d) for h, d in report.horizons.items()},
            "fundamental_score": report.fundamental_score,
            "technical_score": report.technical_score,
            "sentiment_score": report.sentiment_score,
        }
