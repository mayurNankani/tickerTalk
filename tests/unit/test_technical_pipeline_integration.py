"""Integration tests for the daily technical engine across repository, use case,
stock service, tool executor, and agent service.

100% isolated mocks/fixtures — zero live network calls.
"""

from __future__ import annotations

import json
import math
import os
import sys
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

# Ensure repo root and web/ are importable identically to production web app
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_WEB_DIR = os.path.join(_REPO_ROOT, "web")
for _path in (_REPO_ROOT, _WEB_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from application.use_cases.run_stock_analysis import StockAnalysisUseCase
from core.analysis.recommendation_engine import (
    RATING_THRESHOLDS,
    WEIGHTS,
    ComponentScores,
    compute_weighted_score,
    derive_rating,
)
from core.analysis.technical import (
    analyze_technical,
    reconcile_candles_with_live_price,
    to_brief_dict,
)
from core.models.company import CompanyIdentity
from core.models.price import Candle, PriceHistory
from core.models.quote import StockQuote
from src.agent_improved import NOT_ENOUGH_DATA
from utils.cache import benchmark_cache, history_cache, ohlcv_cache


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_caches():
    ohlcv_cache.clear()
    benchmark_cache.clear()
    history_cache.clear()
    yield
    ohlcv_cache.clear()
    benchmark_cache.clear()
    history_cache.clear()


def _trading_dates(count: int, start: date = date(2024, 6, 3)) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_uptrend_history(
    symbol: str,
    n: int = 320,
    *,
    extended_tail: bool = False,
    start_price: float = 100.0,
) -> PriceHistory:
    days = _trading_dates(n)
    pattern = (0.0055, 0.0045, 0.0040, -0.0042, 0.0048)
    candles: list[Candle] = []
    price = start_price
    for idx, day in enumerate(days):
        if extended_tail and idx >= n - 6:
            ret = 0.028
        else:
            ret = pattern[idx % len(pattern)]
        prev = price
        price = prev * (1.0 + ret)
        open_p = prev + 0.3 * (price - prev)
        hi = max(open_p, price) * 1.0045
        lo = min(open_p, price) * 0.9955
        vol = 1_900_000 if ret >= 0 else 1_000_000
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=open_p,
                high=hi,
                low=lo,
                close=price,
                volume=vol,
            )
        )
    return PriceHistory(symbol=symbol, candles=candles)


def _make_benchmark_history(
    symbol: str, n: int = 320, *, start_price: float = 500.0, drift: float = 0.00035
) -> PriceHistory:
    days = _trading_dates(n)
    candles: list[Candle] = []
    price = start_price
    for idx, day in enumerate(days):
        ret = drift + 0.0004 * math.sin(idx / 7.0)
        prev = price
        price = prev * (1.0 + ret)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=prev,
                high=max(prev, price) * 1.003,
                low=min(prev, price) * 0.997,
                close=price,
                volume=50_000_000,
            )
        )
    return PriceHistory(symbol=symbol, candles=candles)


def _make_vix_history(n: int = 320, level: float = 16.5) -> PriceHistory:
    days = _trading_dates(n)
    candles = [
        Candle(
            timestamp=datetime(day.year, day.month, day.day, 16, 0),
            open=level,
            high=level + 0.5,
            low=level - 0.5,
            close=level,
            volume=0,
        )
        for day in days
    ]
    return PriceHistory(symbol="^VIX", candles=candles)


def _make_legacy_agent(
    *,
    fundamental_score: float = 72.0,
    fundamental_has_data: bool = True,
    technical_score: float = 68.0,
    technical_has_data: bool = True,
    sentiment_score: float = 64.0,
    sector: str = "Technology",
) -> MagicMock:
    agent = MagicMock()
    agent.get_recommendation.return_value = {
        "fundamental": {
            "score": fundamental_score,
            "label": "BUY" if fundamental_has_data else "N/A",
            "summary": "Healthy revenue and margin growth" if fundamental_has_data else NOT_ENOUGH_DATA,
            "confidence": 82.0 if fundamental_has_data else 0.0,
            "has_data": fundamental_has_data,
        },
        "technical": {
            "score": technical_score,
            "label": "BUY" if technical_has_data else "N/A",
            "summary": "Legacy technical summary" if technical_has_data else NOT_ENOUGH_DATA,
            "confidence": 75.0 if technical_has_data else 0.0,
            "has_data": technical_has_data,
        },
        "sentiment": {
            "score": sentiment_score,
            "label": "BUY",
            "summary": "Constructive recent news tone",
            "confidence": 70.0,
            "has_data": True,
        },
        "company_profile": {
            "sector": sector,
            "industry": "Consumer Electronics",
            "business_summary": "Designs consumer electronics and software ecosystems.",
        },
    }
    return agent


