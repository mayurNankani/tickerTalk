"""Pure-Python deterministic observational chart & price-action pattern detectors.

All detected patterns are strictly observational context and have ZERO impact
on Short, Medium, or Long-Term technical scores. Zero third-party imports
(stdlib + ``core.*`` only).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import List, Optional

from core.analysis.technical.models import (
    CleanBar,
    DetectedPattern,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
)

_CATEGORY_RANK = {
    "risk": 0,
    "breakout": 1,
    "reversal": 2,
    "continuation": 3,
    "volatility": 4,
}


def _is_synthetic_live_bar(bar: CleanBar) -> bool:
    """Return True if a trailing bar looks like a flat, zero-volume live-reconciliation bar."""
    return bar.high == bar.low and (bar.volume is None or bar.volume == 0.0)


def _bar_rvol(
    bars: Sequence[CleanBar],
    idx: int,
    fallback_avg_vol: Optional[float] = None,
) -> Optional[float]:
    """Compute single-bar relative volume against the prior 20 bars' average volume."""
    if idx < 0 or idx >= len(bars):
        return None
    vol = bars[idx].volume
    if vol is None:
        return None

    start = max(0, idx - 20)
    prior_vols = [
        b.volume
        for b in bars[start:idx]
        if b.volume is not None and b.volume > 0.0
    ]
    if len(prior_vols) >= 10:
        avg_vol = sum(prior_vols) / len(prior_vols)
        if avg_vol > 0.0:
            return vol / avg_vol

    if fallback_avg_vol is not None and fallback_avg_vol > 0.0:
        return vol / fallback_avg_vol
    return None


def _detect_volatility_squeeze(
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
) -> Optional[DetectedPattern]:
    """Detect Bollinger bandwidth squeeze using precomputed indicator & expected-move data."""
    bb = indicators.bollinger
    if not bb.is_squeeze:
        return None

    parts: List[str] = ["Bollinger Band width is compressed in a volatility squeeze"]
    if bb.width_percentile is not None:
        parts.append(f"({bb.width_percentile:.0f}th percentile)")
    if levels.expected_move_1w is not None:
        em = levels.expected_move_1w
        parts.append(
            f"with 1-week expected move ±{em.move_pct:.1f}% (${em.lower:.2f}–${em.upper:.2f})"
        )
    detail = " ".join(parts) + "; watch for directional range expansion."

    ref_level = round(bb.middle, 2) if bb.middle is not None else None
    return DetectedPattern(
        code="volatility_squeeze",
        name="Volatility Squeeze",
        bias="neutral",
        category="volatility",
        strength="confirmed",
        detail=detail,
        reference_level=ref_level,
    )


