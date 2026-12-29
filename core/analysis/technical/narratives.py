"""Narrative, driver, takeaway, and confidence synthesis for technical reports.

Pure Python — stdlib + ``core.*`` only.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from core.analysis.technical.models import (
    LONG_HISTORY_BARS,
    MIN_BARS_REQUIRED,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
)


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _lerp(x: float, x_lo: float, x_hi: float, s_lo: float = 0.0, s_hi: float = 100.0) -> float:
    if x_hi == x_lo:
        return (s_lo + s_hi) * 0.5
    t = (x - x_lo) / (x_hi - x_lo)
    t = max(0.0, min(1.0, t))
    return s_lo + t * (s_hi - s_lo)


def _range_sr_room_score(levels: LevelStructure) -> Optional[float]:
    """Compute range-regime support/resistance room score when not precomputed."""
    d_sup = abs(levels.supports[0].distance_pct) if levels.supports else None
    d_res = abs(levels.resistances[0].distance_pct) if levels.resistances else None

    if d_sup is not None and d_res is not None:
        total = d_sup + d_res
        if total <= 0.0:
            return 50.0
        return _lerp(d_res / total, 0.15, 0.85, 15.0, 85.0)
    if d_res is None and d_sup is not None:
        return 25.0
    if d_sup is None and d_res is not None:
        return 75.0
    return None


def _build_setup_label(
    regime: RegimeAssessment,
    levels: LevelStructure,
    headline_score: float,
    has_data: bool,
    *,
    sr_room_score: Optional[float] = None,
) -> str:
    if not has_data:
        return "Insufficient History"

    trend = regime.trend_regime
    ext = regime.extension_state
    flag_codes = {f.code for f in regime.risk_flags}

    if trend == "uptrend":
        if ext == "stretched_high":
            return "Uptrend · Extended"
        if ext == "pullback_in_uptrend":
            return "Uptrend · Pullback"
        return "Uptrend · Constructive"

    if trend == "downtrend":
        if "falling_knife" in flag_codes:
            return "Downtrend · Falling Knife"
        if ext == "bounce_in_downtrend":
            return "Downtrend · Relief Bounce"
        return "Downtrend · Weak"

    if trend == "range":
        sr_s = sr_room_score if sr_room_score is not None else _range_sr_room_score(levels)
        if sr_s is not None and sr_s >= 65.0:
            return "Range-Bound · Near Support"
        if sr_s is not None and sr_s <= 35.0:
            return "Range-Bound · Near Resistance"
        return "Range-Bound"

    if headline_score >= 58.0:
        return "Transition · Improving"
    if headline_score <= 42.0:
        return "Transition · Weakening"
    return "Transition · Mixed"


def _collect_drivers(
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
    *,
    sr_room_score: Optional[float] = None,
) -> Tuple[List[str], List[str]]:
    """Collect up to 4 bullish and 4 bearish factual drivers."""
    bullish: List[str] = []
    bearish: List[str] = []

    ma50 = levels.moving_averages.get("SMA50")
    ma200 = levels.moving_averages.get("SMA200")
    ma20 = levels.moving_averages.get("SMA20")

    # Primary MA structure
    if ma200 is not None and ma200.value is not None and ma200.distance_pct is not None:
        if ma200.above:
            bullish.append(
                f"Price holds {ma200.distance_pct:.1f}% above its 200-day SMA (${ma200.value:.2f})"
            )
        else:
            bearish.append(
                f"Price sits {abs(ma200.distance_pct):.1f}% below its 200-day SMA (${ma200.value:.2f})"
            )

    if ma50 is not None and ma50.value is not None and ma50.distance_pct is not None:
        if ma50.above and (ma50.slope_pct is None or ma50.slope_pct >= 0.0):
            bullish.append(
                f"Above rising 50-day SMA (${ma50.value:.2f}, +{ma50.distance_pct:.1f}%)"
            )
        elif not ma50.above and (ma50.slope_pct is None or ma50.slope_pct <= 0.0):
            bearish.append(
                f"Below declining 50-day SMA (${ma50.value:.2f}, {ma50.distance_pct:.1f}%)"
            )

    # ADX directional trend
    adx_val = indicators.adx.adx
    pdi = indicators.adx.plus_di
    mdi = indicators.adx.minus_di
    if adx_val is not None and adx_val >= 22.0 and pdi is not None and mdi is not None:
        if pdi > mdi:
            bullish.append(f"Directional trend confirms upside (ADX {adx_val:.1f}, +DI > -DI)")
        else:
            bearish.append(f"Directional trend confirms downside (ADX {adx_val:.1f}, -DI > +DI)")

    # Relative strength
    if indicators.rs_spy is not None and indicators.rs_spy.rs_3m is not None:
        rs3 = indicators.rs_spy.rs_3m
        if rs3 >= 3.0:
            bullish.append(f"Outperforming SPY by +{rs3:.1f}% over 3 months")
        elif rs3 <= -3.0:
            bearish.append(f"Trailing SPY by {rs3:.1f}% over 3 months")

    # Volume accumulation / distribution
    ud = indicators.volume.up_down_volume_ratio
    if ud is not None:
        if ud >= 1.25 and indicators.volume.obv_trend == "rising":
            bullish.append(f"Positive volume confirmation (up/down ratio {ud:.2f}x, rising OBV)")
        elif ud <= 0.80 and indicators.volume.obv_trend == "falling":
            bearish.append(f"Distribution volume pressure (up/down ratio {ud:.2f}x, falling OBV)")

    # Extension / risk warnings
    if regime.extension_state == "stretched_high" and ma20 is not None and ma20.distance_atr is not None:
        bearish.append(
            f"Stretched +{ma20.distance_atr:.1f} ATR above 20-day SMA (near-term pullback risk)"
        )
    elif regime.extension_state == "pullback_in_uptrend":
        bullish.append("Pullback near 20-day SMA while primary uptrend stays intact")

    flag_codes = {f.code for f in regime.risk_flags}
    if "falling_knife" in flag_codes and indicators.rsi_14 is not None:
        bearish.append(
            f"Oversold in a downtrend (RSI {indicators.rsi_14:.1f}) — falling-knife risk"
        )
    if "high_volatility" in flag_codes and indicators.atr_pct is not None:
        bearish.append(f"High daily volatility (ATR {indicators.atr_pct:.1f}% of price)")
    if "earnings_soon" in flag_codes:
        bearish.append("Upcoming earnings event elevates near-term gap risk")

    # Range-bound S&R proximity
    if regime.trend_regime == "range":
        sr_s = sr_room_score if sr_room_score is not None else _range_sr_room_score(levels)
        if sr_s is not None and sr_s >= 65.0 and levels.supports:
            s0 = levels.supports[0]
            bullish.append(
                f"Trading near range support (${s0.price:.2f}, {abs(s0.distance_pct):.1f}% below)"
            )
        elif sr_s is not None and sr_s <= 35.0 and levels.resistances:
            r0 = levels.resistances[0]
            bearish.append(
                f"Approaching range resistance (${r0.price:.2f}, {r0.distance_pct:.1f}% above)"
            )

    return bullish[:4], bearish[:4]


def _build_takeaway(
    symbol: str,
    setup_label: str,
    regime: RegimeAssessment,
    levels: LevelStructure,
    indicators: IndicatorSnapshot,
) -> str:
    name = symbol or "The stock"
    trend = regime.trend_regime
    ext = regime.extension_state
    sup = levels.supports[0] if levels.supports else None
    res = levels.resistances[0] if levels.resistances else None

    if trend == "uptrend":
        if ext == "stretched_high":
            s1 = (
                f"{name} is in an established uptrend ({setup_label}), though price is stretched "
                "more than 2 ATR above its 20-day average."
            )
        elif ext == "pullback_in_uptrend":
            s1 = (
                f"{name} remains in a constructive uptrend ({setup_label}) with a controlled "
                "pullback toward its 20-day average above rising 50-day support."
            )
        else:
            s1 = f"{name} shows a constructive uptrend ({setup_label}) with aligned moving averages and supportive trend momentum."
    elif trend == "downtrend":
        if any(f.code == "falling_knife" for f in regime.risk_flags):
            s1 = (
                f"{name} is in a strong downtrend ({setup_label}) where oversold readings "
                "reflect persistent selling pressure rather than a confirmed base."
            )
        else:
            s1 = f"{name} remains in a downtrend ({setup_label}) below key moving averages with bearish directional pressure."
    elif trend == "range":
        s1 = f"{name} is range-bound ({setup_label}) with low directional trend strength and flat moving averages."
    else:
        s1 = f"{name} is in a transitional technical phase ({setup_label}) with mixed signals across moving averages and momentum."

    # Second sentence with concrete levels / risk caveat
    level_bits: List[str] = []
    if sup is not None:
        level_bits.append(f"nearest support near ${sup.price:.2f} ({sup.distance_pct:+.1f}%)")
    if res is not None:
        level_bits.append(f"overhead resistance near ${res.price:.2f} ({res.distance_pct:+.1f}%)")

    if level_bits:
        s2 = "Key technical references sit at " + " and ".join(level_bits) + "."
    elif indicators.atr_pct is not None:
        s2 = f"Average daily range (ATR) is {indicators.atr_pct:.1f}% of price."
    else:
        s2 = ""

    return f"{s1} {s2}".strip()


def _compute_confidence(indicators: IndicatorSnapshot) -> float:
    if indicators.bar_count < MIN_BARS_REQUIRED:
        return 0.0

    conf = 45.0 if indicators.bar_count >= LONG_HISTORY_BARS else 28.0
    if indicators.rsi_14 is not None:
        conf += 5.0
    if indicators.atr_14 is not None:
        conf += 5.0
    if indicators.adx.adx is not None:
        conf += 5.0
    if indicators.macd.histogram is not None:
        conf += 5.0
    if indicators.bollinger.middle is not None:
        conf += 5.0
    if indicators.volume.rvol is not None or indicators.volume.obv_slope_pct is not None:
        conf += 10.0
    if indicators.rs_spy is not None and (
        indicators.rs_spy.rs_3m is not None or indicators.rs_spy.rs_1m is not None
    ):
        conf += 12.0
    if indicators.rs_sector is not None and (
        indicators.rs_sector.rs_3m is not None or indicators.rs_sector.rs_1m is not None
    ):
        conf += 8.0
    return round(_clamp(conf, 0.0, 100.0), 1)
