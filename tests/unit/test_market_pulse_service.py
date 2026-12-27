"""Deterministic unit tests for Market Pulse adapters, repository, and service layer.

Zero live HTTP calls — yfinance, Finnhub, and DuckDuckGo are fully mocked.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "web"))

from adapters.market_data.yahoo_finance_screener_adapter import YahooFinanceScreenerAdapter
from adapters.market_data.yahoo_market_pulse_adapter import YahooMarketPulseAdapter
from core.analysis.market_pulse import ET, is_us_trading_day
from core.models.market import MarketOverview
from core.models.news import NewsArticle
from core.models.price import Candle
from repositories.stock_repository import StockRepository
from utils.cache import market_news_cache, market_pulse_cache


@pytest.fixture(autouse=True)
def _clear_market_caches():
    market_pulse_cache.clear()
    market_news_cache.clear()
    yield
    market_pulse_cache.clear()
    market_news_cache.clear()


def _make_candles(count: int = 25, close: float = 550.0, volume: float = 80_000_000.0) -> list[Candle]:
    days: list[date] = []
    cursor = date(2026, 7, 7)
    while len(days) < count:
        if is_us_trading_day(cursor):
            days.append(cursor)
        cursor -= timedelta(days=1)
    days.reverse()
    return [
        Candle(
            timestamp=datetime(d.year, d.month, d.day, 16, 0, tzinfo=ET),
            open=close - 1.0,
            high=close + 2.0,
            low=close - 2.0,
            close=close,
            volume=volume,
        )
        for d in days
    ]


def _make_stock_service(repo_mock):
    with (
        patch("services.stock_service.StockAnalysisUseCase") as mock_use_case,
        patch("services.stock_service.YahooFinanceAdapter"),
        patch("services.stock_service.FinnhubNewsAdapter"),
        patch("services.stock_service.FinbertSentimentAdapter"),
        patch("services.stock_service.YahooCompanyLookupAdapter"),
    ):
        mock_use_case.return_value = MagicMock()
        from services.stock_service import StockAnalysisService

        return StockAnalysisService(repository=repo_mock)


# ---------------------------------------------------------------------------
# 1. YahooFinanceScreenerAdapter: no 3M average volume substitution
# ---------------------------------------------------------------------------


class TestScreenerMissingVolumeIntegrity:
    def test_batch_snapshot_leaves_missing_volume_none_not_3m_avg(self, monkeypatch):
        adapter = YahooFinanceScreenerAdapter()
        fake_ticker = SimpleNamespace(
            fast_info={
                "last_price": 185.5,
                "previous_close": 182.0,
                "last_volume": None,
                "lastVolume": None,
                "volume": None,
                "three_month_average_volume": 65_000_000,
                "threeMonthAverageVolume": 65_000_000,
                "market_cap": 2_800_000_000_000,
            },
            info={"shortName": "Apple Inc."},
        )
        fake_batch = SimpleNamespace(tickers={"AAPL": fake_ticker})
        monkeypatch.setattr(
            "adapters.market_data.yahoo_finance_screener_adapter.yf.Tickers",
            lambda _s: fake_batch,
        )

        items = adapter._fetch_snapshots(["AAPL"])
        assert len(items) == 1
        assert items[0].symbol == "AAPL"
        assert items[0].price == pytest.approx(185.5)
        assert items[0].volume is None

    def test_per_symbol_fallback_leaves_missing_volume_none_not_3m_avg(self, monkeypatch):
        adapter = YahooFinanceScreenerAdapter()
        fake_ticker = SimpleNamespace(
            fast_info={
                "last_price": 125.0,
                "previous_close": 120.0,
                "three_month_average_volume": 90_000_000,
                "threeMonthAverageVolume": 90_000_000,
            },
            info={"shortName": "NVIDIA Corp."},
        )

        def _fail_batch(_s):
            raise RuntimeError("batch endpoint down")

        monkeypatch.setattr(
            "adapters.market_data.yahoo_finance_screener_adapter.yf.Tickers",
            _fail_batch,
        )
        monkeypatch.setattr(
            "adapters.market_data.yahoo_finance_screener_adapter.yf.Ticker",
            lambda _sym: fake_ticker,
        )

        items = adapter._fetch_snapshots(["NVDA"])
        assert len(items) == 1
        assert items[0].symbol == "NVDA"
        assert items[0].volume is None


# ---------------------------------------------------------------------------
# 2. StockAnalysisService.get_market_overview(): zero static 2024 quotes
# ---------------------------------------------------------------------------


def test_get_market_overview_returns_empty_lists_on_total_failure_no_static_quotes():
    repo = MagicMock()
    repo.market_data = MagicMock()
    repo.news_adapter = MagicMock()
    repo.company_lookup = MagicMock()
    repo.get_quote.return_value = {"status": "error", "data": {"price": None}, "error": "down"}

    svc = _make_stock_service(repo)
    svc.screener = MagicMock()
    svc.screener.get_market_overview.side_effect = RuntimeError("screener timeout")

    overview = svc.get_market_overview()
    assert isinstance(overview, MarketOverview)
    assert overview.indices == []
    assert overview.most_active == []
    assert overview.movers == []
    assert overview.gainers == []
    assert overview.losers == []
    # Double-check no static 2024 placeholder figures appear anywhere in repr
    serialized = repr(overview)
    assert "5473.23" not in serialized
    assert "39150.33" not in serialized
    assert "17689.36" not in serialized


# ---------------------------------------------------------------------------
# 3. YahooMarketPulseAdapter: no ^ volume reads & strict 0 < ^TNX < 20 check
# ---------------------------------------------------------------------------


class TestYahooMarketPulseAdapterIntegrity:
    @pytest.mark.parametrize("symbol", ["^GSPC", "^IXIC", "^DJI", "^RUT", "^VIX", "^TNX"])
    def test_extract_symbol_candles_never_reads_volume_for_caret_symbols(self, symbol: str):
        adapter = YahooMarketPulseAdapter()
        dates = pd.to_datetime(["2026-07-06", "2026-07-07"])
        close_val = 4.35 if symbol == "^TNX" else 5500.0
        df = pd.DataFrame(
            {
                "Open": [close_val - 0.1, close_val - 0.05],
                "High": [close_val + 0.1, close_val + 0.1],
                "Low": [close_val - 0.2, close_val - 0.1],
                "Close": [close_val, close_val + 0.05],
                "Volume": [3_500_000_000, 4_100_000_000],
            },
            index=dates,
        )

        candles = adapter._extract_symbol_candles(df, symbol)
        assert len(candles) == 2
        assert all(c.volume is None for c in candles)

    @pytest.mark.parametrize("symbol", ["^GSPC", "^IXIC", "^DJI", "^RUT", "^VIX", "^TNX"])
    def test_fast_info_never_reads_volume_for_caret_symbols(self, symbol: str, monkeypatch):
        adapter = YahooMarketPulseAdapter()
        price_val = 4.28 if symbol == "^TNX" else 5600.0
        prev_val = 4.22 if symbol == "^TNX" else 5550.0
        fake_ticker = SimpleNamespace(
            fast_info={
                "last_price": price_val,
                "previous_close": prev_val,
                "day_high": price_val + 0.05,
                "day_low": price_val - 0.05,
                "last_volume": 2_500_000_000,
                "volume": 2_500_000_000,
            }
        )
        monkeypatch.setattr(
            "adapters.market_data.yahoo_market_pulse_adapter.yf.Ticker",
            lambda _s: fake_ticker,
        )

        quote = adapter._fetch_fast_info_one(symbol)
        assert quote is not None
        assert quote["price"] == pytest.approx(price_val)
        assert quote["volume"] is None

    def test_tnx_validation_rejects_out_of_range_and_accepts_plausible_yield(self, monkeypatch):
        adapter = YahooMarketPulseAdapter()

        # 1. Candles: drop <= 0 and >= 20, keep plausible yield
        dates = pd.to_datetime(["2026-07-02", "2026-07-06", "2026-07-07", "2026-07-08"])
        df = pd.DataFrame(
            {
                "Open": [0.0, 4.30, 43.2, 20.0],
                "High": [0.0, 4.38, 43.5, 20.5],
                "Low": [0.0, 4.25, 42.8, 19.9],
                "Close": [0.0, 4.35, 43.2, 20.0],
                "Volume": [100, 100, 100, 100],
            },
            index=dates,
        )
        candles = adapter._extract_symbol_candles(df, "^TNX")
        assert len(candles) == 1
        assert candles[0].close == pytest.approx(4.35)
        assert candles[0].volume is None

        # 2. fast_info: reject 43.2 / -1.0 / 0.0 / 20.0
        bad_ticker = SimpleNamespace(
            fast_info={
                "last_price": 43.2,
                "previous_close": 20.0,
                "day_high": 44.0,
                "day_low": 0.0,
            }
        )
        monkeypatch.setattr(
            "adapters.market_data.yahoo_market_pulse_adapter.yf.Ticker",
            lambda _s: bad_ticker,
        )
        assert adapter._fetch_fast_info_one("^TNX") is None

        good_ticker = SimpleNamespace(
            fast_info={
                "last_price": 4.32,
                "previous_close": 4.25,
                "day_high": 4.35,
                "day_low": 4.26,
            }
        )
        monkeypatch.setattr(
            "adapters.market_data.yahoo_market_pulse_adapter.yf.Ticker",
            lambda _s: good_ticker,
        )
        good_quote = adapter._fetch_fast_info_one("^TNX")
        assert good_quote is not None
        assert good_quote["price"] == pytest.approx(4.32)
        assert good_quote["prev_close"] == pytest.approx(4.25)
        assert good_quote["volume"] is None


# ---------------------------------------------------------------------------
# 4. StockAnalysisService.get_market_pulse(): total failure, fail-open, caching
# ---------------------------------------------------------------------------


class TestStockServiceGetMarketPulse:
    def _build_repo(self):
        repo = MagicMock()
        repo.market_data = MagicMock()
        repo.news_adapter = MagicMock()
        repo.company_lookup = MagicMock()
        return repo

    def test_returns_unavailable_and_does_not_cache_when_all_feeds_fail(self):
        repo = self._build_repo()
        repo.get_market_news.return_value = []
        svc = _make_stock_service(repo)
        svc.market_pulse_adapter = MagicMock()
        svc.market_pulse_adapter.fetch_market_pulse_data.return_value = {
            "candles_by_symbol": {},
            "live_quotes": {},
            "errors": ["timeout"],
        }
        svc.screener = MagicMock()
        svc.screener.get_market_overview.side_effect = RuntimeError("screener down")

        report = svc.get_market_pulse()
        assert report.available is False
        assert report.unavailable_reason
        assert market_pulse_cache.get("market_pulse:us") is None

        # Subsequent call must retry live fetch instead of serving a cached failure
        svc.get_market_pulse()
        assert svc.market_pulse_adapter.fetch_market_pulse_data.call_count == 2

    def test_fails_open_when_tnx_movers_and_headlines_fail(self):
        repo = self._build_repo()
        repo.get_market_news.side_effect = RuntimeError("news unavailable")
        svc = _make_stock_service(repo)
        svc.market_pulse_adapter = MagicMock()
        svc.market_pulse_adapter.fetch_market_pulse_data.return_value = {
            "candles_by_symbol": {
                "SPY": _make_candles(25, close=560.0, volume=90_000_000.0),
                "^VIX": _make_candles(25, close=16.5, volume=0.0),
            },
            "live_quotes": {
                "^GSPC": {"price": 5600.0, "prev_close": 5560.0},
                "^IXIC": {"price": 18200.0, "prev_close": 18080.0},
                "^VIX": {"price": 16.5, "prev_close": 17.0},
                # ^TNX intentionally absent (e.g., bond holiday)
                "SPY": {"price": 560.0, "prev_close": 556.0, "volume": 45_000_000.0},
            },
            "errors": [],
        }
        svc.screener = MagicMock()
        svc.screener.get_market_overview.side_effect = RuntimeError("movers failed")

        report = svc.get_market_pulse()
        assert report.available is True
        assert len(report.indices) == 2
        assert report.volatility_rates is not None
        assert report.volatility_rates.vix_level == pytest.approx(16.5)
        assert report.volatility_rates.tnx_yield_pct is None
        assert "movers" in report.unavailable_sections
        assert "headlines" in report.unavailable_sections
        assert "sector_breadth" in report.unavailable_sections

    def test_warm_cache_hit_avoids_refetch_within_ttl(self):
        repo = self._build_repo()
        repo.get_market_news.return_value = [
            {"headline": "S&P 500 climbs", "url": "https://example.com/1", "source": "Reuters"}
        ]
        svc = _make_stock_service(repo)
        svc.market_pulse_adapter = MagicMock()
        svc.market_pulse_adapter.fetch_market_pulse_data.return_value = {
            "candles_by_symbol": {"SPY": _make_candles(25, close=560.0)},
            "live_quotes": {
                "^GSPC": {"price": 5600.0, "prev_close": 5560.0},
                "SPY": {"price": 560.0, "prev_close": 556.0, "volume": 50_000_000.0},
            },
            "errors": [],
        }
        svc.screener = MagicMock()
        svc.screener.get_market_overview.return_value = MarketOverview(
            movers=[], gainers=[], losers=[], most_active=[], indices=[]
        )

        first = svc.get_market_pulse()
        second = svc.get_market_pulse()
        assert first.available is True
        assert second is first
        assert svc.market_pulse_adapter.fetch_market_pulse_data.call_count == 1
        assert repo.get_market_news.call_count == 1

        # force_refresh bypasses the warm cache
        refreshed = svc.get_market_pulse(force_refresh=True)
        assert refreshed.available is True
        assert svc.market_pulse_adapter.fetch_market_pulse_data.call_count == 2


# ---------------------------------------------------------------------------
# 5. StockRepository.get_market_news(): Finnhub primary, DDG fallback, cache
# ---------------------------------------------------------------------------


class TestStockRepositoryMarketNews:
    def _make_bare_repo(self, api_key: str = "") -> StockRepository:
        repo = StockRepository.__new__(StockRepository)
        repo.news_adapter = MagicMock()
        repo.news_adapter._agent = SimpleNamespace(api_key=api_key)
        return repo

    def test_prefers_finnhub_when_api_key_set_and_caches(self, monkeypatch):
        monkeypatch.setenv("FINNHUB_API_KEY", "test-key-123")
        repo = self._make_bare_repo(api_key="test-key-123")
        repo.news_adapter.get_market_news.return_value = [
            NewsArticle(
                headline="S&P 500 rallies on soft inflation",
                summary="Stocks rose broadly.",
                url="https://example.com/finnhub-1",
                published_at=datetime(2026, 7, 8, 10, 0),
                source="Reuters",
            ),
            NewsArticle(
                headline="Treasury yields slip after auction",
                summary="Bond yields moved lower.",
                url="https://example.com/finnhub-2",
                published_at=datetime(2026, 7, 8, 9, 45),
                source="Bloomberg",
            ),
        ]

        with patch("src.tools.web_search.ddg_search") as mock_ddg:
            first = repo.get_market_news(limit=3)
            second = repo.get_market_news(limit=3)

        assert len(first) == 2
        assert first[0]["headline"] == "S&P 500 rallies on soft inflation"
        assert first[0]["source"] == "Reuters"
        assert second == first
        assert repo.news_adapter.get_market_news.call_count == 1
        mock_ddg.assert_not_called()
        assert market_news_cache.get("market_news:3") == first

    def test_falls_back_to_ddg_when_api_key_unset_and_caches(self, monkeypatch):
        monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
        repo = self._make_bare_repo(api_key="")

        ddg_rows = [
            {"title": "Wall Street opens higher", "url": "https://example.com/ddg-1", "snippet": "..."},
            {"title": "Tech leads market gains", "url": "https://example.com/ddg-2", "snippet": "..."},
        ]
        with patch("src.tools.web_search.ddg_search", return_value=ddg_rows) as mock_ddg:
            first = repo.get_market_news(limit=3)
            second = repo.get_market_news(limit=3)

        assert len(first) == 2
        assert first[0]["headline"] == "Wall Street opens higher"
        assert first[0]["source"] == "Web"
        assert second == first
        assert mock_ddg.call_count == 1
        repo.news_adapter.get_market_news.assert_not_called()
        assert market_news_cache.get("market_news:3") == first

    def test_falls_back_to_ddg_when_finnhub_raises(self, monkeypatch):
        monkeypatch.setenv("FINNHUB_API_KEY", "test-key-123")
        repo = self._make_bare_repo(api_key="test-key-123")
        repo.news_adapter.get_market_news.side_effect = RuntimeError("Finnhub 503")

        ddg_rows = [
            {"title": "Fallback market headline", "url": "https://example.com/ddg-fallback"},
        ]
        with patch("src.tools.web_search.ddg_search", return_value=ddg_rows) as mock_ddg:
            result = repo.get_market_news(limit=3)

        assert len(result) == 1
        assert result[0]["headline"] == "Fallback market headline"
        assert mock_ddg.call_count == 1