def _match_flag(
    bars: Sequence[CleanBar],
    atr: float,
    *,
    bullish: bool,
    fallback_avg_vol: Optional[float],
) -> Optional[DetectedPattern]:
    """Search trailing ~15 bars for a Bull Flag or Bear Flag (confirmed preferred over emerging)."""
    n = len(bars)
    if n < 7:
        return None

    last = bars[-1]
    last_rvol = _bar_rvol(bars, n - 1, fallback_avg_vol)

    # Check confirmed breakout (flag ends at n-2, latest bar breaks out) before emerging (flag ends at n-1)
    for is_confirmed in (True, False):
        flag_end = n - 1 if is_confirmed else n
        best_score: Optional[tuple[float, float]] = None
        best_pattern: Optional[DetectedPattern] = None
        for flag_len in range(3, 8):
            flag_start = flag_end - flag_len
            if flag_start < 3:
                continue
            flag_bars = bars[flag_start:flag_end]
            flag_high = max(b.high for b in flag_bars)
            flag_low = min(b.low for b in flag_bars)
            flag_range = flag_high - flag_low

            if is_confirmed:
                if last_rvol is None or last_rvol < 1.2:
                    continue
                if bullish and last.close <= flag_high:
                    continue
                if not bullish and last.close >= flag_low:
                    continue

            for pole_len in range(3, 8):
                pole_start = flag_start - pole_len
                if pole_start < 0:
                    continue
                # Keep entire impulse + consolidation within trailing ~15 bars
                if n - pole_start > 15:
                    continue

                pole_bars = bars[pole_start:flag_start]
                base_close = bars[pole_start - 1].close if pole_start > 0 else pole_bars[0].open
                pole_high = max(b.high for b in pole_bars)
                pole_low = min(b.low for b in pole_bars)
                pole_height = pole_high - pole_low
                if pole_height <= 0.0:
                    continue

                if bullish:
                    pole_move = pole_bars[-1].close - base_close
                    if pole_move < 2.5 * atr:
                        continue
                    # Consolidation must be tight and not retrace > 50% of pole gain
                    if flag_range > 0.45 * pole_height:
                        continue
                    if (pole_bars[-1].close - flag_low) > 0.50 * pole_move:
                        continue
                    if flag_low < base_close + 0.50 * pole_move:
                        continue
                    # Prevent a smooth ongoing rally from masquerading as a flag
                    if flag_high > pole_high + 0.5 * atr:
                        continue
                else:
                    pole_move = base_close - pole_bars[-1].close
                    if pole_move < 2.5 * atr:
                        continue
                    if flag_range > 0.45 * pole_height:
                        continue
                    if (flag_high - pole_bars[-1].close) > 0.50 * pole_move:
                        continue
                    if flag_high > base_close - 0.50 * pole_move:
                        continue
                    if flag_low < pole_low - 0.5 * atr:
                        continue

                # Volume checks (when volume is available)
                pole_vols = [b.volume for b in pole_bars if b.volume is not None]
                flag_vols = [b.volume for b in flag_bars if b.volume is not None]
                if pole_vols:
                    pole_rvols = [
                        _bar_rvol(bars, j, fallback_avg_vol)
                        for j in range(pole_start, flag_start)
                    ]
                    valid_pole_rvols = [r for r in pole_rvols if r is not None]
                    if valid_pole_rvols and max(valid_pole_rvols) < 1.3:
                        continue
                    if flag_vols:
                        avg_pole_vol = sum(pole_vols) / len(pole_vols)
                        avg_flag_vol = sum(flag_vols) / len(flag_vols)
                        if avg_flag_vol >= avg_pole_vol:
                            continue

                candidate_score = (pole_move, -(flag_range / pole_height))
                if best_score is not None and candidate_score <= best_score:
                    continue

                atr_mult = pole_move / atr
                if bullish:
                    ref = round(flag_high, 2)
                    if is_confirmed:
                        detail = (
                            f"{pole_len}-bar +{atr_mult:.1f} ATR impulse followed by {flag_len}-bar "
                            f"tight consolidation; broke above ${ref:.2f} flag high on "
                            f"{last_rvol:.1f}x RVOL."
                        )
                    else:
                        detail = (
                            f"{pole_len}-bar +{atr_mult:.1f} ATR impulse followed by orderly "
                            f"{flag_len}-bar consolidation; watching ${ref:.2f} breakout level."
                        )
                    best_score = candidate_score
                    best_pattern = DetectedPattern(
                        code="bull_flag",
                        name="Bull Flag",
                        bias="bullish",
                        category="continuation",
                        strength="confirmed" if is_confirmed else "emerging",
                        detail=detail,
                        reference_level=ref,
                    )
                else:
                    ref = round(flag_low, 2)
                    if is_confirmed:
                        detail = (
                            f"{pole_len}-bar -{atr_mult:.1f} ATR down-impulse followed by {flag_len}-bar "
                            f"counter-trend consolidation; broke below ${ref:.2f} flag low on "
                            f"{last_rvol:.1f}x RVOL."
                        )
                    else:
                        detail = (
                            f"{pole_len}-bar -{atr_mult:.1f} ATR down-impulse followed by orderly "
                            f"{flag_len}-bar counter-trend consolidation; watching ${ref:.2f} breakdown level."
                        )
                    best_score = candidate_score
                    best_pattern = DetectedPattern(
                        code="bear_flag",
                        name="Bear Flag",
                        bias="bearish",
                        category="continuation",
                        strength="confirmed" if is_confirmed else "emerging",
                        detail=detail,
                        reference_level=ref,
                    )

        if best_pattern is not None:
            return best_pattern

    return None