def _make_use_case(
    *,
    market_data: MagicMock,
    repository: MagicMock | None = None,
    legacy_agent: MagicMock | None = None,
    symbol: str = "AAPL",
) -> StockAnalysisUseCase:
    company_lookup = MagicMock()
    company_lookup.search.return_value = [
        CompanyIdentity(symbol=symbol, long_name=f"{symbol} Inc.", short_name=symbol)
    ]
    news_adapter = MagicMock()
    sentiment_adapter = MagicMock()
    return StockAnalysisUseCase(
        market_data=market_data,
        news_adapter=news_adapter,
        sentiment_adapter=sentiment_adapter,
        company_lookup=company_lookup,
        repository=repository,
        legacy_agent=legacy_agent or _make_legacy_agent(),
    )


# ---------------------------------------------------------------------------
# 1. StockRepository daily candle & benchmark caching + fail-open
# ---------------------------------------------------------------------------


class TestStockRepositoryCandleCaching:
    def _repo_with_mock_market(self) -> tuple[object, MagicMock]:
        from repositories.stock_repository import StockRepository

        repo = StockRepository.__new__(StockRepository)
        repo.market_data = MagicMock()
        return repo, repo.market_data

    def test_get_daily_candles_caches_in_ohlcv_cache_and_reuses(self):
        repo, market_mock = self._repo_with_mock_market()
        hist = _make_uptrend_history("AAPL", n=60)
        market_mock.get_price_history.return_value = hist

        first = repo.get_daily_candles("aapl", period="2y")
        second = repo.get_daily_candles("AAPL", period="2y")

        assert len(first.candles) == 60
        assert second is first
        assert ohlcv_cache.get("ohlcv:AAPL:2y") is hist
        assert market_mock.get_price_history.call_count == 1

    def test_get_benchmark_candles_caches_in_benchmark_cache_and_reuses(self):
        repo, market_mock = self._repo_with_mock_market()
        spy_hist = _make_benchmark_history("SPY", n=60)
        market_mock.get_price_history.return_value = spy_hist

        first = repo.get_benchmark_candles("spy", period="2y")
        second = repo.get_benchmark_candles("SPY", period="2y")

        assert len(first.candles) == 60
        assert second is first
        assert benchmark_cache.get("bench:SPY:2y") is spy_hist
        assert market_mock.get_price_history.call_count == 1

    def test_daily_and_benchmark_candles_fail_open_on_adapter_exception(self):
        repo, market_mock = self._repo_with_mock_market()
        market_mock.get_price_history.side_effect = RuntimeError("Yahoo timeout")

        daily = repo.get_daily_candles("MSFT", period="2y")
        bench = repo.get_benchmark_candles("SPY", period="2y")

        assert isinstance(daily, PriceHistory)
        assert daily.symbol == "MSFT"
        assert daily.candles == []
        assert ohlcv_cache.get("ohlcv:MSFT:2y") is None

        assert isinstance(bench, PriceHistory)
        assert bench.symbol == "SPY"
        assert bench.candles == []
        assert benchmark_cache.get("bench:SPY:2y") is None


# ---------------------------------------------------------------------------
# 2. StockAnalysisUseCase integration tests
# ---------------------------------------------------------------------------


