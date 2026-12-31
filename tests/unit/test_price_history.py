from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from flask import Flask

from core.models.price import Candle, PriceHistory
from web.repositories import stock_repository
from web.routes.stock_routes import init_stock_routes
from web.services.formatting_service import FormattingService


def _make_daily_candles(count: int, start_date: datetime = datetime(2024, 1, 1)):
    """Build `count` daily candles with deterministic close = 100.0 + index * 0.5."""
    return [
        Candle(
            timestamp=start_date + timedelta(days=i),
            open=100.0 + i * 0.5,
            high=101.0 + i * 0.5,
            low=99.0 + i * 0.5,
            close=100.0 + i * 0.5,
            volume=1_000_000 + i * 1000,
        )
        for i in range(count)
    ]


def test_repository_omits_non_finite_closes(monkeypatch):
    candles = [
        SimpleNamespace(timestamp=datetime(2026, 1, day), close=close)
        for day, close in enumerate((100.0, float("nan"), float("inf"), None, 110.0), start=1)
    ]
    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = SimpleNamespace(candles=candles)
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))
    monkeypatch.setattr(stock_repository, "ohlcv_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("TEST_NAN_FILTER", "1mo")

    assert result == {
        "dates": ["2026-01-01", "2026-01-05"],
        "prices": [100.0, 110.0],
        "volumes": [None, None],
        "sma5": [None, None],
        "sma14": [None, None],
        "sma20": [None, None],
        "sma50": [None, None],
        "sma200": [None, None],
    }


def test_repository_includes_sanitized_volumes_for_1d_and_1mo(monkeypatch):
    candles = [
        SimpleNamespace(timestamp=datetime(2026, 1, 2, 9, 30), close=150.25, volume=1_250_000.4),
        SimpleNamespace(timestamp=datetime(2026, 1, 2, 9, 35), close=float("nan"), volume=999_999),
        SimpleNamespace(timestamp=datetime(2026, 1, 2, 9, 40), close=151.10, volume=float("nan")),
        SimpleNamespace(timestamp=datetime(2026, 1, 2, 9, 45), close=151.50, volume=-50),
        SimpleNamespace(timestamp=datetime(2026, 1, 2, 9, 50), close=152.00, volume=840_500),
    ]
    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = SimpleNamespace(candles=candles)
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("AAPL", "1d")

    assert result == {
        "dates": [
            "2026-01-02 09:30",
            "2026-01-02 09:40",
            "2026-01-02 09:45",
            "2026-01-02 09:50",
        ],
        "prices": [150.25, 151.1, 151.5, 152.0],
        "volumes": [1_250_000, None, None, 840_500],
    }


def test_price_chart_ignores_non_finite_prices():
    html = FormattingService()._format_price_chart(
        "NVDA",
        {
            "dates": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "prices": [100.0, float("nan"), 110.0],
            "volumes": [500_000, 999_999, 750_000],
        },
    )

    assert "10.00% (+$10.00)" in html
    assert "nan" not in html.lower()
    assert 'data-default-period="1d"' in html
    assert '<b class="chart-delta-period">1D:</b>' in html
    assert "500000" in html and "750000" in html
    assert "999999" not in html
    for p in ('data-period="5m"', 'data-period="15m"', 'data-period="1h"', 'data-period="1d"'):
        assert p in html


def test_price_chart_respects_explicit_fallback_period():
    html = FormattingService()._format_price_chart(
        "NVDA",
        {
            "period": "1mo",
            "dates": ["2026-01-01", "2026-01-02"],
            "prices": [100.0, 105.0],
            "volumes": [1_000_000, 1_200_000],
        },
    )

    assert 'data-default-period="1mo"' in html
    assert '<b class="chart-delta-period">1M:</b>' in html
    assert 'class="period-btn active" data-period="1mo"' in html


def test_repository_formats_intraday_timestamps_for_short_windows(monkeypatch):
    candles = [
        SimpleNamespace(timestamp=datetime(2026, 12, 28, 11, 20), close=100.0),
        SimpleNamespace(timestamp=datetime(2026, 12, 28, 11, 21), close=101.5),
    ]
    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = SimpleNamespace(candles=candles)
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))

    for period in ("5m", "15m", "1h", "1d"):
        result = repository.get_price_history("NVDA", period)
        assert result["dates"] == ["2026-12-28 11:20", "2026-12-28 11:21"]
        assert result["prices"] == [100.0, 101.5]


