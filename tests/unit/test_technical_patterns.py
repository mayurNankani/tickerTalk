"""Unit tests for observational chart & price-action pattern detection.

All fixtures are 100% synthetic and deterministic — zero live network calls.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from core.analysis.technical import (
    BollingerBands,
    CleanBar,
    DetectedPattern,
    ExpectedMoveBand,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
    VolumeMetrics,
    analyze_technical,
    detect_patterns,
    reconcile_candles_with_live_price,
    to_brief_dict,
)
from core.analysis.technical.indicators import clean_candles, compute_indicators
from core.analysis.technical.levels import attach_invalidation_level, compute_levels
from core.analysis.technical.regime import assess_regime
from core.analysis.technical.scoring import score_technical_report


def _trading_dates(count: int, start: date = date(2025, 1, 2)) -> List[date]:
    days: List[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_bars(
    ohlcv: List[Tuple[float, float, float, float, Optional[float]]],
    *,
    start: date = date(2025, 1, 2),
) -> List[CleanBar]:
    days = _trading_dates(len(ohlcv), start=start)
    bars: List[CleanBar] = []
    for day, (o, h, l, c, v) in zip(days, ohlcv, strict=True):
        bars.append(
            CleanBar(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                day=day,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=v,
            )
        )
    return bars


def _flat_base_ohlcv(
    n: int = 60,
    base: float = 100.0,
    vol: Optional[float] = 1_000_000.0,
) -> List[Tuple[float, float, float, float, Optional[float]]]:
    """Gentle oscillating base around `base` with ATR ~ 1.0."""
    rows: List[Tuple[float, float, float, float, Optional[float]]] = []
    for i in range(n):
        c = base + 0.4 * math.sin(i * 0.7)
        o = c - 0.15 if i % 2 == 0 else c + 0.15
        h = max(o, c) + 0.45
        l = min(o, c) - 0.45
        rows.append((o, h, l, c, vol))
    return rows


def _make_snapshot(
    *,
    atr: float = 1.0,
    sma_20: Optional[float] = 100.0,
    avg_vol: Optional[float] = 1_000_000.0,
    is_squeeze: bool = False,
    width_percentile: Optional[float] = 12.0,
    bb_middle: Optional[float] = 100.0,
) -> IndicatorSnapshot:
    return IndicatorSnapshot(
        bar_count=60,
        as_of="2025-04-01",
        close=100.0,
        sma_20=sma_20,
        atr_14=atr,
        bollinger=BollingerBands(
            upper=102.0,
            middle=bb_middle,
            lower=98.0,
            width=0.04,
            percent_b=0.5,
            is_squeeze=is_squeeze,
            width_percentile=width_percentile,
        ),
        volume=VolumeMetrics(avg_volume_20d=avg_vol),
    )


def _make_regime(
    trend: str = "uptrend",
    extension: str = "neutral",
) -> RegimeAssessment:
    return RegimeAssessment(
        trend_regime=trend,
        volatility_regime="normal",
        extension_state=extension,
        market_regime="risk_on",
    )


def _make_levels(expected_move_1w: Optional[ExpectedMoveBand] = None) -> LevelStructure:
    return LevelStructure(expected_move_1w=expected_move_1w)


# ---------------------------------------------------------------------------
# 1. Bull Flag & Bear Flag
# ---------------------------------------------------------------------------


def test_bull_flag_emerging_and_confirmed():
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    # 4-bar impulse pole: +4.0 gain (ATR=1.0 -> 4.0 ATR) with high pole volume
    rows.extend(
        [
            (100.0, 101.2, 99.9, 101.0, 1_500_000.0),
            (101.0, 102.3, 100.9, 102.1, 1_800_000.0),
            (102.1, 103.3, 102.0, 103.1, 1_600_000.0),
            (103.1, 104.2, 103.0, 104.0, 1_500_000.0),
        ]
    )
    # 4-bar tight consolidation: range 104.0 - 102.8 = 1.2 (<= 0.45 * 4.3), pullback < 50%, lower vol
    rows.extend(
        [
            (103.9, 104.0, 103.3, 103.5, 800_000.0),
            (103.5, 103.7, 103.0, 103.2, 750_000.0),
            (103.2, 103.5, 102.8, 103.1, 700_000.0),
            (103.1, 103.6, 102.9, 103.4, 720_000.0),
        ]
    )
    bars_emerging = _make_bars(rows)
    patterns = detect_patterns(
        bars_emerging, _make_snapshot(atr=1.0), _make_levels(), _make_regime("uptrend")
    )
    bull_flags = [p for p in patterns if p.code == "bull_flag"]
    assert len(bull_flags) == 1
    assert bull_flags[0].bias == "bullish"
    assert bull_flags[0].category == "continuation"
    assert bull_flags[0].strength == "emerging"
    assert bull_flags[0].reference_level == 104.0

    # Add confirmed breakout bar above 104.0 on RVOL >= 1.2
    rows_confirmed = list(rows)
    rows_confirmed.append((103.6, 105.2, 103.5, 105.0, 1_600_000.0))
    bars_confirmed = _make_bars(rows_confirmed)
    patterns_conf = detect_patterns(
        bars_confirmed, _make_snapshot(atr=1.0), _make_levels(), _make_regime("uptrend")
    )
    bull_flags_conf = [p for p in patterns_conf if p.code == "bull_flag"]
    assert len(bull_flags_conf) == 1
    assert bull_flags_conf[0].strength == "confirmed"
    assert bull_flags_conf[0].reference_level == 104.0


def test_bear_flag_emerging_and_confirmed():
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    # 4-bar downward pole: -4.0 drop (ATR=1.0) with RVOL >= 1.3
    rows.extend(
        [
            (100.0, 100.1, 98.8, 99.0, 1_500_000.0),
            (99.0, 99.1, 97.7, 97.9, 1_800_000.0),
            (97.9, 98.0, 96.7, 96.9, 1_600_000.0),
            (96.9, 97.0, 95.8, 96.0, 1_500_000.0),
        ]
    )
    # 4-bar tight upward counter-trend flag on lighter volume
    rows.extend(
        [
            (96.1, 96.6, 96.0, 96.4, 800_000.0),
            (96.4, 97.0, 96.3, 96.8, 750_000.0),
            (96.8, 97.2, 96.6, 97.0, 700_000.0),
            (97.0, 97.1, 96.5, 96.7, 720_000.0),
        ]
    )
    bars_emerging = _make_bars(rows)
    patterns = detect_patterns(
        bars_emerging, _make_snapshot(atr=1.0), _make_levels(), _make_regime("downtrend")
    )
    bear_flags = [p for p in patterns if p.code == "bear_flag"]
    assert len(bear_flags) == 1
    assert bear_flags[0].bias == "bearish"
    assert bear_flags[0].category == "continuation"
    assert bear_flags[0].strength == "emerging"
    assert bear_flags[0].reference_level == 96.0

    # Add confirmed breakdown bar below 96.0 on RVOL >= 1.2
    rows_confirmed = list(rows)
    rows_confirmed.append((96.5, 96.6, 94.8, 95.0, 1_600_000.0))
    bars_confirmed = _make_bars(rows_confirmed)
    patterns_conf = detect_patterns(
        bars_confirmed, _make_snapshot(atr=1.0), _make_levels(), _make_regime("downtrend")
    )
    bear_flags_conf = [p for p in patterns_conf if p.code == "bear_flag"]
    assert len(bear_flags_conf) == 1
    assert bear_flags_conf[0].strength == "confirmed"
    assert bear_flags_conf[0].reference_level == 96.0


# ---------------------------------------------------------------------------
# 2. Three Black Crows & Three White Soldiers
# ---------------------------------------------------------------------------


def test_three_black_crows_and_extended_low_context():
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    # 3 strong bearish bars with progressively lower closes and lows, body >= 55% range and >= 0.5 ATR
    rows.extend(
        [
            (100.2, 100.3, 98.9, 99.0, 1_100_000.0),
            (99.1, 99.2, 97.7, 97.8, 1_100_000.0),
            (97.9, 98.0, 96.5, 96.6, 1_100_000.0),
        ]
    )
    bars = _make_bars(rows)
    patterns = detect_patterns(
        bars,
        _make_snapshot(atr=1.0, sma_20=99.5),
        _make_levels(),
        _make_regime("downtrend", extension="extended_low"),
    )
    crows = [p for p in patterns if p.code == "three_black_crows"]
    assert len(crows) == 1
    assert crows[0].bias == "bearish"
    assert crows[0].category == "reversal"
    assert crows[0].strength == "confirmed"
    assert "SMA20" in crows[0].detail
    assert "bounce/exhaustion" in crows[0].detail


def test_three_white_soldiers_and_stretched_high_context():
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    rows.extend(
        [
            (99.8, 101.1, 99.7, 101.0, 1_100_000.0),
            (100.9, 102.3, 100.8, 102.2, 1_100_000.0),
            (102.1, 103.5, 102.0, 103.4, 1_100_000.0),
        ]
    )
    bars = _make_bars(rows)
    patterns = detect_patterns(
        bars,
        _make_snapshot(atr=1.0, sma_20=100.5),
        _make_levels(),
        _make_regime("uptrend", extension="stretched_high"),
    )
    soldiers = [p for p in patterns if p.code == "three_white_soldiers"]
    assert len(soldiers) == 1
    assert soldiers[0].bias == "bullish"
    assert soldiers[0].category == "reversal"
    assert soldiers[0].strength == "confirmed"
    assert "SMA20" in soldiers[0].detail
    assert "pullback/exhaustion" in soldiers[0].detail


# ---------------------------------------------------------------------------
# 3. Acute Capitulation
# ---------------------------------------------------------------------------


def test_acute_capitulation_with_volume_and_without_volume():
    # Case A: Single-day -3.0 ATR drop closing in bottom 25% on 2.2x RVOL
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    rows.append((99.8, 99.9, 96.7, 96.9, 2_200_000.0))
    bars = _make_bars(rows)
    patterns = detect_patterns(
        bars, _make_snapshot(atr=1.0), _make_levels(), _make_regime("downtrend")
    )
    caps = [p for p in patterns if p.code == "acute_capitulation"]
    assert len(caps) == 1
    assert caps[0].bias == "bearish"
    assert caps[0].category == "risk"
    assert caps[0].strength == "confirmed"
    assert "RVOL" in caps[0].detail

    # Case B: Missing volume — -3.0 ATR should NOT trigger, -4.0 ATR SHOULD trigger
    rows_novol_mild = _flat_base_ohlcv(50, base=100.0, vol=None)
    rows_novol_mild.append((99.8, 99.9, 96.9, 97.0, None))
    p_mild = detect_patterns(
        _make_bars(rows_novol_mild),
        _make_snapshot(atr=1.0, avg_vol=None),
        _make_levels(),
        _make_regime("downtrend"),
    )
    assert not any(p.code == "acute_capitulation" for p in p_mild)

    rows_novol_severe = _flat_base_ohlcv(50, base=100.0, vol=None)
    rows_novol_severe.append((99.8, 99.9, 95.8, 96.0, None))
    p_severe = detect_patterns(
        _make_bars(rows_novol_severe),
        _make_snapshot(atr=1.0, avg_vol=None),
        _make_levels(),
        _make_regime("downtrend"),
    )
    assert any(p.code == "acute_capitulation" for p in p_severe)


# ---------------------------------------------------------------------------
# 4. Volatility Squeeze
# ---------------------------------------------------------------------------


def test_volatility_squeeze_cites_percentile_and_expected_move():
    bars = _make_bars(_flat_base_ohlcv(50, base=100.0))
    em_1w = ExpectedMoveBand(
        horizon="1w",
        atr_multiple=2.236,
        move_abs=2.5,
        move_pct=2.5,
        lower=97.5,
        upper=102.5,
    )
    patterns = detect_patterns(
        bars,
        _make_snapshot(atr=1.0, is_squeeze=True, width_percentile=8.0, bb_middle=100.0),
        _make_levels(expected_move_1w=em_1w),
        _make_regime("range"),
    )
    squeezes = [p for p in patterns if p.code == "volatility_squeeze"]
    assert len(squeezes) == 1
    assert squeezes[0].bias == "neutral"
    assert squeezes[0].category == "volatility"
    assert squeezes[0].strength == "confirmed"
    assert "8th percentile" in squeezes[0].detail
    assert "2.5%" in squeezes[0].detail


# ---------------------------------------------------------------------------
# 5. Volume-Confirmed Breakout & Breakdown
# ---------------------------------------------------------------------------


def test_volume_breakout_and_breakdown():
    # Breakout
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    prior_high = max(r[1] for r in rows[-20:])
    rows.append((prior_high - 0.2, prior_high + 1.5, prior_high - 0.3, prior_high + 1.35, 1_800_000.0))
    patterns = detect_patterns(
        _make_bars(rows), _make_snapshot(atr=1.0), _make_levels(), _make_regime("uptrend")
    )
    brks = [p for p in patterns if p.code == "volume_breakout"]
    assert len(brks) == 1
    assert brks[0].bias == "bullish"
    assert brks[0].category == "breakout"
    assert brks[0].reference_level == round(prior_high, 2)

    # Skipped if volume is missing
    rows_novol = _flat_base_ohlcv(50, base=100.0, vol=None)
    rows_novol.append((prior_high - 0.2, prior_high + 1.5, prior_high - 0.3, prior_high + 1.35, None))
    p_novol = detect_patterns(
        _make_bars(rows_novol),
        _make_snapshot(atr=1.0, avg_vol=None),
        _make_levels(),
        _make_regime("uptrend"),
    )
    assert not any(p.code == "volume_breakout" for p in p_novol)

    # Breakdown
    rows_dn = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    prior_low = min(r[2] for r in rows_dn[-20:])
    rows_dn.append((prior_low + 0.2, prior_low + 0.3, prior_low - 1.5, prior_low - 1.35, 1_750_000.0))
    p_dn = detect_patterns(
        _make_bars(rows_dn), _make_snapshot(atr=1.0), _make_levels(), _make_regime("downtrend")
    )
    bkds = [p for p in p_dn if p.code == "volume_breakdown"]
    assert len(bkds) == 1
    assert bkds[0].bias == "bearish"
    assert bkds[0].category == "breakout"
    assert bkds[0].reference_level == round(prior_low, 2)


# ---------------------------------------------------------------------------
# 6. Bull Trap & Bear Trap
# ---------------------------------------------------------------------------


def test_bull_trap_and_bear_trap():
    # Bull Trap: intraday push above 20d high, closes back below with >= 40% upper wick on RVOL >= 1.2
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    prior_high = max(r[1] for r in rows[-20:])
    rows.append((prior_high - 0.2, prior_high + 1.6, prior_high - 0.5, prior_high - 0.3, 1_400_000.0))
    patterns = detect_patterns(
        _make_bars(rows), _make_snapshot(atr=1.0), _make_levels(), _make_regime("uptrend")
    )
    traps = [p for p in patterns if p.code == "bull_trap"]
    assert len(traps) == 1
    assert traps[0].bias == "bearish"
    assert traps[0].category == "risk"
    assert traps[0].reference_level == round(prior_high, 2)

    # Bear Trap: intraday drop below 20d low, closes back above with >= 40% lower wick on RVOL >= 1.2
    rows_bt = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    prior_low = min(r[2] for r in rows_bt[-20:])
    rows_bt.append((prior_low + 0.2, prior_low + 0.5, prior_low - 1.6, prior_low + 0.3, 1_400_000.0))
    p_bt = detect_patterns(
        _make_bars(rows_bt), _make_snapshot(atr=1.0), _make_levels(), _make_regime("downtrend")
    )
    btraps = [p for p in p_bt if p.code == "bear_trap"]
    assert len(btraps) == 1
    assert btraps[0].bias == "bullish"
    assert btraps[0].category == "risk"
    assert btraps[0].reference_level == round(prior_low, 2)


# ---------------------------------------------------------------------------
# 7. Negative / choppy case — no false positives
# ---------------------------------------------------------------------------


def test_choppy_sideways_series_does_not_false_trigger():
    bars = _make_bars(_flat_base_ohlcv(80, base=100.0, vol=1_000_000.0))
    patterns = detect_patterns(
        bars,
        _make_snapshot(atr=1.0, is_squeeze=False),
        _make_levels(),
        _make_regime("range"),
    )
    assert patterns == []


# ---------------------------------------------------------------------------
# 8. Synthetic trailing live-reconciliation bar guardrail
# ---------------------------------------------------------------------------


def test_synthetic_trailing_bar_is_excluded_but_squeeze_still_allowed():
    rows = _flat_base_ohlcv(50, base=100.0, vol=1_000_000.0)
    prior_high = max(r[1] for r in rows[-20:])
    # Completed breakout bar on day N
    rows.append((prior_high - 0.2, prior_high + 1.5, prior_high - 0.3, prior_high + 1.35, 1_800_000.0))
    completed_bars = _make_bars(rows)

    # Append a synthetic flat, zero-volume live-reconciliation bar on day N+1
    next_day = completed_bars[-1].day + timedelta(days=3)
    with_synthetic = reconcile_candles_with_live_price(
        completed_bars, live_price=prior_high + 1.60, today_et=next_day
    )
    assert len(with_synthetic) == len(completed_bars) + 1
    assert with_synthetic[-1].high == with_synthetic[-1].low
    assert with_synthetic[-1].volume == 0.0

    patterns = detect_patterns(
        with_synthetic,
        _make_snapshot(atr=1.0, is_squeeze=True, width_percentile=10.0),
        _make_levels(),
        _make_regime("uptrend"),
    )
    codes = {p.code for p in patterns}
    # Both the breakout on the last *completed* bar AND the volatility squeeze are detected
    assert "volume_breakout" in codes
    assert "volatility_squeeze" in codes

    # Conversely, if the base is flat and only a synthetic bar jumps far below, it must NOT trigger capitulation
    flat_bars = _make_bars(_flat_base_ohlcv(50, base=100.0, vol=1_000_000.0))
    next_day2 = flat_bars[-1].day + timedelta(days=3)
    flat_with_synth_drop = reconcile_candles_with_live_price(
        flat_bars, live_price=90.0, today_et=next_day2
    )
    p_flat = detect_patterns(
        flat_with_synth_drop,
        _make_snapshot(atr=1.0, is_squeeze=False),
        _make_levels(),
        _make_regime("range"),
    )
    assert p_flat == []


# ---------------------------------------------------------------------------
# 9. End-to-end wiring, serialization, and ZERO score impact
# ---------------------------------------------------------------------------


def test_end_to_end_brief_dict_and_zero_score_impact():
    rows = _flat_base_ohlcv(70, base=100.0, vol=1_000_000.0)
    # Add Three Black Crows + capitulation on heavy volume
    rows.extend(
        [
            (100.0, 100.1, 98.5, 98.6, 1_900_000.0),
            (98.6, 98.7, 97.0, 97.1, 2_100_000.0),
            (97.1, 97.2, 95.3, 95.4, 2_500_000.0),
        ]
    )
    bars = _make_bars(rows)

    report = analyze_technical(bars, symbol="TEST")
    assert len(report.patterns) >= 1
    assert all(isinstance(p, DetectedPattern) for p in report.patterns)

    # Risk pattern (acute_capitulation) must sort ahead of reversal/continuation/volatility
    assert report.patterns[0].category == "risk"

    # Serialization via to_dict() and to_brief_dict()
    full_dict = report.to_dict()
    brief_dict = to_brief_dict(report)
    assert "patterns" in full_dict
    assert "patterns" in brief_dict
    assert brief_dict["patterns"] == [asdict(p) for p in report.patterns]
    assert json.loads(json.dumps(brief_dict))["patterns"] == brief_dict["patterns"]

    # Zero score impact: compare directly against score_technical_report without patterns
    cleaned = clean_candles(bars)
    indicators = compute_indicators(cleaned)
    levels = compute_levels(cleaned, indicators)
    regime = assess_regime(cleaned, indicators, levels)
    levels = attach_invalidation_level(levels, indicators.close, indicators.atr_14, regime.trend_regime)
    baseline = score_technical_report(
        symbol="TEST", indicators=indicators, levels=levels, regime=regime
    )

    assert report.score == baseline.score
    assert report.label == baseline.label
    for h in ("short", "medium", "long"):
        assert report.horizons[h].score == baseline.horizons[h].score
        assert report.horizons[h].label == baseline.horizons[h].label