class TestStockAnalysisUseCaseTechnicalIntegration:
    def test_per_horizon_technical_scores_feed_untouched_weights_and_thresholds(self):
        # Verify recommendation engine constants remain untouched
        assert WEIGHTS["short"] == {"technical": 0.80, "sentiment": 0.20, "fundamental": 0.0}
        assert WEIGHTS["medium"] == {"fundamental": 0.55, "technical": 0.35, "sentiment": 0.10}
        assert WEIGHTS["long"] == {"fundamental": 0.80, "technical": 0.20, "sentiment": 0.0}
        assert RATING_THRESHOLDS == [(70.0, "buy"), (40.0, "hold"), (0.0, "sell")]

        # Extended uptrend guarantees distinct short vs medium vs long technical sub-scores
        aapl_hist = _make_uptrend_history("AAPL", n=320, extended_tail=True)
        spy_hist = _make_benchmark_history("SPY", n=320)
        xlk_hist = _make_benchmark_history("XLK", n=320, start_price=220.0, drift=0.0004)
        vix_hist = _make_vix_history(n=320, level=15.0)

        market_data = MagicMock()
        market_data.get_quote.return_value = StockQuote(symbol="AAPL", price=210.0, name="Apple Inc.")

        repo = MagicMock()
        repo.get_daily_candles.return_value = aapl_hist
        repo.get_benchmark_candles.side_effect = lambda sym, period="2y": {
            "SPY": spy_hist,
            "XLK": xlk_hist,
            "^VIX": vix_hist,
        }[sym]
        repo.get_earnings.return_value = {"status": "ok", "data": {"next_earnings": None}}
        repo.get_ownership_breakdown.return_value = {}
        repo.get_insider_transactions.return_value = []
        repo.get_dividend_history.return_value = []
        repo.get_peer_comparison.return_value = []

        legacy_agent = _make_legacy_agent(
            fundamental_score=74.0,
            technical_score=40.0,  # should be replaced by pure daily engine
            sentiment_score=62.0,
            sector="Technology",
        )

        use_case = _make_use_case(
            market_data=market_data, repository=repo, legacy_agent=legacy_agent, symbol="AAPL"
        )
        presentation = use_case.run("AAPL")

        tech_report = presentation["technical_report"]
        tech_brief = presentation["technical_brief"]
        rec_report = presentation["recommendation_report"]

        assert isinstance(tech_report, dict) and tech_report["has_data"] is True
        assert isinstance(tech_brief, dict) and tech_brief["has_data"] is True
        assert rec_report["technical_score"] == tech_report["score"]

        h_tech = tech_brief["horizon_scores"]
        # Sub-scores must be distinct across horizons (not a single duplicated scalar)
        assert len({h_tech["short"], h_tech["medium"], h_tech["long"]}) >= 2

        # Every horizon composite & rating must match recommendation_engine math
        leg_comp = presentation["legacy_components"]
        f_conf = leg_comp["fundamental"].get("confidence")
        t_conf = leg_comp["technical"].get("confidence")
        s_has = bool(leg_comp["sentiment"].get("has_data", False))
        s_conf = leg_comp["sentiment"].get("confidence") if s_has else None
        for horizon in ("short", "medium", "long"):
            expected_comp = round(
                compute_weighted_score(
                    horizon,
                    ComponentScores(
                        fundamental=74.0,
                        technical=float(h_tech[horizon]),
                        sentiment=62.0,
                        sentiment_has_data=s_has,
                        fundamental_confidence=f_conf,
                        technical_confidence=t_conf,
                        sentiment_confidence=s_conf,
                    ),
                ),
                2,
            )
            expected_rating = derive_rating(expected_comp)
            actual = rec_report["horizons"][horizon]
            assert actual["score"] == expected_comp
            assert actual["rating"] == expected_rating

    def test_graceful_fail_open_when_benchmarks_and_earnings_raise(self):
        aapl_hist = _make_uptrend_history("AAPL", n=300)
        market_data = MagicMock()
        market_data.get_quote.return_value = StockQuote(symbol="AAPL", price=210.0, name="Apple Inc.")

        repo = MagicMock()
        repo.get_daily_candles.return_value = aapl_hist
        repo.get_benchmark_candles.side_effect = RuntimeError("Benchmark fetch failed")
        repo.get_earnings.side_effect = RuntimeError("Earnings fetch failed")
        repo.get_ownership_breakdown.return_value = {}
        repo.get_insider_transactions.return_value = []
        repo.get_dividend_history.return_value = []
        repo.get_peer_comparison.return_value = []

        use_case = _make_use_case(market_data=market_data, repository=repo, symbol="AAPL")
        presentation = use_case.run("AAPL")

        assert presentation["technical_report"] is not None
        assert presentation["technical_report"]["has_data"] is True
        assert presentation["technical_brief"]["regime"]["market"] == "unknown"
        assert presentation["technical_brief"]["relative_strength"]["spy"] is None
        assert presentation["recommendation_report"]["technical_score"] == presentation["technical_report"]["score"]

    def test_legacy_fallback_when_market_data_returns_under_50_candles(self):
        short_hist = _make_uptrend_history("AAPL", n=15)
        market_data = MagicMock()
        market_data.get_quote.return_value = StockQuote(symbol="AAPL", price=150.0, name="Apple Inc.")
        market_data.get_price_history.return_value = short_hist

        legacy_agent = _make_legacy_agent(
            fundamental_score=70.0,
            technical_score=68.5,
            technical_has_data=True,
            sentiment_score=60.0,
        )

        use_case = _make_use_case(
            market_data=market_data, repository=None, legacy_agent=legacy_agent, symbol="AAPL"
        )
        presentation = use_case.run("AAPL")

        assert presentation["technical_report"] is None
        assert presentation["technical_brief"] is None
        assert presentation["recommendation_report"]["technical_score"] == 68.5
        assert presentation["legacy_components"]["technical"]["summary"] == "Legacy technical summary"

    def test_unrated_na_semantics_when_both_candles_and_legacy_lack_data(self):
        market_data = MagicMock()
        market_data.get_quote.return_value = StockQuote(symbol="NEWIPO", price=42.0, name="New IPO")
        market_data.get_price_history.return_value = _make_uptrend_history("NEWIPO", n=12)

        # Case A: both fundamental and technical lack data -> all three horizons N/A
        legacy_agent = _make_legacy_agent(
            fundamental_score=50.0,
            fundamental_has_data=False,
            technical_score=50.0,
            technical_has_data=False,
            sentiment_score=55.0,
        )
        use_case = _make_use_case(
            market_data=market_data, repository=None, legacy_agent=legacy_agent, symbol="NEWIPO"
        )
        presentation = use_case.run("NEWIPO")

        assert presentation["technical_report"] is not None
        assert presentation["technical_report"]["has_data"] is False
        assert presentation["technical_report"]["label"] == "N/A"
        for horizon in ("short", "medium", "long"):
            h = presentation["recommendation_report"]["horizons"][horizon]
            assert h["rating"] == "n/a"
            assert h["score"] is None
            assert NOT_ENOUGH_DATA in h["reasons"]

        # Case B: empty candles + legacy has_data=False, fundamental has_data=True -> short is N/A
        market_data.get_price_history.return_value = PriceHistory(symbol="NEWIPO", candles=[])
        legacy_agent_b = _make_legacy_agent(
            fundamental_score=76.0,
            fundamental_has_data=True,
            technical_score=50.0,
            technical_has_data=False,
            sentiment_score=55.0,
        )
        use_case_b = _make_use_case(
            market_data=market_data, repository=None, legacy_agent=legacy_agent_b, symbol="NEWIPO"
        )
        pres_b = use_case_b.run("NEWIPO")
        assert pres_b["recommendation_report"]["horizons"]["short"]["rating"] == "n/a"
        assert pres_b["recommendation_report"]["horizons"]["short"]["score"] is None
        assert pres_b["recommendation_report"]["horizons"]["medium"]["rating"] == "n/a"
        assert pres_b["recommendation_report"]["horizons"]["long"]["rating"] != "n/a"


