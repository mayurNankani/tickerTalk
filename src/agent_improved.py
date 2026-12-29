"""Facade for the legacy multi-horizon stock analysis agent."""

from __future__ import annotations

from typing import Any, Dict, Optional

from src.scoring.constants import (
    FUNDAMENTAL_TOOLTIPS,
    FUNDAMENTALS_MISSING,
    NOT_ENOUGH_DATA,
    SECTOR_WEIGHTS,
    SHORT_HISTORY_NOTE,
    TECHNICAL_TOOLTIPS,
    TECHNICALS_MISSING,
    _format_value,
    missing_component,
)
from src.scoring.fundamental import get_sector_weights, score_fundamental
from src.scoring.horizon_summaries import (
    _HORIZON_REQUIRES,
    _horizon_reason,
    _reason_items,
    _select_horizon_items,
    build_horizon_summaries,
    has_horizon_data,
    horizon_label,
)
from src.scoring.technical import score_technical
from src.tools.base import ResultStatus
from src.tools.company_search import CompanySearch
from src.tools.finnhub_news import FinnhubNewsAgent
from src.tools.fundamental_analysis import FundamentalAnalysis
from src.tools.sentiment_analysis import SentimentAnalyzer
from src.tools.technical_analysis import TechnicalAnalysis


class StockAnalysisAgentImproved:
    """Stock analysis with weighted scoring and data-coverage metrics"""

    def __init__(self):
        self.fundamental_analyzer = FundamentalAnalysis()
        self.technical_analyzer = TechnicalAnalysis()
        self.company_searcher = CompanySearch()
        self.sentiment_analyzer = SentimentAnalyzer()
        self.news_agent = FinnhubNewsAgent()

    def analyze_stock(self, ticker: str) -> Dict[str, Any]:
        """
        Analyze a stock using both fundamental and technical analysis.

        Args:
            ticker (str): The stock ticker symbol

        Returns:
            Dict[str, Any]: Combined analysis results
        """
        # Perform fundamental analysis
        fundamental_result_obj = self.fundamental_analyzer.analyze(ticker)

        # Extract data from ToolResult or use directly if dict
        if hasattr(fundamental_result_obj, "data"):
            fundamental_results = fundamental_result_obj.data if fundamental_result_obj.data else {}
        else:
            fundamental_results = fundamental_result_obj

        # Perform technical analysis
        technical_result_obj = self.technical_analyzer.analyze(ticker)

        # Extract data from ToolResult or use directly if dict
        if hasattr(technical_result_obj, "data"):
            technical_results = technical_result_obj.data if technical_result_obj.data else {}
        else:
            technical_results = technical_result_obj

        # Build human-readable fundamental summary
        fundamental_summary = []
        if isinstance(fundamental_results, dict) and not fundamental_results.get("error"):
            fkeys = [
                "market_cap", "pe_ratio", "peg_ratio", "revenue_growth", "earnings_growth",
                "debt_to_equity", "current_ratio", "profit_margins", "return_on_equity",
            ]
            for k in fkeys:
                v = fundamental_results.get(k)
                if v is not None:
                    value = f"{v:.2f}x" if k == "debt_to_equity" else _format_value(v)
                    fundamental_summary.append(f"{k}: {value} — {FUNDAMENTAL_TOOLTIPS.get(k, '')}")
        else:
            if isinstance(fundamental_results, dict) and fundamental_results.get("error"):
                fundamental_summary.append(f"error: {fundamental_results.get('error')}")

        technical_summary = []
        if isinstance(technical_results, dict) and not technical_results.get("error"):
            tkeys = [
                "current_price", "price_change", "rsi", "macd", "macd_signal", "macd_hist",
                "adx", "bb_width", "atr", "mfi", "sma_20", "sma_50", "sma_20_cross_50",
            ]
            for k in tkeys:
                v = technical_results.get(k)
                if v is not None:
                    technical_summary.append(f"{k}: {_format_value(v)} — {TECHNICAL_TOOLTIPS.get(k, '')}")
        else:
            if isinstance(technical_results, dict) and technical_results.get("error"):
                technical_summary.append(f"error: {technical_results.get('error')}")

        # Combine results
        return {
            "ticker": ticker,
            "fundamental_analysis": fundamental_results,
            "technical_analysis": technical_results,
            "fundamental_summary": fundamental_summary,
            "technical_summary": technical_summary,
        }

    def _get_sector_weights(self, fundamental_data: Dict[str, Any]) -> Dict[str, float]:
        """Get sector-specific weights, defaulting to standard weights"""
        return get_sector_weights(fundamental_data)

    def get_fundamental_recommendation(self, fundamental_data: Dict[str, Any]) -> Dict[str, Any]:
        """Generate recommendation based on fundamental analysis using weighted, continuous scoring."""
        return score_fundamental(
            fundamental_data,
            weights=self._get_sector_weights(fundamental_data),
        )

    @staticmethod
    def _missing_component(summary: str) -> Dict[str, Any]:
        """Neutral score for the composite, clearly marked so it never reads as a HOLD."""
        return missing_component(summary)

    def get_technical_recommendation(self, technical_data: Dict[str, Any]) -> Dict[str, Any]:
        """Generate recommendation based on technical analysis using weighted scoring."""
        return score_technical(technical_data)

    def _get_sentiment_recommendation(self, ticker: str) -> Dict[str, Any]:
        """
        Get news sentiment recommendation.

        Args:
            ticker: Stock ticker symbol

        Returns:
            Dict with sentiment score (0-100), label, summary, confidence and has_data
        """
        def _neutral(summary: str) -> Dict[str, Any]:
            return {"label": "NEUTRAL", "summary": summary, "score": 50, "confidence": 0, "has_data": False}

        try:
            # Check if sentiment analyzer is available
            if not self.sentiment_analyzer.is_available():
                return _neutral("Sentiment analysis unavailable (model not loaded)")

            # Fetch news articles
            news_result = self.news_agent.fetch(ticker, max_items=5, days_back=7)
            if getattr(news_result, "status", None) == ResultStatus.NO_DATA:
                return _neutral("No usable recent news")

            # Preserve concrete adapter errors so users can diagnose configuration issues.
            news_error = (getattr(news_result, "error", "") or "").strip() if news_result else ""
            if news_error:
                if "api key" in news_error.lower() or "finnhub" in news_error.lower():
                    return _neutral("Sentiment unavailable (Finnhub API key not configured)")
                return _neutral(f"Sentiment unavailable ({news_error})")

            # Check if news fetch was successful
            if not news_result or not news_result.data or not news_result.data.get("news"):
                return _neutral("No usable recent news")

            articles = news_result.data["news"]

            # Analyze sentiment
            sentiment_result = self.sentiment_analyzer.analyze_news_articles(articles)

            article_count = sentiment_result.get("article_count", 0)
            if not article_count:
                return _neutral("No usable recent news")
            overall_score = sentiment_result["overall_score"]
            overall_sentiment = sentiment_result["overall_sentiment"]
            confidence = sentiment_result["confidence"]

            # Determine label based on score
            if overall_score >= 60:
                label = "POSITIVE"
            elif overall_score <= 40:
                label = "NEGATIVE"
            else:
                label = "NEUTRAL"

            # No commas or semicolons: the card splits reasons into bullets on them
            noun = "article" if article_count == 1 else "articles"
            summary = (
                f"{overall_sentiment.capitalize()} news "
                f"({sentiment_result['positive_count']} positive / "
                f"{sentiment_result['negative_count']} negative / "
                f"{sentiment_result['neutral_count']} neutral of {article_count} {noun})"
            )

            return {
                "label": label,
                "summary": summary,
                "score": round(overall_score, 1),
                "confidence": round(confidence, 1),
                "article_count": article_count,
                "has_data": True,
            }

        except Exception as e:
            print(f"Error in sentiment recommendation: {e}")
            return _neutral("Sentiment unavailable (analysis error)")

    def get_recommendation(self, ticker: str) -> Dict[str, Any]:
        """
        Get comprehensive buy/sell/hold recommendations with confidence scores.

        Args:
            ticker (str): The stock ticker symbol

        Returns:
            Dict with short_term, medium_term, long_term recommendations plus scores
        """
        analysis = self.analyze_stock(ticker)
        fund_raw = analysis.get("fundamental_analysis")
        if not isinstance(fund_raw, dict):
            fund_raw = {}
        company_profile = {
            "business_summary": fund_raw.get("business_summary"),
            "sector": fund_raw.get("sector"),
            "industry": fund_raw.get("industry"),
        }
        fundamental_rec = self.get_fundamental_recommendation(analysis["fundamental_analysis"])
        technical_rec = self.get_technical_recommendation(analysis["technical_analysis"])

        # Get sentiment analysis from news
        sentiment_rec = self._get_sentiment_recommendation(ticker)
        sentiment_score = sentiment_rec.get("score", 50)
        sentiment_confidence = sentiment_rec.get("confidence", 0)

        t_score = technical_rec.get("score", 50)
        f_score = fundamental_rec.get("score", 50)
        t_conf = technical_rec.get("confidence", 0)
        f_conf = fundamental_rec.get("confidence", 0)
        summaries = build_horizon_summaries(fundamental_rec, technical_rec, sentiment_rec)

        def _term(horizon: str, score: float, confidence: float, fallback: str) -> Dict[str, Any]:
            if not has_horizon_data(horizon, fundamental_rec, technical_rec):
                return {"label": "N/A", "summary": summaries[horizon], "score": None, "confidence": 0}
            return {
                "label": horizon_label(score),
                "summary": summaries[horizon] or fallback,
                "score": round(score, 1),
                "confidence": round(confidence, 1),
            }

        # Short-term (1 week): 80% Technical, 20% Sentiment (momentum + news)
        short_term = _term(
            "short",
            (t_score * 0.8) + (sentiment_score * 0.2),
            t_conf * 0.8 + sentiment_confidence * 0.2,
            technical_rec.get("summary", ""),
        )

        # Medium-term (3 months): 55% Fundamental, 35% Technical, 10% Sentiment
        medium_term = _term(
            "medium",
            (f_score * 0.55) + (t_score * 0.35) + (sentiment_score * 0.10),
            f_conf * 0.55 + t_conf * 0.35 + sentiment_confidence * 0.10,
            "No combined rationale available.",
        )

        # Long-term (6-12 months): 80% Fundamental, 20% Technical (no sentiment)
        long_term = _term(
            "long",
            (f_score * 0.8) + (t_score * 0.2),
            f_conf * 0.8 + t_conf * 0.2,
            fundamental_rec.get("summary", ""),
        )

        return {
            "short_term": short_term,
            "medium_term": medium_term,
            "long_term": long_term,
            "fundamental": fundamental_rec,
            "technical": technical_rec,
            "sentiment": sentiment_rec,
            "company_profile": company_profile,
        }

    # Keep the existing search methods
    def find_ticker(self, company_name: str) -> Dict[str, Any]:
        """Search for a company's ticker symbol by name."""
        result_obj = self.company_searcher.analyze(company_name)

        if hasattr(result_obj, "data"):
            return result_obj.data if result_obj.data else {"matches": [], "count": 0}
        return result_obj

    def get_best_ticker_match(self, company_name: str) -> Optional[str]:
        """Get the most likely ticker symbol for a company name."""
        matches = self.find_ticker(company_name)

        if matches and isinstance(matches, dict):
            match_list = matches.get("matches", [])
            if match_list and len(match_list) > 0:
                return match_list[0].get("symbol")

        return None


__all__ = [
    "FUNDAMENTALS_MISSING",
    "FUNDAMENTAL_TOOLTIPS",
    "NOT_ENOUGH_DATA",
    "SECTOR_WEIGHTS",
    "SHORT_HISTORY_NOTE",
    "StockAnalysisAgentImproved",
    "TECHNICALS_MISSING",
    "TECHNICAL_TOOLTIPS",
    "_HORIZON_REQUIRES",
    "_format_value",
    "_horizon_reason",
    "_reason_items",
    "_select_horizon_items",
    "build_horizon_summaries",
    "has_horizon_data",
    "horizon_label",
]
