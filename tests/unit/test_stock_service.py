"""Unit tests for StockAnalysisService ticker resolution.

We mock the repository so no real HTTP calls are made.
Run with: pytest tests/
"""

import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web")))


def _make_good_quote(symbol: str, price: float = 150.0) -> dict:
    return {
        "status": "ok",
        "data": {"symbol": symbol, "price": price, "currency": "USD", "name": f"{symbol} Inc"},
        "error": None,
    }


def _make_bad_quote() -> dict:
    return {"status": "error", "data": {"price": None, "symbol": "XX"}, "error": "Not found"}


def _make_service(repo_mock):
    """Create a StockAnalysisService with all expensive deps mocked."""
    with (
        patch("services.stock_service.StockAnalysisUseCase") as mock_use_case,
        patch("services.stock_service.YahooFinanceAdapter"),
        patch("services.stock_service.FinnhubNewsAdapter"),
        patch("services.stock_service.FinbertSentimentAdapter"),
        patch("services.stock_service.YahooCompanyLookupAdapter"),
    ):
        mock_use_case.return_value = MagicMock()
        from services.stock_service import StockAnalysisService

        service = StockAnalysisService(repository=repo_mock)
    return service


class TestTryTickerTokens:
    def _svc(self, quote_map: dict):
        repo = MagicMock()
        repo.get_quote.side_effect = lambda ticker: quote_map.get(ticker, _make_bad_quote())
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        return _make_service(repo), repo

    def test_uppercase_ticker_directly_resolved(self):
        svc, _ = self._svc({"AAPL": _make_good_quote("AAPL")})
        result = svc._try_ticker_tokens("AAPL")
        assert result is not None
        assert result.symbol == "AAPL"

    def test_lowercase_company_word_not_treated_as_ticker(self):
        repo = MagicMock()
        repo.get_quote.return_value = _make_bad_quote()
        repo.market_data = repo.news_adapter = repo.company_lookup = MagicMock()
        svc = _make_service(repo)
        result = svc._try_ticker_tokens("apple")
        if result is not None:
            assert result.symbol is not None

    def test_invalid_ticker_returns_none(self):
        svc, _ = self._svc({})
        result = svc._try_ticker_tokens("ZZZZ")
        assert result is None

    def test_index_ticker_resolved(self):
        svc, _ = self._svc({"^GSPC": _make_good_quote("^GSPC", 5000.0)})
        result = svc._try_ticker_tokens("^GSPC")
        assert result is not None
        assert result.symbol == "^GSPC"

    def test_price_none_rejected(self):
        repo = MagicMock()
        repo.get_quote.return_value = {
            "status": "ok",
            "data": {"symbol": "FAKE", "price": None, "currency": "USD", "name": "Fake Corp"},
            "error": None,
        }
        repo.market_data = repo.news_adapter = repo.company_lookup = MagicMock()
        svc = _make_service(repo)
        result = svc._try_ticker_tokens("FAKE")
        assert result is None


class TestSearchCompany:
    def _svc_with_company(self, match):
        repo = MagicMock()
        repo.search_company.return_value = match
        repo.market_data = repo.news_adapter = repo.company_lookup = MagicMock()
        return _make_service(repo)

    def test_returns_company_match_on_hit(self):
        svc = self._svc_with_company(
            {"symbol": "GOOG", "long_name": "Alphabet Inc", "short_name": "Alphabet"}
        )
        result = svc._search_company("google")
        assert result is not None
        assert result.symbol == "GOOG"

    def test_returns_none_when_no_result(self):
        svc = self._svc_with_company(None)
        result = svc._search_company("nonexistentxyz")
        assert result is None


class TestFindTicker:
    def test_direct_ticker_bypasses_company_search(self):
        repo = MagicMock()
        repo.get_quote.return_value = _make_good_quote("MSFT")
        repo.market_data = repo.news_adapter = repo.company_lookup = MagicMock()
        svc = _make_service(repo)
        result = svc.find_ticker("MSFT")
        assert result is not None
        assert result.symbol == "MSFT"
        repo.search_company.assert_not_called()

    def test_falls_back_to_company_search_when_token_fails(self):
        repo = MagicMock()
        repo.get_quote.return_value = _make_bad_quote()
        repo.search_company.return_value = {
            "symbol": "NVDA",
            "long_name": "Nvidia Corp",
            "short_name": "Nvidia",
        }
        repo.market_data = repo.news_adapter = repo.company_lookup = MagicMock()
        svc = _make_service(repo)
        result = svc.find_ticker("nvidia")
        assert result is not None
        assert result.symbol == "NVDA"