def _detect_bull_or_bear_flag(
    bars: Sequence[CleanBar],
    atr: float,
    regime: RegimeAssessment,
    fallback_avg_vol: Optional[float],
) -> Optional[DetectedPattern]:
    """Detect Bull Flag (uptrend/transition) or Bear Flag (downtrend/transition)."""
    bull: Optional[DetectedPattern] = None
    bear: Optional[DetectedPattern] = None

    if regime.trend_regime in ("uptrend", "transition"):
        bull = _match_flag(bars, atr, bullish=True, fallback_avg_vol=fallback_avg_vol)
    if regime.trend_regime in ("downtrend", "transition"):
        bear = _match_flag(bars, atr, bullish=False, fallback_avg_vol=fallback_avg_vol)

    if bull and bear:
        if bull.strength == "confirmed" and bear.strength != "confirmed":
            return bull
        if bear.strength == "confirmed" and bull.strength != "confirmed":
            return bear
        return None
    return bull or bear


def _detect_three_crows_or_soldiers(
    bars: Sequence[CleanBar],
    atr: float,
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
) -> Optional[DetectedPattern]:
    """Detect gap-tolerant daily Three Black Crows or Three White Soldiers."""
    if len(bars) < 3:
        return None

    b1, b2, b3 = bars[-3], bars[-2], bars[-1]
    trio = (b1, b2, b3)

    # Three Black Crows
    all_bearish = all(b.close < b.open for b in trio)
    if all_bearish and (b3.close < b2.close < b1.close) and (b3.low < b2.low < b1.low):
        valid_crows = True
        for b in trio:
            rng = b.high - b.low
            body = b.open - b.close
            if rng <= 0.0 or body < 0.55 * rng or body < 0.5 * atr:
                valid_crows = False
                break
            if (b.close - b.low) / rng > 0.30:
                valid_crows = False
                break
        if valid_crows:
            ctx_notes: List[str] = []
            if indicators.sma_20 is not None:
                if b1.open >= indicators.sma_20 and b3.close < indicators.sma_20:
                    ctx_notes.append(f"breaking below SMA20 (${indicators.sma_20:.2f})")
                elif b3.close < indicators.sma_20:
                    ctx_notes.append(f"trading below SMA20 (${indicators.sma_20:.2f})")
            if levels.supports:
                nearest_sup = levels.supports[0]
                if b3.close <= nearest_sup.price * 1.01:
                    ctx_notes.append(f"pressuring {nearest_sup.label} (${nearest_sup.price:.2f})")
            if regime.extension_state == "extended_low":
                ctx_notes.append(
                    "extended low state raises short-term bounce/exhaustion risk"
                )
            suffix = f" ({'; '.join(ctx_notes)})." if ctx_notes else "."
            return DetectedPattern(
                code="three_black_crows",
                name="Three Black Crows",
                bias="bearish",
                category="reversal",
                strength="confirmed",
                detail=(
                    f"Three consecutive strong bearish sessions with progressively lower closes "
                    f"and lows into the bottom 30% of each bar{suffix}"
                ),
                reference_level=round(b1.high, 2),
            )

    # Three White Soldiers
    all_bullish = all(b.close > b.open for b in trio)
    if all_bullish and (b3.close > b2.close > b1.close) and (b3.high > b2.high > b1.high):
        valid_soldiers = True
        for b in trio:
            rng = b.high - b.low
            body = b.close - b.open
            if rng <= 0.0 or body < 0.55 * rng or body < 0.5 * atr:
                valid_soldiers = False
                break
            if (b.high - b.close) / rng > 0.30:
                valid_soldiers = False
                break
        if valid_soldiers:
            ctx_notes = []
            if indicators.sma_20 is not None:
                if b1.open <= indicators.sma_20 and b3.close > indicators.sma_20:
                    ctx_notes.append(f"reclaiming SMA20 (${indicators.sma_20:.2f})")
                elif b3.close > indicators.sma_20:
                    ctx_notes.append(f"holding above SMA20 (${indicators.sma_20:.2f})")
            if regime.extension_state == "stretched_high":
                ctx_notes.append(
                    "stretched high state raises short-term pullback/exhaustion risk"
                )
            suffix = f" ({'; '.join(ctx_notes)})." if ctx_notes else "."
            return DetectedPattern(
                code="three_white_soldiers",
                name="Three White Soldiers",
                bias="bullish",
                category="reversal",
                strength="confirmed",
                detail=(
                    f"Three consecutive strong bullish sessions with progressively higher closes "
                    f"and highs into the top 30% of each bar{suffix}"
                ),
                reference_level=round(b1.low, 2),
            )

    return None


