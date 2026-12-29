from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from adapters.market_data.yahoo_finance_screener_adapter import YahooFinanceScreenerAdapter
from core.models.market import MarketListItem


def _quote(
    symbol: str,
    *,
    price: object = 100.0,
    change_percent: object = 1.0,
    change_absolute: object = 1.0,
    volume: object = 1_000_000,
    short_name: str | None = None,
    long_name: str | None = None,
    currency: str | None = "USD",
    market_cap: object = 50_000_000_000,
    week_52_high: object = 120.0,
    week_52_low: object = 80.0,
    prev_close: object | None = None,
) -> dict:
    payload: dict = {
        "symbol": symbol,
        "regularMarketPrice": price,
        "regularMarketChangePercent": change_percent,
        "regularMarketChange": change_absolute,
        "regularMarketVolume": volume,
        "marketCap": market_cap,
        "fiftyTwoWeekHigh": week_52_high,
        "fiftyTwoWeekLow": week_52_low,
    }
    if short_name is not None:
        payload["shortName"] = short_name
    if long_name is not None:
        payload["longName"] = long_name
    if currency is not None:
        payload["currency"] = currency
    if prev_close is not None:
        payload["regularMarketPreviousClose"] = prev_close
    return payload


def test_screener_happy_path_maps_fields_ranks_sections_and_deduplicates_movers(monkeypatch):
    adapter = YahooFinanceScreenerAdapter()
    screener_calls: list[tuple[str, int | None]] = []

    gainer_quotes = [
        _quote(
            "  g1 ",
            short_name="Gainer One",
            price={"raw": 150.0, "fmt": "150.00"},
            change_percent={"raw": 12.5},
            change_absolute={"raw": 16.67},
            volume={"raw": 8_000_000},
            market_cap={"raw": 90_000_000_000},
            week_52_high={"raw": 160.0},
            week_52_low={"raw": 95.0},
            currency="USD",
        ),
        {
            "symbol": "G2",
            "longName": "Gainer Two Corp",
            "regularMarketPrice": 110.0,
            "regularMarketPreviousClose": 100.0,
            "regularMarketVolume": 4_000_000,
            "currency": "CAD",
        },
        _quote("G3", short_name="Gainer Three", price=45.0, change_percent=7.2, change_absolute=3.02, volume=3_000_000),
        _quote("G4", short_name="Gainer Four", price=60.0, change_percent=5.1, change_absolute=2.91, volume=2_500_000),
        _quote("G5", short_name="Gainer Five", price=30.0, change_percent=4.0, change_absolute=1.15, volume=2_000_000),
        _quote("G6", short_name="Gainer Six", price=20.0, change_percent=2.0, change_absolute=0.39, volume=1_000_000),
    ]
    loser_quotes = [
        _quote("L1", price=85.0, change_percent=-15.0, change_absolute=-15.0, volume=9_500_000),
        _quote("L2", short_name="Loser Two", price=40.0, change_percent=-11.0, change_absolute=-4.94, volume=7_000_000),
        _quote("L3", short_name="Loser Three", price=50.0, change_percent=-8.5, change_absolute=-4.64, volume=5_000_000),
        _quote("L4", short_name="Loser Four", price=70.0, change_percent=-6.0, change_absolute=-4.47, volume=4_500_000),
        _quote("L5", short_name="Loser Five", price=25.0, change_percent=-3.5, change_absolute=-0.91, volume=2_000_000),
        _quote("L6", short_name="Loser Six", price=15.0, change_percent=-1.2, change_absolute=-0.18, volume=1_500_000),
    ]
    active_quotes = [
        # Shared symbols G1 and L1 appear here too; movers must deduplicate them.
        _quote("G1", short_name="Gainer One", price=150.0, change_percent=12.5, change_absolute=16.67, volume=80_000_000),
        _quote("L1", short_name="Loser One", price=85.0, change_percent=-15.0, change_absolute=-15.0, volume=70_000_000),
        _quote("A1", short_name="Active One", price=200.0, change_percent=1.5, change_absolute=2.96, volume=65_000_000),
        _quote("A2", short_name="Active Two", price=90.0, change_percent=-9.0, change_absolute=-8.9, volume=50_000_000),
        _quote("A3", short_name="Active Three", price=35.0, change_percent=0.8, change_absolute=0.28, volume=40_000_000),
        _quote("A4", short_name="Active Four", price=55.0, change_percent=0.4, change_absolute=0.22, volume=10_000_000),
    ]
    by_id = {
        "day_gainers": {"quotes": gainer_quotes},
        "day_losers": {"quotes": loser_quotes},
        "most_actives": {"quotes": active_quotes},
    }

    def fake_screen(screener_id: str, count: int | None = None):
        screener_calls.append((screener_id, count))
        return by_id[screener_id]

    fallback_mock = MagicMock(side_effect=AssertionError("Fallback should not be called"))
    stub_index = MarketListItem(
        symbol="^GSPC", name="S&P 500", price=5800.0, change_percent=0.5, change_absolute=29.0
    )
    monkeypatch.setattr("adapters.market_data.yahoo_finance_screener_adapter.yf.screen", fake_screen)
    monkeypatch.setattr(adapter, "_fetch_snapshots", fallback_mock)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [stub_index])

    overview = adapter.get_market_overview()

    fallback_mock.assert_not_called()
    assert set(screener_calls) == {
        ("day_gainers", adapter.SCREENER_COUNT),
        ("day_losers", adapter.SCREENER_COUNT),
        ("most_actives", adapter.SCREENER_COUNT),
    }
    assert adapter.SCREENER_COUNT == 15

    # Ranking checks
    assert [item.symbol for item in overview.gainers] == ["G1", "G2", "G3", "G4", "G5"]
    assert [item.symbol for item in overview.losers] == ["L1", "L2", "L3", "L4", "L5"]
    assert [item.symbol for item in overview.most_active] == ["G1", "L1", "A1", "A2", "A3"]
    # Deduplicated union across screeners sorted by abs(change_percent) descending:
    # |-15.0| (L1), |12.5| (G1), |-11.0| (L2), |10.0| (G2), |-9.0| (A2)
    assert [item.symbol for item in overview.movers] == ["L1", "G1", "L2", "G2", "A2"]
    assert len({item.symbol for item in overview.movers}) == len(overview.movers)
    assert overview.indices == [stub_index]

    # Field mapping checks (raw dict unwrapping, longName/symbol fallbacks, prev_close derivation)
    g1 = overview.gainers[0]
    assert g1.symbol == "G1"
    assert g1.name == "Gainer One"
    assert g1.price == pytest.approx(150.0)
    assert g1.currency == "USD"
    assert g1.change_percent == pytest.approx(12.5)
    assert g1.change_absolute == pytest.approx(16.67)
    assert g1.volume == pytest.approx(8_000_000.0)
    assert g1.market_cap == pytest.approx(90_000_000_000.0)
    assert g1.week_52_high == pytest.approx(160.0)
    assert g1.week_52_low == pytest.approx(95.0)

    g2 = overview.gainers[1]
    assert g2.name == "Gainer Two Corp"
    assert g2.currency == "CAD"
    assert g2.change_percent == pytest.approx(10.0)
    assert g2.change_absolute == pytest.approx(10.0)

    l1 = overview.losers[0]
    assert l1.name == "L1"  # falls back to symbol when no name keys provided


