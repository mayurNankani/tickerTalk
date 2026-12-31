"""Unit tests for the 4 complementary intraday paper-trading strategies."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from adapters.paper_trading.sqlite_repository import PaperTradingRepository
from application.paper_trading.engine import PaperTradingEngine
from core.paper_trading.alt_strategies import evaluate_profile_entries
from core.paper_trading.calendar import session_for
from core.paper_trading.exits import evaluate_exit
from core.paper_trading.features import MinuteBar, session_bars
from core.paper_trading.models import PortfolioState, Position
from core.paper_trading.profiles import get_profile

NY = ZoneInfo("America/New_York")
DAY = datetime(2026, 12, 28, 9, 30, tzinfo=NY)


def _bar(
    minute: datetime,
    close: float,
    *,
    low: float | None = None,
    high: float | None = None,
    open_price: float | None = None,
    volume: float = 100.0,
) -> dict:
    lo = close if low is None else low
    hi = close if high is None else high
    op = close if open_price is None else open_price
    return {
        "timestamp": minute.isoformat(),
        "open": op,
        "high": hi,
        "low": lo,
        "close": close,
        "volume": volume,
        "trade_value": close * volume,
    }


def _series(
    prices: list[float],
    *,
    start: datetime = DAY,
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> list[dict]:
    rows = []
    for idx, price in enumerate(prices):
        vol = volumes[idx] if volumes is not None else 100.0
        hi = highs[idx] if highs is not None else price
        lo = lows[idx] if lows is not None else price
        rows.append(_bar(start + timedelta(minutes=idx), price, high=hi, low=lo, volume=vol))
    return rows


def _portfolio(**overrides) -> PortfolioState:
    defaults = dict(
        equity=10_000.0,
        cash=10_000.0,
        positions=(),
        pending_entries=(),
        entries_today=0,
        symbols_entered_today=frozenset(),
        daily_loss_halted=False,
        weekly_loss_halted=False,
        automation_enabled=True,
    )
    defaults.update(overrides)
    return PortfolioState(**defaults)


# ---------------------------------------------------------------------------
# MinuteBar backward compatibility
# ---------------------------------------------------------------------------


def test_minute_bar_backward_compatible_defaults():
    bar = MinuteBar(DAY, 100.0, 99.5, 500.0, 50_000.0)
    assert bar.open == 100.0
    assert bar.high == 100.0

    session = session_for(DAY.date())
    assert session is not None
    parsed = session_bars(
        [_bar(DAY, 101.0, open_price=100.2, high=102.5, low=99.8, volume=200.0)],
        session,
        DAY,
    )
    assert parsed[DAY].open == 100.2
    assert parsed[DAY].high == 102.5


# ---------------------------------------------------------------------------
# 1. VWAP Pullback-in-Trend
# ---------------------------------------------------------------------------


def _build_pullback_bars(minutes: int = 61) -> list[dict]:
    """Trend up well above VWAP, pull back to +0.25% above VWAP, then tick up in last 5m."""
    prices: list[float] = []
    highs: list[float] = []
    for i in range(minutes):
        if i < 45:
            p = 100.0 + 1.5 * (i / 44.0)  # 100.0 -> 101.5
            h = p + (0.6 if i == 40 else 0.05)  # intraday high >= 102.1
        elif i < minutes - 5:
            # Pull back toward ~100.90
            frac = (i - 45) / max(1, (minutes - 5 - 45))
            p = 101.5 - 0.65 * frac
            h = p + 0.05
        else:
            # Stabilize upward over last 5 minutes: 100.85 -> 101.05
            step = i - (minutes - 5)
            p = 100.85 + 0.05 * step
            h = p + 0.02
        prices.append(p)
        highs.append(h)
    return _series(prices, highs=highs)


def test_vwap_pullback_entry_window_breadth_and_selection():
    profile = get_profile("vwap_pullback")
    watchlist = {"AAPL": "Tech", "MSFT": "Tech", "JPM": "Finance", "XOM": "Energy", "WMT": "Staples"}

    # Before 10:15 (check at 10:00 -> as_of 10:01) is too_early.
    bars_31 = {sym: _series([100.0 + 0.02 * i for i in range(31)]) for sym in watchlist}
    early = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 1, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars_31,
        portfolio=_portfolio(),
    )
    assert early.status == "too_early"

    # At 10:30 (as_of 10:31, 61 bars): AAPL has clean pullback-in-trend; others mildly above VWAP.
    bars_61 = {
        "AAPL": _build_pullback_bars(61),
        "MSFT": _series([100.0 + 0.01 * i for i in range(61)]),
        "JPM": _series([100.0 + 0.01 * i for i in range(61)]),
        "XOM": _series([100.0 - 0.01 * i for i in range(61)]),
        "WMT": _series([100.0 - 0.01 * i for i in range(61)]),
    }
    decision = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 31, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars_61,
        portfolio=_portfolio(),
    )
    assert decision.status == "entries_selected"
    assert decision.ranker_id == "shadow-vwap-pullback-contrast-v1"
    assert [o.symbol for o in decision.orders] == ["AAPL"]
    assert 0.0075 <= decision.orders[0].stop_fraction <= 0.0175

    # Breadth < 45% (only 2 of 5 above VWAP = 40%) -> weak_breadth.
    bars_weak = dict(bars_61)
    bars_weak["JPM"] = _series([100.0 - 0.01 * i for i in range(61)])
    weak = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 31, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars_weak,
        portfolio=_portfolio(),
    )
    assert weak.status == "weak_breadth"
    assert weak.orders == ()


def test_vwap_pullback_exit_after_30m_hold():
    profile = get_profile("vwap_pullback")
    opened = datetime(2026, 12, 28, 10, 16, tzinfo=NY)
    pos = Position("AAPL", 10.0, 101.0, opened, stop_fraction=0.012)
    # Build bars up to 10:47: VWAP ~100.5, last 3 bars below 100.5 * 0.9975 = 100.248
    prices = [101.0] * 74 + [100.1, 100.0, 100.0]  # 09:30..10:46 (77 bars)
    bars = _series(prices)
    # At 10:45 (29m hold) -> no exit yet
    assert (
        evaluate_exit(
            pos,
            bars,
            as_of=datetime(2026, 12, 28, 10, 45, tzinfo=NY),
            min_hold_minutes=profile.min_hold_minutes,
            exit_vwap_discount=profile.exit_vwap_discount,
            exit_confirmation_minutes=profile.exit_confirmation_minutes,
        )
        is None
    )
    # At 10:47 (31m hold) -> below_average
    exit_dec = evaluate_exit(
        pos,
        bars,
        as_of=datetime(2026, 12, 28, 10, 47, tzinfo=NY),
        min_hold_minutes=profile.min_hold_minutes,
        exit_vwap_discount=profile.exit_vwap_discount,
        exit_confirmation_minutes=profile.exit_confirmation_minutes,
    )
    assert exit_dec is not None
    assert exit_dec.code == "below_average"


# ---------------------------------------------------------------------------
# 2. Opening Range Breakout + RVOL
# ---------------------------------------------------------------------------


def _build_orb_bars(
    *,
    or_low: float = 100.0,
    or_high: float = 101.0,
    breakout_close: float = 101.5,
    rvol_high_vol: float = 300.0,
    minutes: int = 31,
) -> list[dict]:
    """30m opening range [or_low, or_high], then breakout with elevated trailing 15m volume."""
    prices, highs, lows, vols = [], [], [], []
    for i in range(minutes):
        if i < 30:
            p = or_low + (or_high - or_low) * (i / 29.0)
            hi = or_high if i == 29 else min(or_high, p + 0.05)
            lo = or_low if i == 0 else max(or_low, p - 0.05)
            v = 100.0 if i < minutes - 15 else rvol_high_vol
        else:
            p = breakout_close
            hi = breakout_close + 0.05
            lo = breakout_close - 0.05
            v = rvol_high_vol
        prices.append(p)
        highs.append(hi)
        lows.append(lo)
        vols.append(v)
    return _series(prices, highs=highs, lows=lows, volumes=vols)


def test_orb_rvol_breakout_ranking_structural_stop_and_window():
    profile = get_profile("orb_rvol")
    watchlist = {"AAPL": "Tech", "MSFT": "Tech", "JPM": "Finance", "XOM": "Energy", "WMT": "Staples"}
    bars = {
        # Stronger breakout + higher RVOL
        "AAPL": _build_orb_bars(or_low=100.0, or_high=101.0, breakout_close=101.8, rvol_high_vol=400.0),
        # Smaller breakout + moderate RVOL
        "MSFT": _build_orb_bars(or_low=100.0, or_high=101.0, breakout_close=101.2, rvol_high_vol=250.0),
        # No breakout (below ORH)
        "JPM": _series([100.0 + 0.01 * i for i in range(31)]),
        "XOM": _series([100.0 - 0.01 * i for i in range(31)]),
        "WMT": _series([100.0 - 0.01 * i for i in range(31)]),
    }
    decision = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 1, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars,
        portfolio=_portfolio(),
    )
    assert decision.status == "entries_selected"
    assert decision.ranker_id == "rule-orb-rvol-v1"
    assert [o.symbol for o in decision.orders] == ["AAPL", "MSFT"]

    # Structural stop for AAPL: OR_midpoint = 100.5, close = 101.8 -> (101.8 - 100.5) / 101.8 ~= 0.01277
    expected_stop = 1.0 - 100.5 / 101.8
    assert decision.orders[0].stop_fraction == pytest.approx(expected_stop, rel=1e-4)

    # After 12:00 (12:15 check -> as_of 12:16) is too_close_to_close
    late_bars = {sym: _series([100.0 + 0.01 * i for i in range(166)]) for sym in watchlist}
    late = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 12, 16, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=late_bars,
        portfolio=_portfolio(),
    )
    assert late.status == "too_close_to_close"

    # Max 3 positions cap blocks new entries when 3 are already held.
    three_held = tuple(
        Position(sym, 1.0, 100.0, DAY, stop_fraction=0.01) for sym in ("JPM", "XOM", "WMT")
    )
    capped = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 1, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars,
        portfolio=_portfolio(positions=three_held),
    )
    assert capped.status == "no_entries"
    assert capped.orders == ()


# ---------------------------------------------------------------------------
# 3. Intraday VWAP Mean Reversion
# ---------------------------------------------------------------------------


def _build_reversion_bars(drop_pct: float = 0.02, minutes: int = 61) -> list[dict]:
    """Sell off smoothly below VWAP, then tick up slightly over the last 5m."""
    prices: list[float] = []
    for i in range(minutes):
        if i < minutes - 5:
            frac = i / max(1, minutes - 6)
            p = 100.0 * (1.0 - drop_pct * frac)
        else:
            step = i - (minutes - 5) + 1
            p = 100.0 * (1.0 - drop_pct) + 0.05 * step
        prices.append(p)
    return _series(prices)


def test_vwap_reversion_entry_crash_filter_and_exits():
    profile = get_profile("vwap_reversion")
    watchlist = {"AAPL": "Tech", "MSFT": "Tech", "JPM": "Finance", "XOM": "Energy", "WMT": "Staples"}

    # Normal weak day: 1/5 above VWAP (20% >= 10%), median 30m return > -1.5%
    # AAPL stretched below VWAP and turning up in last 5m; others slightly choppy so vol check passes.
    mild_osc = [100.0 + (-0.15 if i % 2 == 0 else 0.15) - 0.003 * i for i in range(61)]
    above_osc = [100.0 + (0.15 if i % 2 == 0 else -0.15) + 0.01 * i for i in range(61)]
    bars = {
        "AAPL": _build_reversion_bars(drop_pct=0.03, minutes=61),
        "MSFT": _series(mild_osc),
        "JPM": _series(mild_osc),
        "XOM": _series(mild_osc),
        "WMT": _series(above_osc),
    }
    decision = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 31, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars,
        portfolio=_portfolio(),
    )
    assert decision.status == "entries_selected"
    assert decision.ranker_id == "rule-vwap-reversion-v1"
    assert [o.symbol for o in decision.orders] == ["AAPL"]
    # Risk per trade capped at 0.15% of equity ($15 on $10,000)
    assert decision.orders[0].risk_amount <= 10_000.0 * 0.0015 + 1e-6

    # Crash day: 0/5 above VWAP (< 10%) -> weak_breadth blocks entries
    crash_bars = dict(bars)
    crash_bars["WMT"] = _series(mild_osc)
    crash = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 31, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=crash_bars,
        portfolio=_portfolio(),
    )
    assert crash.status == "weak_breadth"
    assert crash.orders == ()

    # Profit target exit at VWAP (no min hold)
    opened = datetime(2026, 12, 28, 10, 31, tzinfo=NY)
    pos = Position("AAPL", 10.0, 98.0, opened, stop_fraction=0.015)
    # Bars recover to VWAP (~99.5) by 10:35 (only 4m after open)
    recover_prices = [100.0] * 60 + [98.0, 98.5, 99.0, 99.4, 99.9, 100.1]
    pt_exit = evaluate_exit(
        pos,
        _series(recover_prices),
        as_of=datetime(2026, 12, 28, 10, 36, tzinfo=NY),
        enable_vwap_breakdown=profile.enable_vwap_breakdown,
        profit_target_vwap_ratio=profile.profit_target_vwap_ratio,
        max_hold_minutes=profile.max_hold_minutes,
    )
    assert pt_exit is not None
    assert pt_exit.code == "profit_target"

    # Time stop at 120 minutes when still below VWAP
    flat_below = [100.0] * 60 + [98.0] * 125
    ts_exit = evaluate_exit(
        pos,
        _series(flat_below),
        as_of=opened + timedelta(minutes=120),
        enable_vwap_breakdown=profile.enable_vwap_breakdown,
        profit_target_vwap_ratio=profile.profit_target_vwap_ratio,
        max_hold_minutes=profile.max_hold_minutes,
    )
    assert ts_exit is not None
    assert ts_exit.code == "time_stop"


# ---------------------------------------------------------------------------
# 4. Defensive Low-Vol & Relative-Strength
# ---------------------------------------------------------------------------


def test_defensive_rs_entry_ranking_and_5m_exit():
    profile = get_profile("defensive_rs")
    watchlist = {"AAPL": "Tech", "MSFT": "Tech", "JPM": "Finance", "XOM": "Energy", "WMT": "Staples"}

    # Smooth steady leader (+1.0% over 60m, very low vol) vs flat/choppy peers
    smooth_leader = [100.0 + 1.0 * (i / 60.0) for i in range(61)]
    choppy_flat = [100.0 + (0.20 if i % 2 == 0 else -0.20) for i in range(61)]
    choppy_down = [100.0 + (0.20 if i % 2 == 0 else -0.20) - 0.005 * i for i in range(61)]
    bars = {
        "WMT": _series(smooth_leader),
        "AAPL": _series(choppy_flat),
        "MSFT": _series(choppy_down),
        "JPM": _series(choppy_down),
        "XOM": _series(choppy_down),
    }
    decision = evaluate_profile_entries(
        profile=profile,
        as_of=datetime(2026, 12, 28, 10, 31, tzinfo=NY),
        watchlist=watchlist,
        bars_by_symbol=bars,
        portfolio=_portfolio(),
    )
    # Breadth: WMT & AAPL above VWAP -> 2/5 = 40% >= 25%
    assert decision.status == "entries_selected"
    assert decision.ranker_id == "rule-defensive-rs-v1"
    assert [o.symbol for o in decision.orders] == ["WMT"]

    # Exit requires 90m hold AND 5 consecutive minutes below vwap * 0.998
    opened = datetime(2026, 12, 28, 10, 31, tzinfo=NY)
    pos = Position("WMT", 10.0, 101.0, opened, stop_fraction=0.015)
    # 4 minutes below VWAP at 12:02 (91m hold) -> NOT enough
    prices_4 = [101.0] * 148 + [100.0] * 4  # 09:30..12:01 (152 bars)
    assert (
        evaluate_exit(
            pos,
            _series(prices_4),
            as_of=datetime(2026, 12, 28, 12, 2, tzinfo=NY),
            min_hold_minutes=profile.min_hold_minutes,
            exit_vwap_discount=profile.exit_vwap_discount,
            exit_confirmation_minutes=profile.exit_confirmation_minutes,
        )
        is None
    )
    # 5 consecutive minutes below VWAP -> exits with below_average
    prices_5 = [101.0] * 147 + [100.0] * 5
    exit_dec = evaluate_exit(
        pos,
        _series(prices_5),
        as_of=datetime(2026, 12, 28, 12, 2, tzinfo=NY),
        min_hold_minutes=profile.min_hold_minutes,
        exit_vwap_discount=profile.exit_vwap_discount,
        exit_confirmation_minutes=profile.exit_confirmation_minutes,
    )
    assert exit_dec is not None
    assert exit_dec.code == "below_average"


# ---------------------------------------------------------------------------
# Engine integration test (non-momentum profile end-to-end)
# ---------------------------------------------------------------------------


def test_engine_runs_alt_profile_end_to_end(tmp_path):
    profile = get_profile("orb_rvol")
    clock = [datetime(2026, 12, 28, 9, 30, tzinfo=NY).astimezone(timezone.utc)]

    def now():
        return clock[0]

    repo = PaperTradingRepository(str(tmp_path / "orb.sqlite3"), clock=now)
    engine = PaperTradingEngine(repo, shadow_rankers=(), profile=profile)
    engine.start()

    symbols = sorted(repo.list_active_symbols())
    # Feed 31 bars: AAPL breaks out of OR with high RVOL, others drift slightly up for breadth.
    aapl_bars = _build_orb_bars(or_low=100.0, or_high=101.0, breakout_close=101.5, rvol_high_vol=400.0)
    for offset in range(31):
        minute_dt = datetime(2026, 12, 28, 9, 30, 10, tzinfo=NY) + timedelta(minutes=offset)
        clock[0] = minute_dt.astimezone(timezone.utc)
        for sym in symbols:
            if sym == "AAPL":
                row = aapl_bars[offset]
                repo.store_bar(sym, row)
            else:
                p = 100.0 + 0.01 * offset
                repo.store_bar(sym, _bar(minute_dt.replace(second=0), p))

    # Advance past 10:01:08 ET so the 10:00 ORB check runs.
    clock[0] = datetime(2026, 12, 28, 10, 1, 15, tzinfo=NY).astimezone(timezone.utc)
    engine.run_cycle(clock[0])

    snap = repo.get_snapshot()
    assert snap["latest_check"]["strategy_version"] == "orb-rvol-v1"
    assert snap["latest_check"]["status"] == "entries_selected"
    pending = repo.pending_orders()
    assert [row["symbol"] for row in pending] == ["AAPL"]

    # Fill the BUY order on the next observed trade; verifies size_entry accepts profile stop bounds.
    clock[0] = datetime(2026, 12, 28, 10, 1, 20, tzinfo=NY).astimezone(timezone.utc)
    engine.on_trade("AAPL", {"price": 101.55, "volume": 10.0, "timestamp": clock[0].isoformat()})
    positions = repo.load_positions()
    assert len(positions) == 1
    assert positions[0].symbol == "AAPL"
    assert 0.0075 <= positions[0].stop_fraction <= 0.025