# ---------------------------------------------------------------------------
# 3. StockAnalysisService integration tests
# ---------------------------------------------------------------------------


class TestStockAnalysisServiceTechnicalIntegration:
    def _make_service(self, repo_mock):
        with (
            patch("services.stock_service.StockAnalysisUseCase") as mock_uc_cls,
            patch("services.stock_service.YahooFinanceAdapter"),
            patch("services.stock_service.FinnhubNewsAdapter"),
            patch("services.stock_service.FinbertSentimentAdapter") as mock_finbert,
            patch("services.stock_service.YahooCompanyLookupAdapter"),
            patch("services.stock_service.YahooFinanceScreenerAdapter"),
        ):
            mock_uc = MagicMock()
            mock_uc_cls.return_value = mock_uc
            from services.stock_service import StockAnalysisService

            svc = StockAnalysisService(repository=repo_mock)
        return svc, mock_uc, mock_finbert

    def test_get_analysis_propagates_technical_report_and_slices_1mo_from_2y_cache(self):
        aapl_2y = _make_uptrend_history("AAPL", n=300)
        spy_2y = _make_benchmark_history("SPY", n=300)
        report = analyze_technical(aapl_2y.candles, symbol="AAPL", spy_candles=spy_2y.candles)
        report_dict = report.to_dict()
        brief_dict = to_brief_dict(report)

        # Simulate warm 2y OHLCV cache populated during use_case.run()
        ohlcv_cache.set("ohlcv:AAPL:2y", aapl_2y)

        repo = MagicMock()
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        repo.get_news.return_value = {"news": []}
        repo.get_ownership_breakdown.return_value = {}
        repo.get_insider_transactions.return_value = []
        repo.get_dividend_history.return_value = []
        repo.get_peer_comparison.return_value = []

        svc, mock_uc, _ = self._make_service(repo)
        mock_uc.run.return_value = {
            "ticker": "AAPL",
            "company_name": "Apple Inc.",
            "quote": {"price": 210.0, "currency": "USD", "name": "Apple Inc."},
            "company_profile": {"sector": "Technology"},
            "recommendation_report": {
                "ticker": "AAPL",
                "company_name": "Apple Inc.",
                "horizons": {
                    "short": {"horizon": "short", "rating": "buy", "score": 76.0, "reasons": ["ok"]},
                    "medium": {"horizon": "medium", "rating": "buy", "score": 78.0, "reasons": ["ok"]},
                    "long": {"horizon": "long", "rating": "buy", "score": 80.0, "reasons": ["ok"]},
                },
                "fundamental_score": 75.0,
                "technical_score": report.score,
                "sentiment_score": 68.0,
            },
            "technical_report": report_dict,
            "technical_brief": brief_dict,
            "legacy_components": {
                "fundamental": {"score": 75.0, "summary": "Solid", "confidence": 80.0, "has_data": True},
                "technical": {
                    "score": report.score,
                    "summary": report.takeaway,
                    "confidence": report.confidence,
                    "has_data": True,
                    "horizon_summaries": {h: report.horizons[h].summary for h in ("short", "medium", "long")},
                },
                "sentiment": {"score": 68.0, "summary": "Positive", "confidence": 70.0, "has_data": True},
            },
        }

        repo.get_price_history.return_value = {
            "dates": ["2026-01-02 09:30", "2026-01-02 09:35"],
            "prices": [209.5, 210.0],
            "volumes": [520_000, 610_000],
        }
        analysis = svc.get_analysis("AAPL", "Apple Inc.")

        assert analysis.technical_report == report_dict
        assert analysis.recommendations["technical_report"] == report_dict
        assert analysis.recommendations["technical_brief"] == brief_dict

        # Default chart period is 1d with volumes included
        repo.get_price_history.assert_called_once_with("AAPL", period="1d")
        assert analysis.price_history["period"] == "1d"
        assert analysis.price_history["dates"] == ["2026-01-02 09:30", "2026-01-02 09:35"]
        assert analysis.price_history["prices"] == [209.5, 210.0]
        assert analysis.price_history["volumes"] == [520_000, 610_000]

        # When 1d intraday history is empty, falls back to slicing 1mo (with volumes) from cached 2y candles
        repo.get_price_history.reset_mock()
        repo.get_price_history.return_value = {"dates": [], "prices": [], "volumes": []}
        fallback_analysis = svc.get_analysis("AAPL", "Apple Inc.")
        repo.get_price_history.assert_called_once_with("AAPL", period="1d")
        dates = fallback_analysis.price_history["dates"]
        prices = fallback_analysis.price_history["prices"]
        volumes = fallback_analysis.price_history["volumes"]
        assert fallback_analysis.price_history["period"] == "1mo"
        assert len(dates) >= 15
        assert len(dates) <= 25
        assert len(dates) == len(prices) == len(volumes)
        assert dates == sorted(dates)
        assert dates[-1] == aapl_2y.candles[-1].timestamp.strftime("%Y-%m-%d")

    def test_get_technical_setup_returns_brief_without_finbert_or_fundamentals(self):
        aapl_2y = _make_uptrend_history("AAPL", n=300)
        spy_2y = _make_benchmark_history("SPY", n=300)
        xlk_2y = _make_benchmark_history("XLK", n=300, start_price=220.0)
        vix_2y = _make_vix_history(n=300, level=15.0)

        repo = MagicMock()
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        repo.get_daily_candles.return_value = aapl_2y
        repo.get_benchmark_candles.side_effect = lambda sym, period="2y": {
            "SPY": spy_2y,
            "XLK": xlk_2y,
            "^VIX": vix_2y,
        }[sym]

        svc, mock_uc, _ = self._make_service(repo)
        result = svc.get_technical_setup("aapl", sector="Technology")

        assert result["ticker"] == "AAPL"
        assert "error" not in result
        assert result["technical_report"]["has_data"] is True
        assert result["technical_brief"]["has_data"] is True
        assert result["technical_brief"]["regime"]["trend"] == "uptrend"
        assert result["technical_brief"]["relative_strength"]["sector_etf"] == "XLK"

        # Fast technical-only path must NEVER invoke full use-case, fundamentals, or news/FinBERT
        mock_uc.run.assert_not_called()
        repo.get_recommendations.assert_not_called()
        repo.get_news.assert_not_called()
        repo.get_stock_info.assert_not_called()