def test_screener_mode_enforces_strict_sign_filtering(monkeypatch):
    adapter = YahooFinanceScreenerAdapter()
    by_id = {
        "day_gainers": {
            "quotes": [
                _quote("POS1", change_percent=4.5, change_absolute=4.5),
                _quote("FLAT", change_percent=0.0, change_absolute=0.0),
                _quote("NEG_IN_GAINERS", change_percent=-2.1, change_absolute=-2.1),
                _quote("POS2", change_percent=1.2, change_absolute=1.2),
            ]
        },
        "day_losers": {
            "quotes": [
                _quote("NEG1", change_percent=-5.0, change_absolute=-5.0),
                _quote("ZERO", change_percent=0.0, change_absolute=0.0),
                _quote("POS_IN_LOSERS", change_percent=3.2, change_absolute=3.2),
                _quote("NEG2", change_percent=-0.4, change_absolute=-0.4),
            ]
        },
        "most_actives": {
            "quotes": [
                _quote("ACT1", change_percent=0.0, change_absolute=0.0, volume=50_000_000),
            ]
        },
    }
    fallback_mock = MagicMock(side_effect=AssertionError("Fallback should not be called"))
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        lambda screener_id, count=None: by_id[screener_id],
    )
    monkeypatch.setattr(adapter, "_fetch_snapshots", fallback_mock)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [])

    overview = adapter.get_market_overview()

    fallback_mock.assert_not_called()
    assert [item.symbol for item in overview.gainers] == ["POS1", "POS2"]
    assert all(item.change_percent > 0 for item in overview.gainers)
    assert [item.symbol for item in overview.losers] == ["NEG1", "NEG2"]
    assert all(item.change_percent < 0 for item in overview.losers)


