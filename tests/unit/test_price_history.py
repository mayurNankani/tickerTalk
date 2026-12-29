from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

from web.repositories import stock_repository
from web.services.formatting_service import FormattingService


def test_repository_omits_non_finite_closes(monkeypatch):
    candles = [
        SimpleNamespace(timestamp=datetime(2026, 1, day), close=close)
        for day, close in enumerate((100.0, float("nan"), float("inf"), None, 110.0), start=1)
    ]
    repository = stock_repository.StockRepository.__new__(stock_repository.StockRepository)
    repository.market_data = MagicMock()
    repository.market_data.get_price_history.return_value = SimpleNamespace(candles=candles)
    monkeypatch.setattr(stock_repository, "history_cache", MagicMock(get=MagicMock(return_value=None)))

    result = repository.get_price_history("TEST_NAN_FILTER", "1mo")

    assert result == {
        "dates": ["2026-01-01", "2026-01-05"],
        "prices": [100.0, 110.0],
        "volumes": [None, None],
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