# ---------------------------------------------------------------------------
# 4. ToolExecutor & AgentService tests
# ---------------------------------------------------------------------------


class TestToolExecutorAndAgentServiceTechnicalIntegration:
    def _build_real_setup(self, ticker: str = "AAPL") -> dict:
        hist = _make_uptrend_history(ticker, n=300)
        spy = _make_benchmark_history("SPY", n=300)
        report = analyze_technical(hist.candles, symbol=ticker, spy_candles=spy.candles, sector="Technology")
        return {
            "ticker": ticker,
            "technical_report": report.to_dict(),
            "technical_brief": to_brief_dict(report),
        }

    def test_tool_executor_get_technical_setup_returns_structured_brief(self):
        from services.agent_tools import ToolExecutor

        setup_payload = self._build_real_setup("AAPL")
        repo = MagicMock()
        stock_service = MagicMock()
        stock_service.get_technical_setup.return_value = setup_payload

        executor = ToolExecutor(repository=repo, stock_service=stock_service)
        result_str, label = executor.execute("get_technical_setup", {"ticker": "aapl"})
        parsed = json.loads(result_str)

        assert "AAPL" in label
        stock_service.get_technical_setup.assert_called_once_with("AAPL")
        assert parsed["symbol"] == "AAPL"
        assert parsed["has_data"] is True
        assert parsed["regime"]["trend"] == "uptrend"
        assert isinstance(parsed["supports"], list)
        assert isinstance(parsed["horizon_scores"], dict)
        assert parsed["invalidation_level"] is not None

        # Error handling
        stock_service.get_technical_setup.side_effect = RuntimeError("boom")
        err_str, _ = executor.execute("get_technical_setup", {"ticker": "AAPL"})
        assert "boom" in json.loads(err_str)["error"]

    def test_tool_executor_run_full_analysis_includes_technical_brief(self):
        from models import StockAnalysis
        from services.agent_tools import ToolExecutor

        setup_payload = self._build_real_setup("NVDA")
        analysis_obj = StockAnalysis(
            ticker="NVDA",
            company_name="NVIDIA Corp.",
            quote={"status": "ok", "data": {"price": 140.0, "currency": "USD"}},
            recommendations={
                "short_term": {"label": "BUY", "summary": "Short ok", "score": 76.0},
                "medium_term": {"label": "BUY", "summary": "Medium ok", "score": 79.0},
                "long_term": {"label": "BUY", "summary": "Long ok", "score": 82.0},
                "fundamental": {"summary": "Strong growth", "score": 80.0},
                "technical": {"summary": "Uptrend", "score": setup_payload["technical_brief"]["score"]},
                "sentiment": {"summary": "Positive", "score": 70.0},
                "technical_brief": setup_payload["technical_brief"],
            },
            news={"news": [{"headline": "NVDA ships next-gen GPUs"}]},
            price_history={"dates": ["2026-01-01"], "prices": [140.0]},
            technical_report=setup_payload["technical_report"],
        )

        stock_service = MagicMock()
        stock_service.get_analysis.return_value = analysis_obj
        formatter = MagicMock()
        formatter.format_analysis_html.return_value = "<div class='analysis-block' data-ticker='NVDA'></div>"

        executor = ToolExecutor(repository=MagicMock(), stock_service=stock_service, formatting_service=formatter)
        result_str, _ = executor.execute("run_full_analysis", {"ticker": "nvda"})
        parsed = json.loads(result_str)

        assert parsed["ticker"] == "NVDA"
        assert parsed["analysis_html"].startswith("<div class='analysis-block'")
        assert parsed["technical_brief"] == setup_payload["technical_brief"]
        assert parsed["technical_brief"]["regime"]["trend"] == "uptrend"

    def test_agent_service_build_indicator_context_uses_cached_technical_setup(self):
        from services.agent_service import AgentService
        from services.agent_tools import ToolExecutor

        setup_payload = self._build_real_setup("AAPL")
        brief = setup_payload["technical_brief"]

        stock_service = MagicMock()
        stock_service.get_technical_setup.return_value = setup_payload
        executor = ToolExecutor(repository=MagicMock(), stock_service=stock_service)
        agent = AgentService(
            llm_service=MagicMock(),
            tool_executor=executor,
            formatting_service=MagicMock(),
        )

        with patch("src.tools.technical_analysis.TechnicalAnalysis") as legacy_ta_cls:
            ctx = agent._build_indicator_context(
                "What do the support levels, resistance, and RSI say for AAPL?",
                "AAPL",
            )

        # Must use cached stock_service.get_technical_setup rather than legacy yfinance TA
        stock_service.get_technical_setup.assert_called_once_with("AAPL")
        legacy_ta_cls.assert_not_called()

        assert "[TECHNICAL DATA for AAPL]" in ctx
        assert f"Trend: {brief['regime']['trend']}" in ctx
        assert f"Volatility: {brief['regime']['volatility']}" in ctx
        assert f"Extension: {brief['regime']['extension']}" in ctx
        assert "Moving averages:" in ctx
        assert "RSI(14):" in ctx
        if brief["supports"]:
            assert f"${brief['supports'][0]['price']:.2f}" in ctx
        if brief["invalidation_level"]:
            assert f"${brief['invalidation_level']['price']:.2f}" in ctx
        assert "never personalized stop-loss" in ctx.lower()