@pytest.mark.parametrize(
    "changes, expected",
    [
        ([-0.16, 0.10, 0.18, 0.23, 0.34], ["AAPL"]),
        ([0.0, 0.10, 0.18], []),
        ([-1, -3, -2, -6, -4, -5, 1], ["AMZN", "META", "GOOGL", "MSFT", "NVDA"]),
    ],
)
def test_top_losers_only_contains_negative_changes(monkeypatch, changes, expected):
    adapter = YahooFinanceScreenerAdapter()
    items = [
        MarketListItem(symbol=symbol, name=symbol, price=100, change_percent=change)
        for symbol, change in zip(adapter.UNIVERSE_SYMBOLS, changes)
    ]
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        lambda screener_id, count=None: {},
    )
    monkeypatch.setattr(adapter, "_fetch_snapshots", lambda symbols: items)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [])

    overview = adapter.get_market_overview()

    assert [item.symbol for item in overview.losers] == expected


@pytest.mark.parametrize(
    "changes, expected",
    [
        ([0.16, -0.10, -0.18, -0.23, -0.34], ["AAPL"]),
        ([0.0, -0.10, -0.18], []),
        ([1, 3, 2, 6, 4, 5, -1], ["AMZN", "META", "GOOGL", "MSFT", "NVDA"]),
    ],
)
def test_fallback_top_gainers_only_contains_positive_changes(monkeypatch, changes, expected):
    adapter = YahooFinanceScreenerAdapter()
    items = [
        MarketListItem(symbol=symbol, name=symbol, price=100, change_percent=change)
        for symbol, change in zip(adapter.UNIVERSE_SYMBOLS, changes)
    ]
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        lambda screener_id, count=None: {},
    )
    monkeypatch.setattr(adapter, "_fetch_snapshots", lambda symbols: items)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [])

    overview = adapter.get_market_overview()

    assert [item.symbol for item in overview.gainers] == expected


