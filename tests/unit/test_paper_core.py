"""Tests for the pure ranking and risk core. No I/O; all times are injected."""

from __future__ import annotations

import json
import math
import random
from datetime import date, datetime, timedelta

import pytest

from core.paper_trading import constants as c
from core.paper_trading import flags
from core.paper_trading.calendar import (
    EARLY_CLOSES,
    HOLIDAYS,
    MARKET_TZ,
    is_entry_check_minute,
    is_regular_session_bar,
    session_for,
)
from core.paper_trading.features import compute_features
from core.paper_trading.strategy import (
    EntryOrder,
    PortfolioState,
    Position,
    evaluate_entries,
    evaluate_exit,
    evaluate_exits,
    loss_limit_reached,
    size_at_fill,
    size_position,
    stop_fraction,
)

DAY = date(2026, 12, 21)  # an ordinary Monday
EARLY = date(2026, 12, 24)


def at(hour: int, minute: int, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=MARKET_TZ)


def bar(label: datetime, close: float, volume: float = 1000.0, low: float | None = None) -> dict:
    return {
        "timestamp": label.isoformat(),
        "close": close,
        "low": close if low is None else low,
        "volume": volume,
        "trade_value": close * volume,
    }


def series(last: datetime, rise: float = 0.012, first: datetime | None = None) -> list[dict]:
    """Flat at 100, then a linear rise of ``rise`` over the 30 minutes ending at ``last``."""
    start = first or at(9, 30, last.date())
    rows = []
    label = start
    while label <= last:
        progress = max(0.0, 30 - (last - label).total_seconds() / 60) / 30
        rows.append(bar(label, 100.0 * (1 + rise * progress)))
        label += timedelta(minutes=1)
    return rows


def without(rows: list[dict], *labels: datetime) -> list[dict]:
    dropped = {label.isoformat() for label in labels}
    return [row for row in rows if row["timestamp"] not in dropped]


def after(label: datetime) -> datetime:
    return label + timedelta(minutes=1)


def portfolio(**overrides) -> PortfolioState:
    values = {"equity": 1000.0, "cash": 1000.0}
    values.update(overrides)
    return PortfolioState(**values)


def decide(rises: dict[str, float], last: datetime | None = None, sectors=None, **state):
    last = last or at(11, 0)
    sectors = sectors or {symbol: f"Sector {symbol}" for symbol in rises}
    bars = {symbol: series(last, rise) for symbol, rise in rises.items()}
    return evaluate_entries(
        as_of=after(last), watchlist=sectors, bars_by_symbol=bars, portfolio=portfolio(**state)
    )


def signal(decision, symbol):
    return next(item for item in decision.signals if item.symbol == symbol)


def codes(decision, symbol):
    return {item.code for item in signal(decision, symbol).flags}


def symbols(decision):
    return [order.symbol for order in decision.orders]


# Calendar


def test_holidays_weekends_and_uncovered_years_have_no_session():
    assert session_for(date(2026, 12, 25)) is None
    assert session_for(date(2027, 12, 24)) is None
    assert session_for(date(2026, 7, 3)) is None
    assert session_for(date(2026, 12, 26)) is None
    assert session_for(date(2025, 12, 22)) is None
    assert session_for(date(2028, 3, 1)) is None
    assert all(day.weekday() < 5 for day in HOLIDAYS | EARLY_CLOSES)
    assert not HOLIDAYS & EARLY_CLOSES
    assert len([day for day in HOLIDAYS if day.year == 2026]) == 10
    assert len([day for day in HOLIDAYS if day.year == 2027]) == 10


def test_normal_and_early_close_session_times():
    normal = session_for(DAY)
    assert (normal.last_entry_minute, normal.flatten_at) == (at(14, 45), at(15, 45))
    early = session_for(EARLY)
    assert early.early_close
    assert early.close_at == at(13, 0, EARLY)
    assert early.last_entry_minute == at(11, 45, EARLY)
    assert early.flatten_at == at(12, 45, EARLY)
    assert is_entry_check_minute(at(11, 45, EARLY))
    assert not is_entry_check_minute(at(12, 0, EARLY))
    assert not is_regular_session_bar(at(13, 0, EARLY))
    assert session_for(EARLY).flatten_at == at(12, 45, EARLY)
    assert at(12, 44, EARLY) < session_for(EARLY).flatten_at


