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
    }


def test_price_chart_ignores_non_finite_prices():
    html = FormattingService()._format_price_chart(
        "NVDA",
        {
            "dates": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "prices": [100.0, float("nan"), 110.0],
        },
    )

    assert "10.00% (+$10.00)" in html
    assert "nan" not in html.lower()