def test_malformed_screener_quotes_are_safely_skipped(monkeypatch):
    adapter = YahooFinanceScreenerAdapter()
    malformed_quotes = [
        None,
        "not-a-dict",
        123,
        ["AAPL"],
        {"regularMarketPrice": 100.0},  # missing symbol
        {"symbol": "   ", "regularMarketPrice": 100.0},  # blank symbol
        {"symbol": "NOPRICE"},  # missing price
        {"symbol": "ZERO", "regularMarketPrice": 0},  # price <= 0
        {"symbol": "NEG", "regularMarketPrice": -12.5},  # price <= 0
        {"symbol": "NAN1", "regularMarketPrice": float("nan")},
        {"symbol": "NAN2", "regularMarketPrice": {"raw": float("nan")}},
        {"symbol": "INF1", "regularMarketPrice": float("inf")},
        {"symbol": "INF2", "regularMarketPrice": "-inf"},
        {"symbol": "BOOL1", "regularMarketPrice": True},
        {"symbol": "BOOL2", "regularMarketPrice": False},
        {"symbol": "STRBAD", "regularMarketPrice": "not-a-number"},
        {
            "symbol": "VALID",
            "displayName": "Valid Stock",
            "price": "42.5",
            "regularMarketChangePercent": "2.5",
            "volume": "150000",
        },
    ]
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        lambda screener_id, count=None: {"quotes": malformed_quotes},
    )

    items = adapter._fetch_screener("day_gainers")

    assert len(items) == 1
    assert items[0].symbol == "VALID"
    assert items[0].name == "Valid Stock"
    assert items[0].price == pytest.approx(42.5)
    assert items[0].change_percent == pytest.approx(2.5)
    assert items[0].volume == pytest.approx(150_000.0)


@pytest.mark.parametrize(
    "bad_response",
    [None, [], "bad", 42, {"quotes": None}, {"quotes": "not-a-list"}, {"quotes": 99}],
)
def test_non_dict_or_non_list_screener_responses_return_empty(monkeypatch, bad_response):
    adapter = YahooFinanceScreenerAdapter()
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        lambda screener_id, count=None: bad_response,
    )

    assert adapter._fetch_screener("day_gainers") == []


@pytest.mark.parametrize("failure_mode", ["raises", "empty_dict", "empty_quotes"])
def test_full_fallback_when_screener_fails_or_returns_empty(monkeypatch, failure_mode):
    adapter = YahooFinanceScreenerAdapter()

    def failing_screen(screener_id: str, count=None):
        if failure_mode == "raises":
            raise RuntimeError(f"Yahoo screener {screener_id} unavailable")
        if failure_mode == "empty_dict":
            return {}
        return {"quotes": []}

    universe_items = [
        MarketListItem(symbol="AAPL", name="Apple", price=200.0, change_percent=4.0, volume=40_000_000),
        MarketListItem(symbol="MSFT", name="Microsoft", price=420.0, change_percent=2.0, volume=30_000_000),
        MarketListItem(symbol="NVDA", name="NVIDIA", price=130.0, change_percent=0.0, volume=90_000_000),
        MarketListItem(symbol="TSLA", name="Tesla", price=250.0, change_percent=-6.5, volume=75_000_000),
        MarketListItem(symbol="AMD", name="AMD", price=160.0, change_percent=-2.5, volume=50_000_000),
    ]
    fetch_mock = MagicMock(return_value=universe_items)
    monkeypatch.setattr("adapters.market_data.yahoo_finance_screener_adapter.yf.screen", failing_screen)
    monkeypatch.setattr(adapter, "_fetch_snapshots", fetch_mock)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [])

    overview = adapter.get_market_overview()

    fetch_mock.assert_called_once_with(adapter.UNIVERSE_SYMBOLS)
    assert [item.symbol for item in overview.gainers] == ["AAPL", "MSFT"]
    assert [item.symbol for item in overview.losers] == ["TSLA", "AMD"]
    assert [item.symbol for item in overview.most_active] == ["NVDA", "TSLA", "AMD", "AAPL", "MSFT"]
    assert [item.symbol for item in overview.movers] == ["TSLA", "AAPL", "AMD", "MSFT", "NVDA"]