def test_daily_1mo_computes_aligned_sma50_and_sma200_from_2y_warmup(monkeypatch):
    all_candles = _make_daily_candles(260)
    month_candles = all_candles[-22:]

    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()

    def _fake_history(ticker, period="1d"):
        if period == "1mo":
            return PriceHistory(symbol=ticker, candles=month_candles)
        if period == "2y":
            return PriceHistory(symbol=ticker, candles=all_candles)
        raise AssertionError(f"Unexpected period: {period}")

    repository.market_data.get_price_history.side_effect = _fake_history
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))
    monkeypatch.setattr(stock_repository, "ohlcv_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("AAPL", "1mo")

    assert len(result["dates"]) == 22
    assert len(result["sma50"]) == 22
    assert len(result["sma200"]) == 22

    all_closes = [c.close for c in all_candles]
    start_idx = len(all_candles) - 22
    expected_sma50 = [
        round(sum(all_closes[idx - 49 : idx + 1]) / 50.0, 2)
        for idx in range(start_idx, len(all_candles))
    ]
    expected_sma200 = [
        round(sum(all_closes[idx - 199 : idx + 1]) / 200.0, 2)
        for idx in range(start_idx, len(all_candles))
    ]

    assert result["sma50"] == expected_sma50
    assert result["sma200"] == expected_sma200
    assert all(v is not None for v in result["sma50"])
    assert all(v is not None for v in result["sma200"])


def test_daily_1y_computes_aligned_sma50_and_sma200_from_2y_warmup(monkeypatch):
    all_candles = _make_daily_candles(460)
    year_candles = all_candles[-252:]

    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()

    def _fake_history(ticker, period="1d"):
        if period == "1y":
            return PriceHistory(symbol=ticker, candles=year_candles)
        if period == "2y":
            return PriceHistory(symbol=ticker, candles=all_candles)
        raise AssertionError(f"Unexpected period: {period}")

    repository.market_data.get_price_history.side_effect = _fake_history
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))
    monkeypatch.setattr(stock_repository, "ohlcv_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("MSFT", "1y")

    assert len(result["dates"]) == 252
    assert len(result["sma50"]) == 252
    assert len(result["sma200"]) == 252

    all_closes = [c.close for c in all_candles]
    start_idx = len(all_candles) - 252
    assert result["sma50"][0] == round(sum(all_closes[start_idx - 49 : start_idx + 1]) / 50.0, 2)
    assert result["sma200"][0] == round(sum(all_closes[start_idx - 199 : start_idx + 1]) / 200.0, 2)
    assert result["sma50"][-1] == round(sum(all_closes[-50:]) / 50.0, 2)
    assert result["sma200"][-1] == round(sum(all_closes[-200:]) / 200.0, 2)


def test_daily_period_returns_none_where_insufficient_prior_bars(monkeypatch):
    short_candles = _make_daily_candles(60)

    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = PriceHistory(
        symbol="NEWIPO", candles=short_candles
    )
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))
    monkeypatch.setattr(stock_repository, "ohlcv_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("NEWIPO", "3mo")

    assert len(result["sma50"]) == 60
    assert len(result["sma200"]) == 60
    assert all(v is None for v in result["sma50"][:49])
    assert all(v is not None for v in result["sma50"][49:])
    assert all(v is None for v in result["sma200"])


def test_daily_period_fails_open_when_warmup_fetch_raises(monkeypatch):
    year_candles = _make_daily_candles(210)

    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = PriceHistory(
        symbol="FAILOPEN", candles=year_candles
    )
    repository.get_daily_candles = MagicMock(side_effect=RuntimeError("warmup unavailable"))
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("FAILOPEN", "1y")

    assert len(result["dates"]) == 210
    assert len(result["prices"]) == 210
    assert len(result["volumes"]) == 210
    assert len(result["sma50"]) == 210
    assert len(result["sma200"]) == 210
    assert result["sma50"][48] is None
    assert result["sma50"][49] == round(sum(c.close for c in year_candles[:50]) / 50.0, 2)
    assert result["sma200"][198] is None
    assert result["sma200"][199] == round(sum(c.close for c in year_candles[:200]) / 200.0, 2)


def test_intraday_periods_do_not_trigger_daily_warmup_or_add_sma(monkeypatch):
    candles = [
        SimpleNamespace(timestamp=datetime(2026, 12, 28, 10, i), close=200.0 + i, volume=50_000)
        for i in range(5)
    ]
    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = SimpleNamespace(candles=candles)
    repository.get_daily_candles = MagicMock(side_effect=AssertionError("Should not fetch daily warmup"))
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))

    for period in ("5m", "15m", "1h", "1d", "5d"):
        result = repository.get_price_history("NVDA", period)
        assert set(result.keys()) == {"dates", "prices", "volumes"}
        assert len(result["dates"]) == 5

    repository.get_daily_candles.assert_not_called()


def test_html_pages_set_no_cache_headers():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(init_stock_routes(MagicMock()))
    client = app.test_client()

    for path in ("/", "/paper-trading"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("Cache-Control") == "no-cache, no-store, must-revalidate"
        assert resp.headers.get("Pragma") == "no-cache"


def test_hourly_1mo_formats_timestamps_and_aligns_daily_smas(monkeypatch):
    all_daily = _make_daily_candles(220)
    last_day = all_daily[-1].timestamp.replace(hour=9, minute=30)
    hourly_candles = [
        Candle(
            timestamp=last_day + timedelta(hours=h),
            open=200.0 + h,
            high=201.0 + h,
            low=199.0 + h,
            close=200.0 + h,
            volume=500_000 + h * 10_000,
        )
        for h in range(7)
    ]

    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()

    def _fake_history(ticker, period="1d"):
        if period == "1mo":
            return PriceHistory(symbol=ticker, candles=hourly_candles)
        if period == "2y":
            return PriceHistory(symbol=ticker, candles=all_daily)
        raise AssertionError(f"Unexpected period: {period}")

    repository.market_data.get_price_history.side_effect = _fake_history
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))
    monkeypatch.setattr(stock_repository, "ohlcv_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("META", "1mo")

    assert len(result["dates"]) == 7
    assert all(" " in d for d in result["dates"])  # YYYY-MM-DD HH:MM
    assert len(result["sma20"]) == 7
    assert len(result["sma50"]) == 7
    assert all(v is not None for v in result["sma20"])
    assert all(v is not None for v in result["sma50"])