def test_naive_timestamps_are_rejected_and_utc_strings_accepted():
    with pytest.raises(ValueError):
        is_regular_session_bar("2026-12-21T10:00:00")
    assert is_regular_session_bar("2026-12-21T14:30:00Z")
    assert not is_regular_session_bar("2026-12-21T14:29:00Z")


# Features


def test_premarket_prior_day_after_hours_and_future_bars_are_excluded():
    last = at(11, 0)
    clean = series(last)
    noise = [
        bar(at(9, 29), 500.0, 1e9),
        bar(at(8, 0), 1.0, 1e9),
        bar(at(15, 59, date(2026, 12, 18)), 1.0, 1e9),
        bar(at(16, 5, date(2026, 12, 18)), 1.0, 1e9),
        bar(at(11, 1), 500.0, 1e9),
    ]
    expected = compute_features("A", clean, after(last)).features
    assert compute_features("A", clean + noise, after(last)).features == expected
    assert expected.return_30m == pytest.approx(0.012)
    assert expected.vwap_coverage == 1.0
    json.dumps(expected.to_dict())


def test_features_do_not_depend_on_arrival_order():
    last = at(11, 0)
    rows = series(last) + [bar(at(10, 45), 100.6), bar(at(10, 45), 100.7)]
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    assert compute_features("A", rows, after(last)) == compute_features("A", shuffled, after(last))


def test_first_window_uses_bars_0930_to_1000_and_never_premarket():
    premarket = [bar(at(9, minute), 90.0) for minute in range(0, 30)]
    result = compute_features("A", premarket + series(at(10, 0)), at(10, 1))
    assert result.features.minutes_since_open == 30
    assert result.features.return_30m == pytest.approx(0.012)
    early = compute_features("A", premarket + series(at(9, 59)), at(10, 0))
    assert early.problem == "insufficient_data"


@pytest.mark.parametrize(
    "missing,usable",
    [
        ([(10, 35), (10, 45), (10, 55)], True),
        ([(10, 40), (10, 41)], True),
        ([(10, 30)], True),
        ([(10, 35), (10, 40), (10, 45), (10, 55)], False),
        ([(10, 40), (10, 41), (10, 42)], False),
    ],
)
def test_gap_tolerance(missing, usable):
    last = at(11, 0)
    rows = without(series(last), *(at(*item) for item in missing))
    result = compute_features("A", rows, after(last))
    assert (result.features is not None) is usable
    assert result.has_gaps
    if usable:
        assert result.features.window_missing_minutes == len(missing)


def test_missing_latest_minute_is_stale_and_not_filled():
    last = at(11, 0)
    result = compute_features("A", without(series(last), last), after(last))
    assert (result.features, result.problem) == (None, "stale_data")


def test_late_start_is_reported_and_flagged():
    last = at(11, 0)
    rows = series(last, first=at(10, 30))
    features = compute_features("A", rows, after(last)).features
    assert features.vwap_coverage == pytest.approx(31 / 91)
    decision = evaluate_entries(
        as_of=after(last), watchlist={"A": "Tech"}, bars_by_symbol={"A": rows},
        portfolio=portfolio(),
    )
    assert "partial_day_average" in codes(decision, "A")


def test_vwap_override_uses_recent_data_without_vwap_and_keeps_gap_checks():
    last = at(11, 0)
    rows = series(last, first=at(10, 30))
    for row in rows:
        row["volume"] = 0.0
        row["trade_value"] = 0.0
    kwargs = {
        "as_of": after(last), "watchlist": {"A": "Tech"},
        "bars_by_symbol": {"A": rows}, "portfolio": portfolio(),
    }
    assert not evaluate_entries(**kwargs).orders
    decision = evaluate_entries(**kwargs, use_vwap=False)
    assert symbols(decision) == ["A"]
    assert signal(decision, "A").features.vwap is None
    assert "vwap_disabled" in codes(decision, "A")
    assert "partial_day_average" not in codes(decision, "A")
    kwargs["bars_by_symbol"] = {"A": without(rows, at(10, 40), at(10, 41), at(10, 42))}
    assert not evaluate_entries(**kwargs, use_vwap=False).orders


def test_vwap_override_does_not_require_vwap_breadth():
    last = at(11, 0)
    watchlist = {symbol: f"Sector {symbol}" for symbol in "ABC"}
    bars = {"A": series(last, .012), "B": series(last, -.01), "C": series(last, -.01)}
    kwargs = {"as_of": after(last), "watchlist": watchlist, "bars_by_symbol": bars, "portfolio": portfolio()}
    assert evaluate_entries(**kwargs).status == "weak_breadth"
    assert symbols(evaluate_entries(**kwargs, use_vwap=False)) == ["A"]