@pytest.mark.parametrize("losers_mode", ["raises", "empty"])
def test_partial_fallback_backfills_only_empty_section(monkeypatch, losers_mode):
    adapter = YahooFinanceScreenerAdapter()

    def partial_screen(screener_id: str, count=None):
        if screener_id == "day_gainers":
            return {
                "quotes": [
                    _quote("SCRG1", short_name="Screener Gainer 1", change_percent=9.0, volume=5_000_000),
                    _quote("SCRG2", short_name="Screener Gainer 2", change_percent=6.0, volume=4_000_000),
                ]
            }
        if screener_id == "most_actives":
            return {
                "quotes": [
                    _quote("SCRA1", short_name="Screener Active 1", change_percent=1.0, volume=20_000_000),
                    _quote("SCRA2", short_name="Screener Active 2", change_percent=-1.0, volume=15_000_000),
                ]
            }
        if losers_mode == "raises":
            raise RuntimeError("day_losers failed")
        return {"quotes": []}

    fallback_items = [
        MarketListItem(symbol="FBG", name="Fallback Gainer", price=100.0, change_percent=20.0, volume=99_000_000),
        MarketListItem(symbol="FBL1", name="Fallback Loser 1", price=100.0, change_percent=-8.0, volume=80_000_000),
        MarketListItem(symbol="FBL2", name="Fallback Loser 2", price=100.0, change_percent=-3.0, volume=60_000_000),
    ]
    fetch_mock = MagicMock(return_value=fallback_items)
    monkeypatch.setattr("adapters.market_data.yahoo_finance_screener_adapter.yf.screen", partial_screen)
    monkeypatch.setattr(adapter, "_fetch_snapshots", fetch_mock)
    monkeypatch.setattr(adapter, "_get_indices", lambda: [])

    overview = adapter.get_market_overview()

    fetch_mock.assert_called_once_with(adapter.UNIVERSE_SYMBOLS)
    # Screener-sourced gainers and most_active remain intact (not replaced by fallback).
    assert [item.symbol for item in overview.gainers] == ["SCRG1", "SCRG2"]
    assert [item.symbol for item in overview.most_active] == ["SCRA1", "SCRA2"]
    # Losers is backfilled from fallback universe with strict negative filtering.
    assert [item.symbol for item in overview.losers] == ["FBL1", "FBL2"]
    # Movers came from screener sections (already non-empty) and stays screener-sourced.
    assert [item.symbol for item in overview.movers] == ["SCRG1", "SCRG2", "SCRA1", "SCRA2"]


def test_catastrophic_fail_open_when_screener_and_fallback_both_raise(monkeypatch):
    adapter = YahooFinanceScreenerAdapter()
    monkeypatch.setattr(
        "adapters.market_data.yahoo_finance_screener_adapter.yf.screen",
        MagicMock(side_effect=RuntimeError("screener down")),
    )
    monkeypatch.setattr(
        adapter,
        "_fetch_snapshots",
        MagicMock(side_effect=RuntimeError("fallback down")),
    )
    monkeypatch.setattr(
        adapter,
        "_get_indices",
        MagicMock(side_effect=RuntimeError("indices down")),
    )

    overview = adapter.get_market_overview()

    assert overview.gainers == []
    assert overview.losers == []
    assert overview.most_active == []
    assert overview.movers == []
    assert overview.indices == []


def test_fetch_screener_retries_once_on_transient_tls_error(monkeypatch):
    adapter = YahooFinanceScreenerAdapter()
    attempts = {"day_gainers": 0}

    def flaky_screen(screener_id: str, count: int | None = None):
        attempts[screener_id] = attempts.get(screener_id, 0) + 1
        if screener_id == "day_gainers" and attempts[screener_id] == 1:
            raise RuntimeError(
                "Failed to perform, curl: (35) TLS connect error: OPENSSL_internal:invalid library"
            )
        return {
            "quotes": [
                _quote("G1", change_percent=6.0, change_absolute=6.0),
                _quote("G2", change_percent=5.0, change_absolute=5.0),
            ]
        }

    monkeypatch.setattr("adapters.market_data.yahoo_finance_screener_adapter.yf.screen", flaky_screen)
    monkeypatch.setattr("adapters.market_data.yahoo_finance_screener_adapter.time.sleep", lambda _: None)

    items = adapter._fetch_screener("day_gainers")

    assert attempts["day_gainers"] == 2
    assert [item.symbol for item in items] == ["G1", "G2"]