def _detect_acute_capitulation(
    bars: Sequence[CleanBar],
    atr: float,
    fallback_avg_vol: Optional[float],
) -> Optional[DetectedPattern]:
    """Detect acute multi-day or single-day capitulation selloff as a defensive risk warning."""
    n = len(bars)
    if n < 2:
        return None

    last = bars[-1]
    rng = last.high - last.low
    if rng <= 0.0:
        return None
    # Latest completed bar must close in the bottom 25% of its daily range
    if (last.close - last.low) / rng > 0.25:
        return None

    drop_1d = last.close - bars[-2].close
    multi_drops = [last.close - bars[-1 - k].close for k in (3, 4, 5) if n > k]
    worst_multi_drop = min(multi_drops) if multi_drops else 0.0

    recent_rvols = [
        _bar_rvol(bars, idx, fallback_avg_vol)
        for idx in range(max(0, n - 3), n)
    ]
    valid_rvols = [r for r in recent_rvols if r is not None]

    if valid_rvols:
        max_rvol = max(valid_rvols)
        if max_rvol < 1.8:
            return None
        triggered_1d = drop_1d <= -2.5 * atr
        triggered_multi = bool(multi_drops) and worst_multi_drop <= -3.0 * atr
        if not (triggered_1d or triggered_multi):
            return None
        drop_atr = abs(min(drop_1d, worst_multi_drop)) / atr
        detail = (
            f"Sharp -{drop_atr:.1f} ATR selloff closing in the bottom 25% of the range "
            f"with peak 3-day RVOL {max_rvol:.1f}x; elevated capitulation risk."
        )
    else:
        worst_drop = min(drop_1d, worst_multi_drop) if multi_drops else drop_1d
        if worst_drop > -3.5 * atr:
            return None
        drop_atr = abs(worst_drop) / atr
        detail = (
            f"Sharp -{drop_atr:.1f} ATR selloff closing in the bottom 25% of the range "
            f"(volume unavailable); elevated capitulation risk."
        )

    return DetectedPattern(
        code="acute_capitulation",
        name="Acute Capitulation",
        bias="bearish",
        category="risk",
        strength="confirmed",
        detail=detail,
        reference_level=round(last.low, 2),
    )


def _detect_volume_breakout_or_breakdown(
    bars: Sequence[CleanBar],
    fallback_avg_vol: Optional[float],
) -> Optional[DetectedPattern]:
    """Detect 20-day range breakout or breakdown confirmed by RVOL >= 1.5."""
    if len(bars) < 21:
        return None

    last = bars[-1]
    rng = last.high - last.low
    if rng <= 0.0:
        return None

    last_rvol = _bar_rvol(bars, len(bars) - 1, fallback_avg_vol)
    if last_rvol is None or last_rvol < 1.5:
        return None

    prior_20 = bars[-21:-1]
    prior_high = max(b.high for b in prior_20)
    prior_low = min(b.low for b in prior_20)

    if last.close > prior_high and (last.high - last.close) / rng <= 0.25:
        ref = round(prior_high, 2)
        return DetectedPattern(
            code="volume_breakout",
            name="Volume-Confirmed Breakout",
            bias="bullish",
            category="breakout",
            strength="confirmed",
            detail=(
                f"Closed at ${last.close:.2f} above 20-day high (${ref:.2f}) in the top 25% "
                f"of the daily range on {last_rvol:.1f}x RVOL."
            ),
            reference_level=ref,
        )

    if last.close < prior_low and (last.close - last.low) / rng <= 0.25:
        ref = round(prior_low, 2)
        return DetectedPattern(
            code="volume_breakdown",
            name="Volume-Confirmed Breakdown",
            bias="bearish",
            category="breakout",
            strength="confirmed",
            detail=(
                f"Closed at ${last.close:.2f} below 20-day low (${ref:.2f}) in the bottom 25% "
                f"of the daily range on {last_rvol:.1f}x RVOL."
            ),
            reference_level=ref,
        )

    return None