# Entries and ranking


def test_coverage_threshold_is_80_percent_of_the_watchlist():
    last = at(11, 0)
    watchlist = {symbol: symbol for symbol in "ABCDE"}
    bars = {symbol: series(last) for symbol in "ABCD"}
    ok = evaluate_entries(
        as_of=after(last), watchlist=watchlist, bars_by_symbol=bars, portfolio=portfolio()
    )
    assert ok.coverage == pytest.approx(0.8)
    assert ok.status == "entries_selected"
    assert signal(ok, "E").rank is None
    assert "stale_data" in codes(ok, "E")
    del bars["D"]
    low = evaluate_entries(
        as_of=after(last), watchlist=watchlist, bars_by_symbol=bars, portfolio=portfolio()
    )
    assert (low.status, low.orders) == ("low_coverage", ())
    assert "low_coverage" in codes(low, "A")


def test_weak_breadth_blocks_entries():
    decision = decide({"A": 0.012, "B": -0.01, "C": -0.01})
    assert decision.status == "weak_breadth"
    assert signal(decision, "A").qualifies
    assert "weak_breadth" in codes(decision, "A")


def test_entry_filter_thresholds_and_plain_language():
    decision = decide({"A": 0.012, "B": 0.0074})
    assert symbols(decision) == ["A"]
    assert signal(decision, "A").label == "Qualifies"
    assert signal(decision, "A").why.startswith(
        "30-minute change: +1.20% · Price above today's volume-weighted average ($"
    )
    assert signal(decision, "B").label == "Does not qualify"
    assert "needs +0.75%" in signal(decision, "B").why
    assert decide({"A": 0.0075}).orders  # threshold is inclusive


def test_close_must_be_clear_of_vwap():
    last = at(11, 0)
    rows = [bar(row, 100.0) for row in (at(9, 30) + timedelta(minutes=i) for i in range(91))]
    rows[-31] = bar(at(10, 30), 99.0, volume=0.0)  # anchor gives a return; VWAP stays 100
    rows[-1] = bar(last, 100.05, volume=0.0)
    decision = evaluate_entries(
        as_of=after(last), watchlist={"A": "Tech"}, bars_by_symbol={"A": rows},
        portfolio=portfolio(),
    )
    assert not signal(decision, "A").qualifies
    assert "barely above" in signal(decision, "A").why


@pytest.mark.parametrize(
    "label,status",
    [
        (at(9, 59), "too_early"),
        (at(10, 7), "waiting_for_check"),
        (at(14, 45), "entries_selected"),
        (at(14, 46), "too_close_to_close"),
        (at(10, 0), "entries_selected"),
    ],
)
def test_entry_times(label, status):
    assert decide({"A": 0.012}, last=label).status == status


def test_near_close_flag_and_holiday():
    late = decide({"A": 0.012}, last=at(12, 0, EARLY))
    assert "Blocked: too close to market close" in [f.message for f in signal(late, "A").flags]
    holiday = evaluate_entries(
        as_of=at(11, 1, date(2026, 12, 25)), watchlist={"A": "Tech"}, bars_by_symbol={},
        portfolio=portfolio(),
    )
    assert holiday.status == "market_closed"
    uncovered = evaluate_entries(
        as_of=at(11, 1, date(2028, 3, 1)),
        watchlist={"A": "Tech"},
        bars_by_symbol={"A": series(at(11, 0, date(2028, 3, 1)))},
        portfolio=portfolio(),
    )
    assert (uncovered.status, uncovered.orders) == ("calendar_unavailable", ())


def test_all_covered_symbols_are_ranked_together_with_ticker_ties():
    decision = decide({"D": -0.001, "C": 0.012, "B": 0.012, "A": 0.002})
    assert [item.symbol for item in decision.signals] == ["B", "C", "A", "D"]
    assert [item.rank for item in decision.signals] == [1, 2, 3, 4]


def test_decision_is_invariant_to_bar_and_watchlist_order():
    last = at(11, 0)
    rises = {"A": 0.012, "B": 0.015, "C": 0.009, "D": 0.001}
    bars = {symbol: series(last, rise) for symbol, rise in rises.items()}
    watchlist = {symbol: "Tech" for symbol in rises}
    baseline = evaluate_entries(
        as_of=after(last), watchlist=watchlist, bars_by_symbol=bars, portfolio=portfolio()
    )
    rng = random.Random(3)
    for _ in range(5):
        names = list(rises)
        rng.shuffle(names)
        mixed = {name: rng.sample(bars[name], len(bars[name])) for name in names}
        assert baseline == evaluate_entries(
            as_of=after(last),
            watchlist={name: "Tech" for name in names},
            bars_by_symbol=mixed,
            portfolio=portfolio(),
        )