# ---------------------------------------------------------------------------
# 5. Live-price reconciliation with daily candles
# ---------------------------------------------------------------------------


def _make_history_ending_on(
    symbol: str,
    end_day: date,
    *,
    n: int = 260,
    start_price: float = 8.5,
    end_price: float = 20.33,
) -> PriceHistory:
    """Build an ascending n-day weekday candle series ending exactly on ``end_day``."""
    days: list[date] = []
    cur = end_day
    while len(days) < n:
        if cur.weekday() < 5:
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()

    candles: list[Candle] = []
    # Smoothly ramp from start_price to end_price with gentle oscillation for swing highs/lows
    for idx, day in enumerate(days):
        frac = idx / max(1, n - 1)
        base = start_price + (end_price - start_price) * frac
        # Keep the last bar anchored exactly to end_price
        if idx == n - 1:
            close_p = end_price
            open_p = round(end_price * 0.995, 4)
        else:
            wave = 1.0 + 0.03 * math.sin(idx / 6.0)
            close_p = round(base * wave, 4)
            open_p = round(close_p * 0.996, 4)
        hi = round(max(open_p, close_p) * 1.01, 4)
        lo = round(min(open_p, close_p) * 0.99, 4)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=open_p,
                high=hi,
                low=lo,
                close=close_p,
                volume=1_500_000,
            )
        )
    return PriceHistory(symbol=symbol, candles=candles)


