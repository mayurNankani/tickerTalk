"""Horizon-specific daily technical scorers (short 1W, medium 3M, long 6-12M).

Pure Python — stdlib + ``core.*`` only.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

from core.analysis.technical.models import (
    HorizonTechnical,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
)

_SQRT_5 = math.sqrt(5.0)
_SQRT_20 = math.sqrt(20.0)


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _lerp(x: float, x_lo: float, x_hi: float, s_lo: float = 0.0, s_hi: float = 100.0) -> float:
    """Linearly map ``x`` from ``[x_lo, x_hi]`` to ``[s_lo, s_hi]`` with clamping."""
    if x_hi == x_lo:
        return (s_lo + s_hi) * 0.5
    t = (x - x_lo) / (x_hi - x_lo)
    t = max(0.0, min(1.0, t))
    return s_lo + t * (s_hi - s_lo)


def _weighted_avg(parts: Sequence[Tuple[float, float]]) -> float:
    total_w = sum(w for _, w in parts if w > 0.0)
    if total_w <= 0.0:
        return 50.0
    return sum(s * w for s, w in parts if w > 0.0) / total_w


def score_to_label(score: float, *, has_data: bool = True) -> str:
    """Map a 0-100 technical score to a consistent rating label."""
    if not has_data:
        return "N/A"
    if score >= 75.0:
        return "STRONG BUY"
    if score >= 60.0:
        return "BUY"
    if score >= 40.0:
        return "HOLD"
    if score >= 25.0:
        return "SELL"
    return "STRONG SELL"


def _sr_room_score(levels: LevelStructure, trend_regime: str) -> Optional[float]:
    """Score available room to nearest resistance vs cushion to nearest support."""
    d_sup = abs(levels.supports[0].distance_pct) if levels.supports else None
    d_res = abs(levels.resistances[0].distance_pct) if levels.resistances else None

    if d_sup is not None and d_res is not None:
        total = d_sup + d_res
        if total <= 0.0:
            return 50.0
        room_ratio = d_res / total  # 1.0 = sitting on support; 0.0 = pressed against resistance
        return _lerp(room_ratio, 0.15, 0.85, 15.0, 85.0)

    if d_res is None and d_sup is not None:
        # At/above all recent resistance (new highs)
        if trend_regime == "uptrend":
            return 78.0
        if trend_regime == "range":
            return 25.0
        return 62.0

    if d_sup is None and d_res is not None:
        # At/below all recent support (new lows)
        if trend_regime == "downtrend":
            return 18.0
        if trend_regime == "range":
            return 75.0
        return 32.0

    return None


def _volume_confirmation_score(
    indicators: IndicatorSnapshot, *, include_rvol_dir: bool = True
) -> Optional[float]:
    """Symmetric volume confirmation score (0-100) from OBV, up/down ratio, and RVOL."""
    vol = indicators.volume
    parts: List[Tuple[float, float]] = []

    if vol.obv_slope_pct is not None:
        parts.append((_lerp(vol.obv_slope_pct, -30.0, 30.0, 15.0, 85.0), 0.50))

    if vol.up_down_volume_ratio is not None and vol.up_down_volume_ratio > 0.0:
        log_ratio = math.log(max(vol.up_down_volume_ratio, 0.1))
        parts.append((_lerp(log_ratio, -0.9, 0.9, 15.0, 85.0), 0.50))

    if not parts:
        return None

    score = _weighted_avg(parts)

    if include_rvol_dir and vol.rvol is not None and vol.rvol >= 1.3:
        dir_ret = (
            indicators.return_5d_pct
            if indicators.return_5d_pct is not None
            else indicators.price_change_1d_pct
        )
        if dir_ret is not None:
            if dir_ret > 0.5:
                score = _clamp(score + 7.0)
            elif dir_ret < -0.5:
                score = _clamp(score - 7.0)

    return score


def _score_short_horizon(
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
) -> HorizonTechnical:
    """Short-term (1W) technical score: momentum, extension/pullback, volume, 1M RS, S&R."""
    trend = regime.trend_regime
    ext = regime.extension_state
    drivers: List[str] = []
    parts: List[Tuple[float, float]] = []

    adx_val = indicators.adx.adx
    plus_di = indicators.adx.plus_di
    minus_di = indicators.adx.minus_di

    # 1. Regime / trend context anchor (symmetric)
    trend_w = 0.10 if trend == "range" else 0.25
    if trend == "uptrend":
        strong_dir = adx_val is not None and adx_val >= 25.0 and (plus_di or 0.0) > (minus_di or 0.0)
        parts.append((78.0 if strong_dir else 72.0, trend_w))
    elif trend == "downtrend":
        strong_dir = adx_val is not None and adx_val >= 25.0 and (minus_di or 0.0) > (plus_di or 0.0)
        parts.append((22.0 if strong_dir else 28.0, trend_w))
    elif trend == "range":
        parts.append((50.0, trend_w))
    else:
        ma20 = levels.moving_averages.get("SMA20")
        dist20 = ma20.distance_atr if ma20 is not None else None
        trans_s = _lerp(dist20, -1.5, 1.5, 35.0, 65.0) if dist20 is not None else 50.0
        parts.append((trans_s, trend_w))

    # 2. 5-20d Momentum, MACD & Regime-Conditioned RSI
    mom_parts: List[Tuple[float, float]] = []
    atr_p = indicators.atr_pct if (indicators.atr_pct and indicators.atr_pct > 0.0) else 2.0

    if indicators.return_5d_pct is not None:
        z5 = indicators.return_5d_pct / (atr_p * _SQRT_5)
        if trend == "range":
            # In choppy range, sharp 5d swings mean-revert
            mom_parts.append((_lerp(z5, -1.8, 1.8, 75.0, 25.0), 0.30))
        else:
            mom_parts.append((_lerp(z5, -2.0, 2.0, 15.0, 85.0), 0.30))

    if indicators.return_20d_pct is not None:
        z20 = indicators.return_20d_pct / (atr_p * _SQRT_20)
        if trend == "range":
            mom_parts.append((_lerp(z20, -2.0, 2.0, 70.0, 30.0), 0.25))
        else:
            mom_parts.append((_lerp(z20, -2.2, 2.2, 12.0, 88.0), 0.25))

    macd_hist = indicators.macd.histogram
    macd_dir = indicators.macd.histogram_direction
    if macd_hist is not None:
        if macd_hist > 0.0:
            macd_s = 80.0 if macd_dir == "rising" else 62.0
        elif macd_hist < 0.0:
            macd_s = 20.0 if macd_dir == "falling" else 38.0
        else:
            macd_s = 50.0
        mom_parts.append((macd_s, 0.20))

    rsi_val = indicators.rsi_14
    if rsi_val is not None:
        if trend == "uptrend":
            # Healthy momentum in uptrend: RSI 55-75 is bullish; >82 only mildly moderates
            if rsi_val <= 55.0:
                rsi_s = _lerp(rsi_val, 35.0, 55.0, 52.0, 72.0)
            elif rsi_val <= 78.0:
                rsi_s = _lerp(rsi_val, 55.0, 78.0, 72.0, 82.0)
            else:
                rsi_s = _lerp(rsi_val, 78.0, 92.0, 82.0, 68.0)
        elif trend == "downtrend":
            # Never rescue a falling knife on oversold RSI
            if rsi_val <= 35.0:
                rsi_s = _lerp(rsi_val, 15.0, 35.0, 14.0, 24.0)
            elif rsi_val <= 55.0:
                rsi_s = _lerp(rsi_val, 35.0, 55.0, 24.0, 40.0)
            else:
                rsi_s = _lerp(rsi_val, 55.0, 75.0, 40.0, 52.0)
        elif trend == "range":
            rsi_s = _lerp(rsi_val, 30.0, 70.0, 80.0, 20.0)
        else:
            rsi_s = _lerp(rsi_val, 25.0, 75.0, 25.0, 75.0)
        mom_parts.append((rsi_s, 0.25))

    if mom_parts:
        mom_w = 0.15 if trend == "range" else 0.25
        parts.append((_weighted_avg(mom_parts), mom_w))

    # 3. ATR-normalized extension / pullback timing
    ma20 = levels.moving_averages.get("SMA20")
    dist_atr = ma20.distance_atr if ma20 is not None else None
    if dist_atr is not None:
        ext_w = 0.25 if trend == "range" else 0.20
        if trend == "uptrend":
            if -0.8 <= dist_atr <= 0.35:
                ext_s = 82.0  # Constructive pullback near SMA20
            elif 0.35 < dist_atr <= 1.2:
                ext_s = 78.0  # Clean trend progression
            elif 1.2 < dist_atr <= 2.0:
                ext_s = _lerp(dist_atr, 1.2, 2.0, 78.0, 66.0)
            elif dist_atr > 2.0:
                # Mildly moderated when >2 ATR stretched; stays constructive (>= 56)
                ext_s = _lerp(dist_atr, 2.0, 4.0, 66.0, 56.0)
            else:
                ext_s = _lerp(dist_atr, -2.5, -0.8, 52.0, 80.0)
        elif trend == "downtrend":
            if dist_atr <= -1.2:
                ext_s = _lerp(dist_atr, -3.5, -1.2, 14.0, 20.0)
            elif dist_atr <= 0.8:
                ext_s = _lerp(dist_atr, -1.2, 0.8, 20.0, 30.0)
            else:
                ext_s = _lerp(dist_atr, 0.8, 2.5, 30.0, 42.0)
        elif trend == "range":
            ext_s = _lerp(dist_atr, -1.5, 1.5, 82.0, 18.0)
        else:
            ext_s = _lerp(dist_atr, -1.8, 1.8, 30.0, 70.0)
        parts.append((ext_s, ext_w))

    # 4. Volume confirmation
    vol_s = _volume_confirmation_score(indicators, include_rvol_dir=True)
    if vol_s is not None:
        parts.append((vol_s, 0.15))

    # 5. 1M Relative strength vs SPY
    if indicators.rs_spy is not None and indicators.rs_spy.rs_1m is not None:
        rs1_s = _lerp(indicators.rs_spy.rs_1m, -8.0, 8.0, 15.0, 85.0)
        parts.append((rs1_s, 0.10))

    # 6. Support / Resistance proximity (heavy weight in range-bound markets)
    sr_s = _sr_room_score(levels, trend)
    if sr_s is not None:
        sr_w = 0.35 if trend == "range" else 0.10
        parts.append((sr_s, sr_w))

    score = _clamp(_weighted_avg(parts))

    # Mildly moderate short-term score when >2 ATR stretched above SMA20 in an uptrend
    # (keeps setup constructive without letting parabolic 5d spikes outscore healthy trends)
    if trend == "uptrend" and ext == "stretched_high" and dist_atr is not None and dist_atr > 2.0:
        excess = min(dist_atr - 2.0, 2.5)
        moderation = excess * 4.5  # up to ~11 pts moderation, never pulled below constructive zone
        score = max(60.0, score - moderation) if score > 60.0 else score

    # 7. Earnings-proximity caution (event gap risk pulls short-term conviction toward neutral)
    has_earnings_soon = any(f.code == "earnings_soon" for f in regime.risk_flags)
    if has_earnings_soon:
        score = 50.0 + (score - 50.0) * 0.80
        drivers.append("Upcoming earnings within 10 days adds gap risk")

    # Build short-term drivers
    if dist_atr is not None:
        if ext == "stretched_high":
            drivers.append(f"Extended +{dist_atr:.1f} ATR above 20-day SMA (pullback risk)")
        elif ext == "pullback_in_uptrend":
            drivers.append(f"Constructive pullback near 20-day SMA ({dist_atr:+.1f} ATR)")
        elif ext == "extended_low" and trend == "downtrend":
            drivers.append(f"Stretched {dist_atr:.1f} ATR below 20-day SMA in downtrend")
        elif ext == "bounce_in_downtrend":
            drivers.append(f"Relief bounce toward 20-day SMA ({dist_atr:+.1f} ATR) inside downtrend")
        else:
            side = "above" if dist_atr >= 0 else "below"
            drivers.append(f"Trading {abs(dist_atr):.1f} ATR {side} 20-day SMA")

    if rsi_val is not None:
        if trend == "downtrend" and rsi_val <= 35.0:
            drivers.append(f"RSI {rsi_val:.1f} oversold inside downtrend (falling-knife risk)")
        elif trend == "uptrend" and 55.0 <= rsi_val <= 78.0:
            drivers.append(f"RSI {rsi_val:.1f} reflects steady upward momentum")
        else:
            drivers.append(f"14-day RSI at {rsi_val:.1f}")

    if indicators.volume.rvol is not None and indicators.volume.up_down_volume_ratio is not None:
        ud = indicators.volume.up_down_volume_ratio
        if ud >= 1.3:
            drivers.append(f"Buying volume dominates (up/down ratio {ud:.2f}x)")
        elif ud <= 0.75:
            drivers.append(f"Selling volume dominates (up/down ratio {ud:.2f}x)")

    if levels.supports and levels.resistances:
        s0 = levels.supports[0]
        r0 = levels.resistances[0]
        drivers.append(
            f"Support {abs(s0.distance_pct):.1f}% below (${s0.price:.2f}); "
            f"resistance {r0.distance_pct:.1f}% above (${r0.price:.2f})"
        )
    elif levels.supports and not levels.resistances:
        s0 = levels.supports[0]
        drivers.append(f"At period highs with nearest support {abs(s0.distance_pct):.1f}% below (${s0.price:.2f})")
    elif levels.resistances and not levels.supports:
        r0 = levels.resistances[0]
        drivers.append(f"At period lows with nearest resistance {r0.distance_pct:.1f}% above (${r0.price:.2f})")

    if indicators.rs_spy is not None and indicators.rs_spy.rs_1m is not None:
        rs1 = indicators.rs_spy.rs_1m
        verb = "outperforming" if rs1 >= 0 else "trailing"
        drivers.append(f"1M relative strength {verb} SPY ({rs1:+.1f}%)")

    score_r = round(score, 2)
    label = score_to_label(score_r)
    summary = "; ".join(drivers[:3]) if drivers else "Balanced near-term momentum setup."
    return HorizonTechnical(
        horizon="short",
        score=score_r,
        label=label,
        summary=summary,
        drivers=drivers[:4],
    )


def _score_medium_horizon(
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
) -> HorizonTechnical:
    """Medium-term (3M) technical score: SMA20/50 structure, ADX, 3M RS, OBV, regime."""
    trend = regime.trend_regime
    ext = regime.extension_state
    drivers: List[str] = []
    parts: List[Tuple[float, float]] = []

    # 1. Symmetric SMA20 / SMA50 alignment & slopes (weight 0.35)
    ma_parts: List[Tuple[float, float]] = []
    ma50 = levels.moving_averages.get("SMA50")
    if ma50 is not None and ma50.distance_atr is not None:
        ma_parts.append((_lerp(ma50.distance_atr, -3.0, 3.0, 10.0, 90.0), 0.35))
    elif ma50 is not None and ma50.distance_pct is not None:
        ma_parts.append((_lerp(ma50.distance_pct, -10.0, 10.0, 10.0, 90.0), 0.35))

    if indicators.sma_20 is not None and indicators.sma_50 is not None and indicators.sma_50 > 0.0:
        spread_pct = ((indicators.sma_20 - indicators.sma_50) / indicators.sma_50) * 100.0
        ma_parts.append((_lerp(spread_pct, -6.0, 6.0, 10.0, 90.0), 0.25))

    if indicators.sma_50_slope_pct is not None:
        ma_parts.append((_lerp(indicators.sma_50_slope_pct, -2.5, 2.5, 10.0, 90.0), 0.25))

    if indicators.sma_20_slope_pct is not None:
        ma_parts.append((_lerp(indicators.sma_20_slope_pct, -3.5, 3.5, 15.0, 85.0), 0.15))

    if ma_parts:
        ma_score = _weighted_avg(ma_parts)
        if trend == "range":
            # In a range-bound market, mild excursions around flat MAs should not
            # read as a medium-term directional trend.
            ma_score = 50.0 + (ma_score - 50.0) * 0.30
        parts.append((ma_score, 0.35))

    # 2. ADX directional trend (symmetric, continuous) (weight 0.20)
    adx_val = indicators.adx.adx
    plus_di = indicators.adx.plus_di
    minus_di = indicators.adx.minus_di
    if adx_val is not None and plus_di is not None and minus_di is not None:
        di_sum = plus_di + minus_di
        di_diff = ((plus_di - minus_di) / di_sum) if di_sum > 0.0 else 0.0
        strength = min(adx_val / 28.0, 1.0)
        adx_score = _clamp(50.0 + 45.0 * di_diff * strength, 5.0, 95.0)
        parts.append((adx_score, 0.20))

    # 3. 3M Relative Strength vs SPY & sector ETF (weight 0.20)
    rs_parts: List[Tuple[float, float]] = []
    if indicators.rs_spy is not None and indicators.rs_spy.rs_3m is not None:
        s_spy = _lerp(indicators.rs_spy.rs_3m, -12.0, 12.0, 10.0, 90.0)
        if indicators.rs_spy.rs_ratio_above_sma50 is True:
            s_spy = _clamp(s_spy + 5.0)
        elif indicators.rs_spy.rs_ratio_above_sma50 is False:
            s_spy = _clamp(s_spy - 5.0)
        rs_parts.append((s_spy, 0.60))

    if indicators.rs_sector is not None and indicators.rs_sector.rs_3m is not None:
        s_sec = _lerp(indicators.rs_sector.rs_3m, -10.0, 10.0, 15.0, 85.0)
        rs_parts.append((s_sec, 0.40))

    if rs_parts:
        parts.append((_weighted_avg(rs_parts), 0.20))

    # 4. Volume accumulation (OBV & up/down volume) (weight 0.15)
    vol_s = _volume_confirmation_score(indicators, include_rvol_dir=False)
    if vol_s is not None:
        parts.append((vol_s, 0.15))

    # 5. Regime & pullback quality (weight 0.10, larger range weight for S&R)
    if trend == "uptrend":
        if ext == "pullback_in_uptrend":
            reg_s = 82.0
        elif ext == "stretched_high":
            reg_s = 70.0
        else:
            reg_s = 78.0
        parts.append((reg_s, 0.10))
    elif trend == "downtrend":
        if ext == "extended_low":
            reg_s = 14.0
        elif ext == "bounce_in_downtrend":
            reg_s = 24.0
        else:
            reg_s = 20.0
        parts.append((reg_s, 0.10))
    elif trend == "range":
        sr_s = _sr_room_score(levels, trend)
        reg_s = 50.0 + ((sr_s - 50.0) * 0.50) if sr_s is not None else 50.0
        parts.append((reg_s, 0.20))
    else:
        parts.append((50.0, 0.10))

    score = round(_clamp(_weighted_avg(parts)), 2)

    # Drivers
    if ma50 is not None and ma50.value is not None and ma50.distance_pct is not None:
        side = "above" if ma50.above else "below"
        slope_word = ""
        if ma50.slope_pct is not None:
            if ma50.slope_pct > 0.3:
                slope_word = "rising "
            elif ma50.slope_pct < -0.3:
                slope_word = "falling "
        drivers.append(
            f"Price is {abs(ma50.distance_pct):.1f}% {side} {slope_word}50-day SMA (${ma50.value:.2f})"
        )

    if adx_val is not None and plus_di is not None and minus_di is not None:
        if adx_val >= 25.0:
            bias = "bullish (+DI > -DI)" if plus_di >= minus_di else "bearish (-DI > +DI)"
            drivers.append(f"Strong trend strength (ADX {adx_val:.1f}, {bias})")
        elif adx_val < 20.0:
            drivers.append(f"Weak directional trend (ADX {adx_val:.1f}, range-bound)")

    if indicators.rs_spy is not None and indicators.rs_spy.rs_3m is not None:
        rs3 = indicators.rs_spy.rs_3m
        verb = "outperforming" if rs3 >= 0 else "lagging"
        drivers.append(f"3M relative strength {verb} SPY ({rs3:+.1f}%)")

    if indicators.rs_sector is not None and indicators.rs_sector.rs_3m is not None:
        sec_sym = indicators.rs_sector.benchmark
        rs3s = indicators.rs_sector.rs_3m
        verb = "ahead of" if rs3s >= 0 else "behind"
        drivers.append(f"3M performance {verb} sector ETF {sec_sym} ({rs3s:+.1f}%)")

    if indicators.volume.obv_trend in ("rising", "falling"):
        acc = "accumulation" if indicators.volume.obv_trend == "rising" else "distribution"
        drivers.append(f"20-day OBV points to volume {acc}")

    label = score_to_label(score)
    summary = "; ".join(drivers[:3]) if drivers else "Mixed medium-term trend structure."
    return HorizonTechnical(
        horizon="medium",
        score=score,
        label=label,
        summary=summary,
        drivers=drivers[:4],
    )


def _score_long_horizon(
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
) -> HorizonTechnical:
    """Long-term (6-12M) technical score: SMA200 structure, 6M/12-1M RS, 52w position, vol."""
    trend = regime.trend_regime
    vol_reg = regime.volatility_regime
    drivers: List[str] = []
    parts: List[Tuple[float, float]] = []

    ma200 = levels.moving_averages.get("SMA200")
    ma50 = levels.moving_averages.get("SMA50")

    # 1. Primary structural trend (symmetric, no 1-bar crossover spikes) (weight 0.40)
    struct_parts: List[Tuple[float, float]] = []
    if ma200 is not None and ma200.value is not None and ma200.distance_pct is not None:
        struct_parts.append((_lerp(ma200.distance_pct, -15.0, 15.0, 10.0, 90.0), 0.40))
        if indicators.sma_200_slope_pct is not None:
            struct_parts.append((_lerp(indicators.sma_200_slope_pct, -2.5, 2.5, 10.0, 90.0), 0.30))
        if indicators.sma_50 is not None and indicators.sma_200 is not None and indicators.sma_200 > 0.0:
            spread = ((indicators.sma_50 - indicators.sma_200) / indicators.sma_200) * 100.0
            struct_parts.append((_lerp(spread, -10.0, 10.0, 10.0, 90.0), 0.30))
    elif ma50 is not None and ma50.value is not None and ma50.distance_pct is not None:
        # 50-199 bar history: fallback cleanly without biasing scores
        struct_parts.append((_lerp(ma50.distance_pct, -10.0, 10.0, 15.0, 85.0), 0.55))
        if indicators.sma_50_slope_pct is not None:
            struct_parts.append((_lerp(indicators.sma_50_slope_pct, -2.5, 2.5, 15.0, 85.0), 0.45))

    if struct_parts:
        parts.append((_weighted_avg(struct_parts), 0.40))

    # 2. 6M & 12-1M Relative Strength vs SPY & sector (weight 0.25)
    rs_parts: List[Tuple[float, float]] = []
    if indicators.rs_spy is not None:
        if indicators.rs_spy.rs_6m is not None:
            rs_parts.append((_lerp(indicators.rs_spy.rs_6m, -20.0, 20.0, 10.0, 90.0), 0.50))
        if indicators.rs_spy.rs_12_1m is not None:
            rs_parts.append((_lerp(indicators.rs_spy.rs_12_1m, -30.0, 30.0, 10.0, 90.0), 0.35))
        if indicators.rs_spy.rs_ratio_above_sma50 is not None and not rs_parts:
            rs_parts.append((65.0 if indicators.rs_spy.rs_ratio_above_sma50 else 35.0, 0.30))

    if indicators.rs_sector is not None and indicators.rs_sector.rs_6m is not None:
        rs_parts.append((_lerp(indicators.rs_sector.rs_6m, -15.0, 15.0, 15.0, 85.0), 0.25))

    if rs_parts:
        parts.append((_weighted_avg(rs_parts), 0.25))

    # 3. 52-week range position & drawdown from 52w high (weight 0.25)
    range_parts: List[Tuple[float, float]] = []
    if levels.range_52w_position is not None:
        range_parts.append((_lerp(levels.range_52w_position, 5.0, 95.0, 10.0, 90.0), 0.55))
    if levels.pct_from_52w_high is not None:
        range_parts.append((_lerp(levels.pct_from_52w_high, -35.0, -2.0, 10.0, 90.0), 0.45))
    if range_parts:
        parts.append((_weighted_avg(range_parts), 0.25))

    # 4. Volatility stability conditioned on trend (weight 0.10)
    if trend == "uptrend":
        vol_stab = {"low": 78.0, "normal": 74.0, "elevated": 60.0, "high": 46.0}.get(vol_reg, 70.0)
    elif trend == "downtrend":
        vol_stab = {"low": 26.0, "normal": 22.0, "elevated": 18.0, "high": 12.0}.get(vol_reg, 20.0)
    else:
        vol_stab = {"low": 54.0, "normal": 50.0, "elevated": 46.0, "high": 40.0}.get(vol_reg, 50.0)
    parts.append((vol_stab, 0.10))

    score = round(_clamp(_weighted_avg(parts)), 2)

    # Drivers
    if ma200 is not None and ma200.value is not None and ma200.distance_pct is not None:
        side = "above" if ma200.above else "below"
        slope_word = ""
        if ma200.slope_pct is not None:
            if ma200.slope_pct > 0.2:
                slope_word = "rising "
            elif ma200.slope_pct < -0.2:
                slope_word = "falling "
        drivers.append(
            f"Trading {abs(ma200.distance_pct):.1f}% {side} {slope_word}200-day SMA (${ma200.value:.2f})"
        )
        if indicators.sma_50 is not None and indicators.sma_200 is not None:
            if indicators.sma_50 > indicators.sma_200:
                drivers.append("50-day SMA sits above 200-day SMA (bullish primary alignment)")
            elif indicators.sma_50 < indicators.sma_200:
                drivers.append("50-day SMA sits below 200-day SMA (bearish primary alignment)")
    else:
        drivers.append(
            f"200-day SMA unavailable ({indicators.bar_count} bars); inferred from 50-day trend"
        )

    if levels.pct_from_52w_high is not None and levels.range_52w_position is not None:
        drivers.append(
            f"{abs(levels.pct_from_52w_high):.1f}% below period high "
            f"({levels.range_52w_position:.0f}% of 52-week range)"
        )

    if indicators.rs_spy is not None and indicators.rs_spy.rs_6m is not None:
        rs6 = indicators.rs_spy.rs_6m
        verb = "outperforming" if rs6 >= 0 else "lagging"
        drivers.append(f"6M relative strength {verb} SPY ({rs6:+.1f}%)")

    if indicators.rs_spy is not None and indicators.rs_spy.rs_12_1m is not None:
        rs12 = indicators.rs_spy.rs_12_1m
        drivers.append(f"12-1M momentum vs SPY: {rs12:+.1f}%")

    label = score_to_label(score)
    summary = "; ".join(drivers[:3]) if drivers else "Balanced long-term primary trend."
    return HorizonTechnical(
        horizon="long",
        score=score,
        label=label,
        summary=summary,
        drivers=drivers[:4],
    )