def test_shadow_ranker_is_recorded_but_changes_nothing():
    class Reverse:
        ranker_id = "shadow"
        feature_schema_version = "intraday-30m-vwap-v1"

        def score(self, rows):
            return {row.symbol: -row.return_30m for row in rows}

    class Broken(Reverse):
        ranker_id = "broken"

        def score(self, rows):
            raise RuntimeError("boom")

    last = at(11, 0)
    rises = {"A": 0.012, "B": 0.02, "C": 0.009}
    kwargs = dict(
        as_of=after(last),
        watchlist={symbol: symbol for symbol in rises},
        bars_by_symbol={symbol: series(last, rise) for symbol, rise in rises.items()},
        portfolio=portfolio(),
    )
    plain = evaluate_entries(**kwargs)
    shadowed = evaluate_entries(**kwargs, shadow_rankers=(Reverse(), Broken()))
    assert shadowed.orders == plain.orders
    assert shadowed.signals == plain.signals
    assert set(shadowed.shadow_scores["shadow"]) == set(rises)
    assert shadowed.shadow_scores["broken"] == {}


def test_daily_entry_limit_and_one_entry_per_symbol():
    rises = {"A": 0.020, "B": 0.018, "C": 0.016, "D": 0.014, "E": 0.012, "F": 0.010}
    five = decide(rises)
    assert symbols(five) == ["A", "B", "C", "D", "E"]
    assert "daily_entry_limit" in codes(five, "F")
    one = decide(rises, entries_today=4, symbols_entered_today=frozenset({"A"}))
    assert symbols(one) == ["B"]
    assert "already_traded_today" in codes(one, "A")
    none = decide(rises, entries_today=5)
    assert (none.status, none.orders) == ("no_entries", ())


def test_pending_orders_reserve_slots_and_repeat_calls_do_not_duplicate():
    rises = {"A": 0.020, "B": 0.018, "C": 0.016, "D": 0.014, "E": 0.012, "F": 0.010}
    first = decide(rises)
    again = decide(rises, pending_entries=first.orders)
    assert again.orders == ()


def test_position_limit_loss_halts_and_automation():
    held = tuple(
        Position(name, 0.5, 100.0, at(10, 0), sector=name) for name in ("V", "W", "X", "Y", "Z")
    )
    full = decide({"A": 0.012}, positions=held)
    assert full.orders == ()
    assert "Blocked: position limit reached (5)" in [f.message for f in signal(full, "A").flags]
    for field, message in (
        ("daily_loss_halted", "Blocked: daily loss limit reached"),
        ("weekly_loss_halted", "Blocked: weekly loss limit reached"),
    ):
        halted = decide({"A": 0.012}, **{field: True})
        assert (halted.status, halted.orders) == ("loss_limit", ())
        assert message in [f.message for f in signal(halted, "A").flags]
    assert decide({"A": 0.012}, automation_enabled=False).status == "automation_off"


def test_sector_capped_name_does_not_take_a_slot():
    held = (Position("HELD", 4.0, 100.0, at(10, 0), sector="Tech"),)
    decision = decide(
        {"A": 0.02, "B": 0.014, "C": 0.012},
        sectors={"A": "Tech", "B": "Health", "C": "Energy"},
        positions=held,
        cash=600.0,
    )
    assert symbols(decision) == ["B", "C"]
    assert "Blocked: sector limit reached (40%)" in [
        item.message for item in signal(decision, "A").flags
    ]


def test_names_without_cash_do_not_take_slots():
    decision = decide({"A": 0.016, "B": 0.014}, cash=165.0, equity=1000.0)
    assert symbols(decision) == ["A"]
    assert "below_minimum_order" in codes(decision, "B")


def test_sector_cap_counts_pending_selections_and_unknown_sector_is_cautioned():
    same = {name: "Tech" for name in "AB"}
    held = (Position("HELD", 2.8, 100.0, at(10, 0), sector="Tech"),)
    decision = decide({"A": 0.016, "B": 0.014}, sectors=same, positions=held, cash=700.0)
    assert symbols(decision) == ["A"]
    assert "sector_limit" in codes(decision, "B")
    unknown = decide({"A": 0.012}, sectors={"A": None})
    assert unknown.orders
    assert "Caution: sector unknown, sector limit not applied" in [
        item.message for item in signal(unknown, "A").flags
    ]