class TestLivePriceTechnicalReconciliation:
    def test_crash_from_prior_close_reconciles_levels_and_preserves_daily_delta(self):
        """Regression test for MAAS -40.63% ($20.33 -> $12.07) crash vs stale daily close."""
        from zoneinfo import ZoneInfo

        today_et = datetime.now(ZoneInfo("America/New_York")).date()
        prev_day = today_et - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        hist = _make_history_ending_on(
            "MAAS",
            prev_day,
            n=260,
            start_price=8.50,
            end_price=20.33,
        )
        orig_len = len(hist.candles)
        orig_last = hist.candles[-1]
        orig_last_snapshot = (
            orig_last.timestamp,
            orig_last.open,
            orig_last.high,
            orig_last.low,
            orig_last.close,
            orig_last.volume,
        )

        market_data = MagicMock()
        market_data.get_quote.return_value = StockQuote(
            symbol="MAAS", price=12.07, name="MAAS Holdings"
        )

        repo = MagicMock()
        repo.get_daily_candles.return_value = hist
        repo.get_benchmark_candles.return_value = PriceHistory(symbol="SPY", candles=[])
        repo.get_earnings.return_value = {"status": "ok", "data": {"next_earnings": None}}
        repo.get_ownership_breakdown.return_value = {}
        repo.get_insider_transactions.return_value = []
        repo.get_dividend_history.return_value = []
        repo.get_peer_comparison.return_value = []

        use_case = _make_use_case(market_data=market_data, repository=repo, symbol="MAAS")
        presentation = use_case.run("MAAS")

        brief = presentation["technical_brief"]
        tech_indicators = presentation["legacy_components"]["technical"]["indicators"]
        quote = presentation["quote"]

        # Technical engine must anchor to live $12.07, not yesterday's $20.33
        assert brief["close"] == pytest.approx(12.07, abs=1e-4)
        assert tech_indicators["current_price"] == pytest.approx(12.07, abs=1e-4)
        assert brief["regime"]["trend"] != "uptrend"

        # Every support must be strictly below $12.07; every resistance strictly above $12.07
        assert len(brief["supports"]) >= 1
        assert all(s["price"] < 12.07 for s in brief["supports"])
        assert all(s["distance_pct"] < 0 for s in brief["supports"])

        assert len(brief["resistances"]) >= 1
        assert all(r["price"] > 12.07 for r in brief["resistances"])
        assert all(r["distance_pct"] > 0 for r in brief["resistances"])

        # Invalidation reference must be below $12.07
        assert brief["invalidation_level"] is not None
        assert brief["invalidation_level"]["price"] < 12.07

        # Daily price delta must remain exact against yesterday's $20.33 close
        assert quote["previous_close"] == pytest.approx(20.33, abs=1e-4)
        assert quote["change"] == pytest.approx(12.07 - 20.33, abs=1e-4)
        assert quote["change_pct"] == pytest.approx(-40.63, abs=0.02)

        # Cached candle list and objects must NOT be mutated
        assert len(hist.candles) == orig_len
        assert (
            hist.candles[-1].timestamp,
            hist.candles[-1].open,
            hist.candles[-1].high,
            hist.candles[-1].low,
            hist.candles[-1].close,
            hist.candles[-1].volume,
        ) == orig_last_snapshot

    def test_same_day_stale_candle_is_replaced_without_mutating_original(self):
        today = date(2026, 6, 15)
        yesterday = date(2026, 6, 12)
        c1 = Candle(
            timestamp=datetime(yesterday.year, yesterday.month, yesterday.day, 16, 0),
            open=19.8,
            high=20.4,
            low=19.6,
            close=20.33,
            volume=1_200_000,
        )
        c2 = Candle(
            timestamp=datetime(today.year, today.month, today.day, 16, 0),
            open=20.1,
            high=20.5,
            low=19.9,
            close=20.33,
            volume=400_000,
        )
        original = [c1, c2]

        # Downside intraday move updates close and low, preserves high/open/volume
        down = reconcile_candles_with_live_price(original, 12.07, today_et=today)
        assert len(down) == 2
        assert down[-1] is not c2
        assert down[-1].close == pytest.approx(12.07)
        assert down[-1].low == pytest.approx(12.07)
        assert down[-1].high == pytest.approx(20.5)
        assert down[-1].open == pytest.approx(20.1)
        assert down[-1].volume == 400_000

        # Upside intraday move updates close and high, preserves low
        up = reconcile_candles_with_live_price(original, 22.80, today_et=today)
        assert len(up) == 2
        assert up[-1].close == pytest.approx(22.80)
        assert up[-1].high == pytest.approx(22.80)
        assert up[-1].low == pytest.approx(19.9)

        # Original list and Candle object remain completely untouched
        assert len(original) == 2
        assert original[-1] is c2
        assert c2.close == pytest.approx(20.33)
        assert c2.high == pytest.approx(20.5)
        assert c2.low == pytest.approx(19.9)

    def test_reconcile_appends_in_progress_candle_for_prior_day_and_handles_edge_inputs(self):
        today = date(2026, 6, 15)
        yesterday = date(2026, 6, 12)
        c1 = Candle(
            timestamp=datetime(yesterday.year, yesterday.month, yesterday.day, 16, 0),
            open=20.0,
            high=20.6,
            low=19.9,
            close=20.33,
            volume=1_000_000,
        )
        original = [c1]

        reconciled = reconcile_candles_with_live_price(original, 12.07, today_et=today)
        assert len(reconciled) == 2
        assert reconciled[0] is c1
        assert reconciled[-1].timestamp.date() == today
        assert reconciled[-1].open == pytest.approx(12.07)
        assert reconciled[-1].high == pytest.approx(12.07)
        assert reconciled[-1].low == pytest.approx(12.07)
        assert reconciled[-1].close == pytest.approx(12.07)
        assert reconciled[-1].volume == 0
        assert len(original) == 1

        # Edge inputs: None, NaN, <=0, or matching close -> unmutated shallow copy
        for bad_price in (None, float("nan"), float("inf"), 0.0, -5.0, 20.33):
            out = reconcile_candles_with_live_price(original, bad_price, today_et=today)
            assert out == original
            assert out is not original
        assert reconcile_candles_with_live_price([], 12.07, today_et=today) == []

    def test_get_technical_setup_reconciles_with_live_quote(self):
        from zoneinfo import ZoneInfo

        today_et = datetime.now(ZoneInfo("America/New_York")).date()
        prev_day = today_et - timedelta(days=1)
        while prev_day.weekday() >= 5:
            prev_day -= timedelta(days=1)

        hist = _make_history_ending_on(
            "MAAS",
            prev_day,
            n=260,
            start_price=8.50,
            end_price=20.33,
        )
        orig_len = len(hist.candles)

        repo = MagicMock()
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        repo.get_daily_candles.return_value = hist
        repo.get_benchmark_candles.return_value = PriceHistory(symbol="SPY", candles=[])
        repo.get_quote.return_value = {
            "status": "ok",
            "data": {"price": 12.07, "currency": "USD", "name": "MAAS Holdings"},
        }

        with (
            patch("services.stock_service.StockAnalysisUseCase"),
            patch("services.stock_service.YahooFinanceAdapter"),
            patch("services.stock_service.FinnhubNewsAdapter"),
            patch("services.stock_service.FinbertSentimentAdapter"),
            patch("services.stock_service.YahooCompanyLookupAdapter"),
            patch("services.stock_service.YahooFinanceScreenerAdapter"),
        ):
            from services.stock_service import StockAnalysisService

            svc = StockAnalysisService(repository=repo)

        result = svc.get_technical_setup("MAAS")
        brief = result["technical_brief"]

        assert brief["close"] == pytest.approx(12.07, abs=1e-4)
        assert all(s["price"] < 12.07 for s in brief["supports"])
        assert all(r["price"] > 12.07 for r in brief["resistances"])
        assert brief["invalidation_level"] is not None
        assert brief["invalidation_level"]["price"] < 12.07
        assert len(hist.candles) == orig_len

    def test_trailing_nan_today_candle_is_replaced_with_live_price(self):
        from zoneinfo import ZoneInfo
        from core.analysis.technical import analyze_technical, reconcile_candles_with_live_price

        today_et = datetime.now(ZoneInfo("America/New_York")).date()
        prev_day = today_et - timedelta(days=1)
        hist = _make_history_ending_on(
            "MAAS",
            prev_day,
            n=260,
            start_price=8.50,
            end_price=20.33,
        )
        nan_today = Candle(
            timestamp=datetime(today_et.year, today_et.month, today_et.day, 0, 0),
            open=float("nan"),
            high=float("nan"),
            low=float("nan"),
            close=float("nan"),
            volume=0,
        )
        candles = list(hist.candles) + [nan_today]

        reconciled = reconcile_candles_with_live_price(candles, 12.07, today_et=today_et)
        assert len(reconciled) == len(candles)
        assert reconciled[-1].close == pytest.approx(12.07, abs=1e-4)

        report = analyze_technical(reconciled, symbol="MAAS")
        assert report.indicators.close == pytest.approx(12.07, abs=1e-4)
        assert report.levels.supports
        assert all(s.price < 12.07 for s in report.levels.supports)
        assert all(r.price > 12.07 for r in report.levels.resistances)
        assert report.levels.invalidation_level is not None
        assert report.levels.invalidation_level.price < 12.07
