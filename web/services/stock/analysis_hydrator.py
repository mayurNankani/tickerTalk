"""Stock analysis hydration, chart slicing, and cached technical setup mixin."""

from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import timedelta
from typing import Any, Dict, List, Optional

from core.analysis.technical import (
    analyze_technical,
    reconcile_candles_with_live_price,
    resolve_sector_etf,
    to_brief_dict,
)
from core.models.price import PriceHistory as DomainPriceHistory
from models import StockAnalysis
from src.agent_improved import build_horizon_summaries
from utils.cache import ohlcv_cache

from ..formatting_service import FormattingService

# Recommendation engine rating -> horizon badge label
_HORIZON_LABELS = {"buy": "BUY", "hold": "HOLD", "sell": "SELL"}


class AnalysisHydratorMixin:
    """Hydrate unified StockAnalysisUseCase output into web-layer StockAnalysis payloads."""

    @staticmethod
    def _extract_company_description(
        profile: Optional[Dict[str, Any]] = None,
        quote: Optional[Dict[str, Any]] = None,
        recommendations: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Build a concise one-line company description from already-fetched profile/quote data."""
        sources: List[Dict[str, Any]] = []
        if isinstance(profile, dict):
            sources.append(profile)
        if isinstance(quote, dict):
            qdata = quote.get("data")
            if isinstance(qdata, dict):
                sources.append(qdata)
            sources.append(quote)
        if isinstance(recommendations, dict):
            rec_profile = recommendations.get("company_profile")
            if isinstance(rec_profile, dict):
                sources.append(rec_profile)
            fund = recommendations.get("fundamental")
            if isinstance(fund, dict):
                sources.append(fund)

        business_summary = None
        industry = None
        sector = None
        for src in sources:
            if not business_summary:
                business_summary = (
                    src.get("business_summary")
                    or src.get("longBusinessSummary")
                    or src.get("description")
                )
            if not industry:
                industry = src.get("industry")
            if not sector:
                sector = src.get("sector")

        display_desc, _ = FormattingService.build_company_description(
            business_summary=business_summary,
            industry=industry,
            sector=sector,
        )
        return display_desc

    def get_analysis(self, ticker: str, company_name: str) -> StockAnalysis:
        """Get complete stock analysis (leveraging unified use-case)."""
        unified = self.use_case.run(ticker)
        if unified.get("error"):
            quote = self.repository.get_quote(ticker)
            recommendations = self.repository.get_recommendations(ticker)
            news = self.repository.get_news(ticker)
            price_history = self._get_default_chart_price_history(ticker)
            company_description = self._extract_company_description(
                quote=quote,
                recommendations=recommendations,
            )
            return StockAnalysis(
                ticker=ticker,
                company_name=company_name,
                quote=quote,
                recommendations=recommendations,
                news=news,
                price_history=price_history,
                company_description=company_description,
            )

        quote = unified.get("quote") or self.repository.get_quote(ticker)
        profile = unified.get("company_profile") or {}
        if not isinstance(profile, dict):
            profile = {}
        legacy = unified.get("legacy_components", {})
        rec_report = unified.get("recommendation_report")

        short_term = legacy.get("short_term")
        medium_term = legacy.get("medium_term")
        long_term = legacy.get("long_term")

        try:
            if not (short_term and medium_term and long_term) and isinstance(rec_report, dict):
                horizons = rec_report.get("horizons", {})
                fundamental = legacy.get("fundamental", {})
                technical = legacy.get("technical", {})
                sentiment = legacy.get("sentiment", {})

                f_conf = fundamental.get("confidence", 0) or 0
                t_conf = technical.get("confidence", 0) or 0
                s_conf = sentiment.get("confidence", 0) or 0

                summaries = build_horizon_summaries(fundamental, technical, sentiment)
                horizon_tech_summaries = (
                    technical.get("horizon_summaries")
                    if isinstance(technical, dict)
                    and isinstance(technical.get("horizon_summaries"), dict)
                    else {}
                )
                horizon_fund_summaries = (
                    fundamental.get("horizon_summaries")
                    if isinstance(fundamental, dict)
                    and isinstance(fundamental.get("horizon_summaries"), dict)
                    else {}
                )
                horizon_tech_scores = (
                    technical.get("horizon_scores")
                    if isinstance(technical, dict)
                    and isinstance(technical.get("horizon_scores"), dict)
                    else {}
                )
                horizon_fund_scores = (
                    fundamental.get("horizon_scores")
                    if isinstance(fundamental, dict)
                    and isinstance(fundamental.get("horizon_scores"), dict)
                    else {}
                )

                def _apply_horizon_overrides(summary_text: str, key: str, label: str) -> str:
                    if label == "N/A":
                        return summary_text
                    h_tech = horizon_tech_summaries.get(key)
                    h_fund = horizon_fund_summaries.get(key)
                    segments = [
                        seg.strip() for seg in (summary_text or "").split("|") if seg.strip()
                    ]
                    replaced_tech = False
                    replaced_fund = False
                    out_segments: List[str] = []
                    for seg in segments:
                        if h_tech and re.match(r"^technical\s*:", seg, flags=re.IGNORECASE):
                            out_segments.append(f"Technical: {h_tech}")
                            replaced_tech = True
                        elif h_fund and re.match(r"^fundamental(?:s)?\s*:", seg, flags=re.IGNORECASE):
                            out_segments.append(f"Fundamentals: {h_fund}")
                            replaced_fund = True
                        else:
                            out_segments.append(seg)
                    if h_tech and not replaced_tech:
                        out_segments.append(f"Technical: {h_tech}")
                    if h_fund and key in ("medium", "long") and not replaced_fund:
                        out_segments.insert(0, f"Fundamentals: {h_fund}")
                    return " | ".join(out_segments)

                def _term(key: str, fallback_confidence: float) -> Dict[str, Any]:
                    h = horizons[key]
                    label = _HORIZON_LABELS.get((h.get("rating") or "").lower(), "N/A")
                    h_conf = h.get("confidence")
                    conf_val = 0 if label == "N/A" else round(
                        float(h_conf) if h_conf is not None else fallback_confidence, 1
                    )
                    h_tech_score = horizon_tech_scores.get(key, technical.get("score"))
                    h_fund_score = horizon_fund_scores.get(key, fundamental.get("score"))
                    sub_scores: Dict[str, Optional[float]] = {}
                    if key in ("medium", "long") and h_fund_score is not None:
                        sub_scores["fundamental"] = round(float(h_fund_score), 1)
                    if h_tech_score is not None:
                        sub_scores["technical"] = round(float(h_tech_score), 1)
                    if key in ("short", "medium"):
                        sub_scores["sentiment"] = (
                            round(float(sentiment.get("score", 50.0)), 1)
                            if sentiment.get("has_data")
                            else None
                        )
                    return {
                        "label": label,
                        "summary": _apply_horizon_overrides(summaries[key], key, label),
                        "score": h.get("score"),
                        "confidence": conf_val,
                        "effective_weights": h.get("effective_weights"),
                        "sub_scores": sub_scores,
                        "risk_flags": h.get("risk_flags") or [],
                        "guardrail": h.get("guardrail"),
                    }

                if horizons.get("short"):
                    short_term = _term("short", t_conf * 0.8 + s_conf * 0.2)
                if horizons.get("medium"):
                    medium_term = _term("medium", f_conf * 0.55 + t_conf * 0.35 + s_conf * 0.10)
                if horizons.get("long"):
                    long_term = _term("long", f_conf * 0.8 + t_conf * 0.2)
        except Exception as e:
            print(f"[WARN] Failed to derive legacy horizons from unified report: {e}")

        technical_comp = legacy.get("technical")
        technical_report = unified.get("technical_report")
        technical_brief = unified.get("technical_brief")
        if isinstance(technical_comp, dict):
            if technical_report is None:
                technical_report = technical_comp.get("technical_report")
            if technical_brief is None:
                technical_brief = technical_comp.get("technical_brief")
            if technical_report is not None and "technical_report" not in technical_comp:
                technical_comp["technical_report"] = technical_report
            if technical_brief is not None and "technical_brief" not in technical_comp:
                technical_comp["technical_brief"] = technical_brief

        fundamental_comp = legacy.get("fundamental")
        fundamental_report = unified.get("fundamental_report")
        if isinstance(fundamental_comp, dict) and fundamental_report is None:
            fundamental_report = fundamental_comp.get("fundamental_report")

        recommendations = {
            "fundamental": fundamental_comp,
            "technical": technical_comp,
            "sentiment": legacy.get("sentiment"),
            "unified_report": rec_report,
            "fundamental_report": fundamental_report,
            "technical_report": technical_report,
            "technical_brief": technical_brief,
            "short_term": short_term,
            "medium_term": medium_term,
            "long_term": long_term,
            "company_profile": profile,
        }
        news = self.repository.get_news(ticker)
        price_history = self._get_default_chart_price_history(ticker)
        ownership = unified.get("ownership") or self.repository.get_ownership_breakdown(ticker)
        insiders = unified.get("insiders") or self.repository.get_insider_transactions(ticker)
        dividends = unified.get("dividends") or self.repository.get_dividend_history(ticker)
        peers = unified.get("peers") or self.repository.get_peer_comparison(ticker)
        company_description = self._extract_company_description(
            profile=profile,
            quote=quote,
            recommendations=recommendations,
        )

        return StockAnalysis(
            ticker=ticker,
            company_name=company_name,
            quote=quote,
            recommendations=recommendations,
            news=news,
            price_history=price_history,
            ownership=ownership,
            insiders=insiders,
            dividends=dividends,
            peers=peers,
            company_description=company_description,
            technical_report=technical_report,
            fundamental_report=fundamental_report,
        )

    def _get_default_chart_price_history(self, ticker: str) -> Dict[str, Any]:
        """Fetch default 1D chart history (with volumes), falling back to 1M if 1D is unavailable."""
        try:
            intraday = self.repository.get_price_history(ticker, period="1d")
        except Exception:
            intraday = None
        if isinstance(intraday, dict) and intraday.get("dates") and intraday.get("prices"):
            return {**intraday, "period": "1d"}

        fallback = self._slice_cached_1mo_price_history(ticker)
        if not (isinstance(fallback, dict) and fallback.get("dates") and fallback.get("prices")):
            try:
                fallback = self.repository.get_price_history(ticker, period="1mo")
            except Exception:
                fallback = {}
        if isinstance(fallback, dict) and fallback.get("dates") and fallback.get("prices"):
            return {**fallback, "period": "1mo"}
        return {"dates": [], "prices": [], "volumes": [], "period": "1d"}

    @staticmethod
    def _slice_cached_1mo_price_history(ticker: str) -> Optional[Dict[str, Any]]:
        """Slice ~1mo daily chart points (with volumes) from cached 2y OHLCV candles if present."""
        symbol = (ticker or "").strip().upper()
        if not symbol:
            return None
        cached = ohlcv_cache.get(f"ohlcv:{symbol}:2y")
        if not isinstance(cached, DomainPriceHistory) or not cached.candles:
            return None
        valid_bars = []
        for candle in cached.candles:
            try:
                close = float(candle.close)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(close):
                continue
            raw_vol = getattr(candle, "volume", None)
            vol_val = None
            if raw_vol is not None:
                try:
                    numeric_vol = float(raw_vol)
                    if math.isfinite(numeric_vol) and numeric_vol >= 0:
                        vol_val = int(round(numeric_vol))
                except (TypeError, ValueError):
                    vol_val = None
            valid_bars.append((candle.timestamp, round(close, 2), vol_val))
        if len(valid_bars) < 2:
            return None
        valid_bars.sort(key=lambda item: item[0].date())
        cutoff = valid_bars[-1][0].date() - timedelta(days=31)
        window = [(ts, price, vol) for ts, price, vol in valid_bars if ts.date() >= cutoff]
        if len(window) < 2:
            window = valid_bars[-22:]
        return {
            "period": "1mo",
            "dates": [ts.strftime("%Y-%m-%d") for ts, _, _ in window],
            "prices": [price for _, price, _ in window],
            "volumes": [vol for _, _, vol in window],
        }

    def get_technical_setup(
        self, ticker: str, *, sector: Optional[str] = None
    ) -> Dict[str, Any]:
        """Fast, cached daily technical setup without FinBERT or fundamental fetches."""
        symbol = (ticker or "").strip().upper()
        if not symbol:
            return {
                "ticker": "",
                "error": "Ticker is required",
                "technical_report": None,
                "technical_brief": None,
            }

        def _fetch_target() -> List[Any]:
            if hasattr(self.repository, "get_daily_candles"):
                hist = self.repository.get_daily_candles(symbol, period="2y")
            else:
                market = getattr(self.repository, "market_data", None)
                hist = market.get_price_history(symbol, period="2y") if market else None
            candles = getattr(hist, "candles", None)
            return list(candles) if isinstance(candles, (list, tuple)) else []

        def _fetch_bench(bench_sym: str) -> List[Any]:
            if hasattr(self.repository, "get_benchmark_candles"):
                hist = self.repository.get_benchmark_candles(bench_sym, period="2y")
            else:
                market = getattr(self.repository, "market_data", None)
                hist = market.get_price_history(bench_sym, period="2y") if market else None
            candles = getattr(hist, "candles", None)
            return list(candles) if isinstance(candles, (list, tuple)) else []

        def _fetch_live_price() -> Optional[float]:
            try:
                if hasattr(self.repository, "get_quote"):
                    quote_resp = self.repository.get_quote(symbol)
                    if isinstance(quote_resp, dict) and quote_resp.get("status", "ok") == "ok":
                        qdata = quote_resp.get("data")
                        if isinstance(qdata, dict):
                            raw = qdata.get("price")
                            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                                val = float(raw)
                                if math.isfinite(val) and val > 0:
                                    return val
                    elif hasattr(quote_resp, "price"):
                        raw = getattr(quote_resp, "price", None)
                        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                            val = float(raw)
                            if math.isfinite(val) and val > 0:
                                return val
            except Exception:
                return None
            return None

        try:
            target_candles = _fetch_target()
            sector_etf = resolve_sector_etf(sector)
            spy_candles: List[Any] = []
            sector_candles: List[Any] = []
            vix_candles: List[Any] = []
            live_price: Optional[float] = None

            if len(target_candles) >= 50:
                futures: Dict[str, Any] = {}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures["quote"] = pool.submit(_fetch_live_price)
                    if symbol != "SPY":
                        futures["spy"] = pool.submit(_fetch_bench, "SPY")
                    if sector_etf and sector_etf != symbol:
                        futures["sector"] = pool.submit(_fetch_bench, sector_etf)
                    if symbol != "^VIX":
                        futures["vix"] = pool.submit(_fetch_bench, "^VIX")
                    for key, fut in futures.items():
                        try:
                            val = fut.result(timeout=4.0)
                        except (FuturesTimeoutError, Exception):
                            val = None if key == "quote" else []
                        if key == "quote":
                            live_price = val
                        elif key == "spy" and isinstance(val, list):
                            spy_candles = val
                        elif key == "sector" and isinstance(val, list):
                            sector_candles = val
                        elif key == "vix" and isinstance(val, list):
                            vix_candles = val
            elif target_candles:
                live_price = _fetch_live_price()

            reconciled_candles = reconcile_candles_with_live_price(target_candles, live_price)
            report = analyze_technical(
                reconciled_candles,
                symbol=symbol,
                spy_candles=spy_candles or None,
                sector_candles=sector_candles or None,
                vix_candles=vix_candles or None,
                sector=sector,
                sector_etf=sector_etf,
            )
            return {
                "ticker": symbol,
                "technical_report": report.to_dict(),
                "technical_brief": to_brief_dict(report),
            }
        except Exception as exc:
            return {
                "ticker": symbol,
                "error": str(exc),
                "technical_report": None,
                "technical_brief": None,
            }