def test_open_risk_limit():
    held = (Position("HELD", 3.6, 100.0, at(10, 0), stop_fraction=0.025, sector="X"),)
    decision = decide({"A": 0.012}, positions=held)
    assert decision.orders == ()
    assert "Blocked: open risk limit reached" in [f.message for f in signal(decision, "A").flags]


def test_extended_and_choppy_cautions():
    last = at(11, 0)
    bars = {name: series(last, 0.009) for name in "ABCD"}
    wild = series(last, 0.04)
    for index in range(len(wild) - 30, len(wild) - 1, 2):
        wild[index] = bar(at(9, 30) + timedelta(minutes=index), 99.0)
    bars["E"] = wild
    decision = evaluate_entries(
        as_of=after(last), watchlist={name: name for name in bars}, bars_by_symbol=bars,
        portfolio=portfolio(),
    )
    assert {"choppy", "far_above_average"} <= codes(decision, "E")


def test_flag_messages_are_plain_english():
    for code, (severity, message) in flags._FLAGS.items():
        assert severity in {"blocking", "caution"}
        assert "_" not in message, code
        assert message.startswith("Blocked: " if severity == "blocking" else "Caution: ")


# Stops and sizing


def test_stop_fraction_scales_and_clamps():
    assert stop_fraction(0.0) == 0.01
    assert stop_fraction(0.0009) == pytest.approx(2 * 0.0009 * math.sqrt(60))
    assert stop_fraction(0.01) == 0.025
    assert stop_fraction(float("nan")) == 0.025


@pytest.mark.parametrize("stop", [0.01, 0.017, 0.025])
def test_sizing_risk_includes_exit_cost_and_rounds_down(stop):
    result = size_position(price=231.2, equity=1000, cash=1000, stop_fraction=stop)
    target = 1000 * 0.002 / (stop + 0.0025)
    assert result.fill_price == pytest.approx(231.2 * 1.0025)
    assert target - result.fill_price * 0.0001 < result.notional <= target
    assert result.quantity == round(result.quantity, 4)
    assert result.risk_amount <= 2.0
    stop_price = result.fill_price * (1 - stop)
    loss = result.quantity * (result.fill_price - stop_price * (1 - 0.0025))
    assert loss <= 2.0


def test_sizing_caps_and_minimum_order():
    cash = size_position(price=100, equity=1000, cash=50, stop_fraction=0.01)
    assert cash.notional <= 50
    assert cash.quantity == 0.4987
    for kwargs, code in (
        ({"cash": 9.99}, "below_minimum_order"),
        ({"current_open_risk": 10.0}, "open_risk_limit"),
        ({"current_sector_exposure": 395.0}, "sector_limit"),
    ):
        values = {"price": 100, "equity": 1000, "cash": 1000, "stop_fraction": 0.01}
        values.update(kwargs)
        result = size_position(**values)
        assert (result.quantity, result.block_code) == (0.0, code)
    with pytest.raises(ValueError):
        size_position(price=100, equity=1000, cash=1000, stop_fraction=0.05)


def test_loss_limit_boundary():
    assert loss_limit_reached(1000, 990, c.DAILY_EQUITY_LOSS_LIMIT)
    assert not loss_limit_reached(1000, 990.01, c.DAILY_EQUITY_LOSS_LIMIT)
    assert loss_limit_reached(1000, float("nan"), c.WEEKLY_EQUITY_LOSS_LIMIT)


def test_size_at_fill_rechecks_guardrails_and_resizes():
    order = decide({"A": 0.012}).orders[0]
    state = portfolio(pending_entries=(order,))
    filled = size_at_fill(order, price=order.reference_price * 2, as_of=at(11, 1), portfolio=state)
    assert filled.block_code is None
    assert filled.quantity == pytest.approx(order.quantity / 2, abs=0.0002)

    def blocked(as_of=at(11, 1), **overrides):
        current = portfolio(pending_entries=(order,), **overrides)
        return size_at_fill(order, price=100, as_of=as_of, portfolio=current).block_code

    assert blocked(daily_loss_halted=True) == "daily_loss_limit"
    assert blocked(automation_enabled=False) == "automation_off"
    assert blocked(entries_today=5) == "daily_entry_limit"
    assert blocked(symbols_entered_today=frozenset({"A"})) == "already_traded_today"
    assert blocked(as_of=at(11, 5)) == "stale_data"
    assert isinstance(order, EntryOrder)