def _detect_bull_or_bear_trap(
    bars: Sequence[CleanBar],
    fallback_avg_vol: Optional[float],
) -> Optional[DetectedPattern]:
    """Detect failed 20-day breakout (Bull Trap) or failed 20-day breakdown (Bear Trap)."""
    if len(bars) < 21:
        return None

    last = bars[-1]
    rng = last.high - last.low
    if rng <= 0.0:
        return None

    last_rvol = _bar_rvol(bars, len(bars) - 1, fallback_avg_vol)
    if last_rvol is not None and last_rvol < 1.2:
        return None

    prior_20 = bars[-21:-1]
    prior_high = max(b.high for b in prior_20)
    prior_low = min(b.low for b in prior_20)

    vol_note = f" on {last_rvol:.1f}x RVOL" if last_rvol is not None else ""

    upper_wick = last.high - max(last.open, last.close)
    if last.high > prior_high and last.close < prior_high and (upper_wick / rng) >= 0.40:
        ref = round(prior_high, 2)
        wick_pct = (upper_wick / rng) * 100.0
        return DetectedPattern(
            code="bull_trap",
            name="Bull Trap",
            bias="bearish",
            category="risk",
            strength="confirmed",
            detail=(
                f"Intraday push above 20-day high (${ref:.2f}) rejected with a {wick_pct:.0f}% "
                f"upper wick and close back below resistance{vol_note}."
            ),
            reference_level=ref,
        )

    lower_wick = min(last.open, last.close) - last.low
    if last.low < prior_low and last.close > prior_low and (lower_wick / rng) >= 0.40:
        ref = round(prior_low, 2)
        wick_pct = (lower_wick / rng) * 100.0
        return DetectedPattern(
            code="bear_trap",
            name="Bear Trap",
            bias="bullish",
            category="risk",
            strength="confirmed",
            detail=(
                f"Intraday undercut below 20-day low (${ref:.2f}) rejected with a {wick_pct:.0f}% "
                f"lower wick and close back above support{vol_note}."
            ),
            reference_level=ref,
        )

    return None


def _priority_key(pattern: DetectedPattern) -> tuple[int, int, int, str]:
    is_risk = 0 if pattern.category == "risk" else 1
    is_confirmed = 0 if pattern.strength == "confirmed" else 1
    cat_rank = _CATEGORY_RANK.get(pattern.category, 9)
    return (is_risk, is_confirmed, cat_rank, pattern.code)


def detect_patterns(
    bars: Sequence[CleanBar],
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
    *,
    max_patterns: int = 4,
) -> List[DetectedPattern]:
    """Detect observational chart and price-action patterns from daily OHLCV bars.

    Excludes a trailing synthetic flat/zero-volume live-reconciliation bar before
    evaluating candlestick and volume patterns, while still allowing Bollinger
    volatility squeeze detection.
    """
    candidates: List[DetectedPattern] = []

    squeeze = _detect_volatility_squeeze(indicators, levels)
    if squeeze is not None:
        candidates.append(squeeze)

    eval_bars: List[CleanBar] = list(bars)
    if eval_bars and _is_synthetic_live_bar(eval_bars[-1]):
        eval_bars = eval_bars[:-1]

    atr = indicators.atr_14
    fallback_avg_vol = indicators.volume.avg_volume_20d

    if eval_bars and atr is not None and atr > 0.0:
        flag = _detect_bull_or_bear_flag(eval_bars, atr, regime, fallback_avg_vol)
        if flag is not None:
            candidates.append(flag)

        trio = _detect_three_crows_or_soldiers(eval_bars, atr, indicators, levels, regime)
        if trio is not None:
            candidates.append(trio)

        cap = _detect_acute_capitulation(eval_bars, atr, fallback_avg_vol)
        if cap is not None:
            candidates.append(cap)

    if eval_bars:
        brk = _detect_volume_breakout_or_breakdown(eval_bars, fallback_avg_vol)
        if brk is not None:
            candidates.append(brk)

        trap = _detect_bull_or_bear_trap(eval_bars, fallback_avg_vol)
        if trap is not None:
            candidates.append(trap)

    candidates.sort(key=_priority_key)

    # Deduplicate by code and filter out lower-priority emerging patterns that
    # directly contradict a confirmed directional risk/breakout/reversal signal.
    confirmed_biases = {
        p.bias
        for p in candidates
        if p.strength == "confirmed" and p.bias in ("bullish", "bearish")
    }
    filtered: List[DetectedPattern] = []
    seen_codes: set[str] = set()
    for p in candidates:
        if p.code in seen_codes:
            continue
        if (
            p.strength == "emerging"
            and p.bias in ("bullish", "bearish")
            and any(b != p.bias for b in confirmed_biases)
        ):
            continue
        seen_codes.add(p.code)
        filtered.append(p)
        if len(filtered) >= max_patterns:
            break

    return filtered