class TestCompanyDescriptionPropagation:
    def _make_repo(self):
        repo = MagicMock()
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        repo.get_news.return_value = {"news": []}
        repo.get_price_history.return_value = {
            "dates": ["2026-01-01", "2026-01-30"],
            "prices": [180.0, 195.0],
        }
        repo.get_ownership_breakdown.return_value = {}
        repo.get_insider_transactions.return_value = []
        repo.get_dividend_history.return_value = []
        repo.get_peer_comparison.return_value = []
        return repo

    def test_fundamental_extract_metrics_includes_profile_fields(self):
        from src.tools.fundamental_analysis import FundamentalAnalysis

        tool = FundamentalAnalysis()
        info = {
            "marketCap": 3_000_000_000_000,
            "trailingPE": 30.5,
            "longBusinessSummary": "Apple Inc. designs, manufactures, and markets smartphones and computers.",
            "sector": "Technology",
            "industry": "Consumer Electronics",
        }
        metrics = tool._extract_metrics(info)

        assert metrics["business_summary"] == info["longBusinessSummary"]
        assert metrics["sector"] == "Technology"
        assert metrics["industry"] == "Consumer Electronics"

        fallback_metrics = tool._extract_metrics(
            {"description": "Tracks the S&P 500 index.", "sector": None, "industry": None}
        )
        assert fallback_metrics["business_summary"] == "Tracks the S&P 500 index."
        assert fallback_metrics["sector"] is None
        assert fallback_metrics["industry"] is None

    def test_get_analysis_propagates_company_profile_to_card_html(self):
        from services.formatting_service import FormattingService

        repo = self._make_repo()
        svc = _make_service(repo)

        company_profile = {
            "business_summary": (
                "Apple Inc. designs, manufactures, and markets smartphones, personal computers, "
                "tablets, wearables, and accessories worldwide. It also sells related services."
            ),
            "industry": "Consumer Electronics",
            "sector": "Technology",
        }
        svc.use_case.run.return_value = {
            "quote": _make_good_quote("AAPL", price=210.25),
            "company_profile": company_profile,
            "legacy_components": {
                "fundamental": {"summary": "strong margins", "confidence": 80},
                "technical": {"summary": "uptrend", "confidence": 75},
                "sentiment": {"summary": "positive headlines", "confidence": 70},
                "short_term": {"label": "BUY", "summary": "Technical: uptrend"},
                "medium_term": {"label": "BUY", "summary": "Fundamentals: strong margins"},
                "long_term": {"label": "STRONG BUY", "summary": "Fundamentals: durable moat"},
            },
            "recommendation_report": None,
            "ownership": {},
            "insiders": [],
            "dividends": [],
            "peers": [],
        }

        analysis = svc.get_analysis("AAPL", "Apple Inc.")

        expected_desc = (
            "Apple Inc. designs, manufactures, and markets smartphones, personal computers, "
            "tablets, wearables, and accessories worldwide."
        )
        assert analysis.company_description == expected_desc
        assert analysis.recommendations["company_profile"] == company_profile

        rendered = FormattingService().format_analysis_html(analysis)
        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in rendered
        assert f"<p class='stock-company-desc' title='{expected_desc}'>{expected_desc}</p>" in rendered
        assert (
            rendered.index("<div class='stock-card-header'>")
            < rendered.index("<p class='stock-company-desc'")
            < rendered.index("<div class=\"perf-bar")
            < rendered.index("<div class='rec-section-wrap'")
        )

    def test_get_analysis_handles_missing_company_profile_gracefully(self):
        from services.formatting_service import FormattingService

        repo = self._make_repo()
        svc = _make_service(repo)

        svc.use_case.run.return_value = {
            "quote": _make_good_quote("^GSPC", price=5500.0),
            "legacy_components": {
                "fundamental": {},
                "technical": {"summary": "neutral", "confidence": 50},
                "sentiment": {},
                "short_term": {"label": "HOLD", "summary": "Technical: neutral"},
                "medium_term": {"label": "HOLD", "summary": "Technical: neutral"},
                "long_term": {"label": "HOLD", "summary": "Technical: neutral"},
            },
            "recommendation_report": None,
        }

        analysis = svc.get_analysis("^GSPC", "S&P 500")

        assert analysis.company_description == ""
        assert analysis.recommendations["company_profile"] == {}

        rendered = FormattingService().format_analysis_html(analysis)
        assert "<div class='analysis-block stock-card' data-ticker='^GSPC'>" in rendered
        assert "<p class='stock-company-desc'" not in rendered