# Exits


def held(opened=None, **overrides) -> Position:
    values = {"stop_fraction": 0.02, "sector": "Tech"}
    values.update(overrides)
    return Position("A", 1.0, 100.0, opened or at(10, 1), **values)


def fading(last: datetime, weak_minutes: int) -> list[dict]:
    rows = series(last, rise=0.0)
    for offset in range(weak_minutes):
        rows[-1 - offset] = bar(last - timedelta(minutes=offset), 99.0)
    return rows


def code_of(position, rows, now, **kwargs):
    result = evaluate_exit(position, rows, as_of=now, **kwargs)
    return result.code if result else None


def test_stop_is_immediate_and_outranks_other_reasons():
    rows = series(at(10, 2), rise=0.0)
    rows[-1] = bar(at(10, 2), 99.0, low=97.9)
    assert code_of(held(), rows, at(10, 3), removal_requested=True) == "stop"
    rows[-1] = bar(at(10, 2), 99.0, low=98.1)
    assert code_of(held(), rows, at(10, 3)) is None


def test_stop_touch_is_latched_across_missed_checks():
    rows = series(at(10, 8), rise=0.0)
    rows[-4] = bar(at(10, 5), 99.0, low=97.0)
    assert code_of(held(), rows, at(10, 9)) == "stop"


def test_stop_ignores_prices_from_before_entry():
    rows = series(at(10, 5), rise=0.0)
    rows[5] = bar(at(9, 35), 90.0)
    rows.pop()
    assert code_of(held(opened=at(10, 5)), rows, at(10, 6)) is None


def test_flatten_on_normal_early_close_and_overnight():
    assert code_of(held(), [], at(15, 44)) is None
    assert code_of(held(), [], at(15, 45)) == "flatten"
    early = held(opened=at(10, 1, EARLY))
    assert code_of(early, [], at(12, 44, EARLY)) is None
    assert code_of(early, [], at(12, 45, EARLY)) == "flatten"
    assert code_of(held(), [], at(9, 31, date(2026, 12, 22))) == "flatten"


def test_guardrail_and_removal_exits_ignore_minimum_hold():
    assert code_of(held(), [], at(10, 2), daily_loss_halted=True) == "loss_guardrail"
    assert code_of(held(), [], at(10, 2), weekly_loss_halted=True) == "loss_guardrail"
    assert code_of(held(), [], at(10, 2), removal_requested=True) == "user_removal"


def test_ordinary_exit_needs_minimum_hold_and_three_consecutive_minutes():
    position = held(opened=at(10, 1))
    assert code_of(position, fading(at(10, 59), 3), at(11, 0)) is None
    assert code_of(position, fading(at(11, 0), 3), at(11, 1)) == "below_average"
    assert code_of(position, fading(at(11, 30), 2), at(11, 31)) is None
    assert code_of(position, fading(at(11, 30), 1), at(11, 31)) is None
    gap = without(fading(at(11, 30), 4), at(11, 29))
    assert code_of(position, gap, at(11, 31)) is None
    stale = fading(at(11, 29), 3)
    assert code_of(position, stale, at(11, 31)) is None


def test_vwap_override_disables_ordinary_exit_but_preserves_stop_and_flatten():
    position = held()
    rows = fading(at(11, 0), 3)
    assert code_of(position, rows, at(11, 1)) == "below_average"
    assert code_of(position, rows, at(11, 1), use_vwap=False) is None
    rows[-1] = bar(at(11, 0), 97.0)
    assert code_of(position, rows, at(11, 1), use_vwap=False) == "stop"
    assert code_of(position, [], at(15, 45), use_vwap=False) == "flatten"


def test_small_dip_below_average_does_not_exit():
    rows = series(at(11, 30), rise=0.0)
    for offset in range(3):
        rows[-1 - offset] = bar(at(11, 30) - timedelta(minutes=offset), 99.85)
    assert code_of(held(), rows, at(11, 31)) is None


def test_evaluate_exits_is_sorted_and_applies_removals():
    positions = (held(), Position("B", 1.0, 100.0, at(10, 1)))
    decisions = evaluate_exits(positions[::-1], {}, as_of=at(10, 5), removal_requested={"B"})
    assert [(item.symbol, item.code) for item in decisions] == [("B", "user_removal")]
