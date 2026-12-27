"""Symmetric trend, volatility, extension, and market-regime classification + risk flags."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import List, Optional, Tuple, Union

from core.analysis.technical.indicators import BarInput, _ensure_clean_bars, sma, sma_slope_pct
from core.analysis.technical.models import (
    LONG_HISTORY_BARS,
    MIN_BARS_REQUIRED,
    CleanBar,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
    RiskFlag,
)

DateLike = Union[date, datetime, str, None]


def _parse_date(value: DateLike) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def classify_trend_regime(indicators: IndicatorSnapshot) -> str:
    """Symmetrically classify trend into uptrend, downtrend, range, or transition.

    Uses continuous MA alignment (price vs SMA20/50/200, SMA50 vs SMA200, slopes)
    and ADX / directional indicators (+DI / -DI) without any 1-bar crossover spikes.
    """
    close = indicators.close
    sma20 = indicators.sma_20
    sma50 = indicators.sma_50
    sma200 = indicators.sma_200
    slope20 = indicators.sma_20_slope_pct
    slope50 = indicators.sma_50_slope_pct
    slope200 = indicators.sma_200_slope_pct

    if close is None or sma50 is None or sma20 is None:
        return "transition"

    adx_val = indicators.adx.adx
    plus_di = indicators.adx.plus_di
    minus_di = indicators.adx.minus_di

    s20 = slope20 if slope20 is not None else 0.0
    s50 = slope50 if slope50 is not None else 0.0
    s200 = slope200 if slope200 is not None else 0.0

    # Symmetric structural alignment checks (require meaningful MA separation or slope)
    if sma200 is not None and sma200 > 0.0:
        ma_spread_pct = ((sma50 - sma200) / sma200) * 100.0
        flat_primary = abs(s50) < 0.35 and abs(s200) < 0.35 and abs(ma_spread_pct) < 1.5
        bull_structure = (
            not flat_primary
            and close > sma50
            and close > sma200
            and (ma_spread_pct > 0.5 or s50 > 0.35)
            and s200 >= -0.25
        )
        bear_structure = (
            not flat_primary
            and close < sma50
            and close < sma200
            and (ma_spread_pct < -0.5 or s50 < -0.35)
            and s200 <= 0.25
        )
    else:
        ma_spread_pct = ((sma20 - sma50) / sma50) * 100.0 if sma50 > 0.0 else 0.0
        flat_primary = abs(s50) < 0.35 and abs(ma_spread_pct) < 1.5
        bull_structure = (
            not flat_primary
            and close > sma50
            and (ma_spread_pct > 0.5 or s50 > 0.35)
            and s50 >= -0.15
        )
        bear_structure = (
            not flat_primary
            and close < sma50
            and (ma_spread_pct < -0.5 or s50 < -0.35)
            and s50 <= 0.15
        )

    # Flat intermediate/long MAs with bounded excursion -> range-bound
    dist_from_sma50_pct = abs((close - sma50) / sma50 * 100.0) if sma50 > 0.0 else 0.0
    if flat_primary and dist_from_sma50_pct < 8.0:
        return "range"

    # Low ADX with flat intermediate/long moving averages -> range-bound
    low_adx_flat = (
        adx_val is not None
        and adx_val < 20.0
        and abs(s50) < 0.85
        and (sma200 is None or abs(s200) < 0.85)
    )
    if low_adx_flat and dist_from_sma50_pct < 6.0:
        return "range"

    di_supports_bull = (
        plus_di is None
        or minus_di is None
        or plus_di >= minus_di
        or (close > sma20 and s50 > 0.4)
        or (close > sma50 and s50 > 0.5)
    )
    di_supports_bear = (
        plus_di is None
        or minus_di is None
        or minus_di >= plus_di
        or (close < sma20 and s50 < -0.4)
        or (close < sma50 and s50 < -0.5)
    )

    trend_active = adx_val is None or adx_val >= 18.0

    if bull_structure and (trend_active or s50 > 0.8) and di_supports_bull:
        return "uptrend"
    if bear_structure and (trend_active or s50 < -0.8) and di_supports_bear:
        return "downtrend"

    if adx_val is not None and adx_val < 20.0 and abs(s50) < 1.1 and abs(s20) < 1.8:
        return "range"

    return "transition"


def classify_volatility_regime(
    atr_pct: Optional[float],
    vol_percentile: Optional[float],
    vix_level: Optional[float] = None,
) -> str:
    """Classify volatility into low, normal, elevated, or high."""
    if atr_pct is None and vol_percentile is None:
        return "normal"

    atr_p = atr_pct if atr_pct is not None else 0.0
    if (
        (atr_pct is not None and atr_pct >= 4.5)
        or (vol_percentile is not None and vol_percentile >= 85.0 and atr_p >= 2.5)
        or (vix_level is not None and vix_level >= 30.0 and atr_p >= 2.5)
    ):
        return "high"

    if (
        (atr_pct is not None and atr_pct >= 2.8)
        or (vol_percentile is not None and vol_percentile >= 70.0)
        or (vix_level is not None and vix_level >= 24.0)
    ):
        return "elevated"

    if (atr_pct is not None and atr_pct < 1.2) and (
        vol_percentile is None or vol_percentile <= 35.0
    ):
        return "low"

    return "normal"


def classify_extension_state(
    trend_regime: str,
    levels: LevelStructure,
) -> str:
    """Classify ATR-normalized price extension relative to SMA20 and primary trend."""
    ma20 = levels.moving_averages.get("SMA20")
    ma50 = levels.moving_averages.get("SMA50")
    dist_sma20_atr = ma20.distance_atr if ma20 is not None else None
    above_sma50 = ma50.above if ma50 is not None else None

    if dist_sma20_atr is None:
        return "neutral"

    if dist_sma20_atr >= 2.0:
        return "stretched_high"
    if dist_sma20_atr <= -2.0:
        return "extended_low"

    if trend_regime == "uptrend" and above_sma50 is True and -1.5 <= dist_sma20_atr <= 0.35:
        return "pullback_in_uptrend"

    if trend_regime == "downtrend" and above_sma50 is False and -0.35 <= dist_sma20_atr <= 1.5:
        return "bounce_in_downtrend"

    return "neutral"


def classify_market_regime(
    spy_candles: Optional[Sequence[BarInput]] = None,
    vix_candles: Optional[Sequence[BarInput]] = None,
) -> Tuple[str, Optional[float], Optional[bool], Optional[float]]:
    """Classify broad market regime from optional SPY and ^VIX daily histories.

    Returns ``(market_regime, vix_level, spy_above_sma200, spy_sma50_slope_pct)``.
    """
    vix_level: Optional[float] = None
    if vix_candles:
        vix_bars = _ensure_clean_bars(vix_candles)
        if vix_bars:
            vix_level = round(vix_bars[-1].close, 2)

    spy_above_sma200: Optional[bool] = None
    spy_above_sma50: Optional[bool] = None
    spy_sma50_slope: Optional[float] = None

    if spy_candles:
        spy_bars = _ensure_clean_bars(spy_candles)
        if len(spy_bars) >= 50:
            spy_closes = [b.close for b in spy_bars]
            spy_close = spy_closes[-1]
            spy_sma50 = sma(spy_closes, 50)
            spy_sma200 = sma(spy_closes, 200)
            if spy_sma50 is not None:
                spy_above_sma50 = spy_close > spy_sma50
            if spy_sma200 is not None:
                spy_above_sma200 = spy_close > spy_sma200
            raw_slope = sma_slope_pct(spy_closes, 50, lookback=10)
            if raw_slope is not None:
                spy_sma50_slope = round(raw_slope, 2)

    if spy_above_sma200 is None and spy_above_sma50 is None and vix_level is None:
        return ("unknown", None, None, None)

    spy_primary_bull = spy_above_sma200 if spy_above_sma200 is not None else spy_above_sma50
    slope_val = spy_sma50_slope if spy_sma50_slope is not None else 0.0

    if (spy_primary_bull is False and slope_val <= 0.0) or (
        vix_level is not None and vix_level >= 28.0
    ):
        regime = "risk_off"
    elif (
        spy_primary_bull is True
        and slope_val >= 0.0
        and (vix_level is None or vix_level < 20.0)
    ):
        regime = "risk_on"
    else:
        regime = "cautious"

    return (regime, vix_level, spy_above_sma200, spy_sma50_slope)


def build_risk_flags(
    bars: Sequence[CleanBar],
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    *,
    trend_regime: str,
    volatility_regime: str,
    extension_state: str,
    next_earnings_date: DateLike = None,
) -> List[RiskFlag]:
    """Assemble explicit, human-readable risk and context flags."""
    flags: List[RiskFlag] = []

    # 1. Short / insufficient history
    if indicators.bar_count < MIN_BARS_REQUIRED:
        flags.append(
            RiskFlag(
                code="short_history",
                severity="warning",
                label="Insufficient price history",
                detail=(
                    f"Only {indicators.bar_count} valid daily bars available "
                    f"(minimum {MIN_BARS_REQUIRED} required for technical scoring)."
                ),
            )
        )
        return flags

    if indicators.bar_count < LONG_HISTORY_BARS:
        flags.append(
            RiskFlag(
                code="short_history",
                severity="info",
                label="Limited history (<200 bars)",
                detail=(
                    f"{indicators.bar_count} daily bars available; 200-day SMA is unavailable, "
                    "so long-term trend is estimated from shorter moving averages."
                ),
            )
        )

    ma20 = levels.moving_averages.get("SMA20")
    dist_atr = ma20.distance_atr if ma20 is not None else None
    dist_pct = ma20.distance_pct if ma20 is not None else None

    # 2. Extension above / below 20-day MA
    if extension_state == "stretched_high" and dist_atr is not None:
        pct_str = f" (+{dist_pct:.1f}%)" if dist_pct is not None else ""
        flags.append(
            RiskFlag(
                code="extended_above_ma",
                severity="caution",
                label="Extended above 20-day MA",
                detail=(
                    f"Price is +{dist_atr:.1f} ATR{pct_str} above its 20-day SMA, "
                    "raising near-term pullback or consolidation risk."
                ),
            )
        )
    elif extension_state == "extended_low" and dist_atr is not None:
        pct_str = f" ({dist_pct:.1f}%)" if dist_pct is not None else ""
        flags.append(
            RiskFlag(
                code="extended_below_ma",
                severity="caution",
                label="Extended below 20-day MA",
                detail=(
                    f"Price is {dist_atr:.1f} ATR{pct_str} below its 20-day SMA, "
                    "reflecting sharp downside pressure."
                ),
            )
        )

    # 3. High volatility
    if volatility_regime == "high":
        parts = []
        if indicators.atr_pct is not None:
            parts.append(f"ATR is {indicators.atr_pct:.1f}% of price")
        if indicators.vol_percentile is not None:
            parts.append(f"20d volatility is in the {indicators.vol_percentile:.0f}th percentile")
        detail = "; ".join(parts) + "." if parts else "Daily price swings are elevated."
        flags.append(
            RiskFlag(
                code="high_volatility",
                severity="warning",
                label="High volatility",
                detail=f"Wide daily swings increase gap and whipsaw risk ({detail})",
            )
        )

    # 4. Earnings proximity (0..10 calendar days ahead of latest candle date)
    earnings_day = _parse_date(next_earnings_date)
    if earnings_day is not None and bars:
        latest_day = bars[-1].day
        days_until = (earnings_day - latest_day).days
        if 0 <= days_until <= 10:
            day_word = "today" if days_until == 0 else f"in {days_until} calendar day(s)"
            flags.append(
                RiskFlag(
                    code="earnings_soon",
                    severity="warning",
                    label="Earnings approaching",
                    detail=(
                        f"Scheduled earnings ({earnings_day.isoformat()}) is {day_word}; "
                        "price can gap sharply past historical support or resistance."
                    ),
                )
            )

    # 5. Falling knife warning (strong downtrend + oversold oscillators)
    rsi_val = indicators.rsi_14
    pct_b = indicators.bollinger.percent_b
    oversold_osc = (
        (rsi_val is not None and rsi_val <= 35.0)
        or (pct_b is not None and pct_b <= 0.10)
        or extension_state == "extended_low"
    )
    if trend_regime == "downtrend" and oversold_osc:
        rsi_note = f"RSI {rsi_val:.1f}" if rsi_val is not None else "oversold oscillators"
        flags.append(
            RiskFlag(
                code="falling_knife",
                severity="warning",
                label="Falling-knife risk",
                detail=(
                    f"Stock is in an established downtrend with {rsi_note}. "
                    "Oversold readings inside strong downtrends frequently persist; "
                    "attempting to catch a falling knife carries elevated downside risk."
                ),
            )
        )

    # 6. Relative strength vs SPY
    rs_spy = indicators.rs_spy
    if rs_spy is not None:
        rs_ref = rs_spy.rs_3m if rs_spy.rs_3m is not None else rs_spy.rs_1m
        rs_window = "3-month" if rs_spy.rs_3m is not None else "1-month"
        threshold = 5.0 if rs_spy.rs_3m is not None else 4.0
        if rs_ref is not None and rs_ref <= -threshold:
            flags.append(
                RiskFlag(
                    code="weak_relative_strength",
                    severity="caution",
                    label="Lagging the broad market",
                    detail=f"Underperforming SPY by {rs_ref:.1f}% over the trailing {rs_window} window.",
                )
            )
        elif rs_ref is not None and rs_ref >= threshold:
            flags.append(
                RiskFlag(
                    code="strong_relative_strength",
                    severity="info",
                    label="Outperforming the broad market",
                    detail=f"Outperforming SPY by +{rs_ref:.1f}% over the trailing {rs_window} window.",
                )
            )

    # 7. Signal conflict (primary trend vs short-term overextension, weak volume, or momentum divergence)
    conflict_reasons: List[str] = []
    obv_trend = indicators.volume.obv_trend
    ud_ratio = indicators.volume.up_down_volume_ratio
    macd_hist = indicators.macd.histogram
    macd_dir = indicators.macd.histogram_direction

    if trend_regime == "uptrend":
        if extension_state == "stretched_high":
            conflict_reasons.append("short-term extension above 20-day MA")
        if obv_trend == "falling" and (ud_ratio is not None and ud_ratio < 0.85):
            conflict_reasons.append("fading volume accumulation")
        if macd_hist is not None and macd_hist < 0.0 and macd_dir == "falling":
            conflict_reasons.append("negative and weakening MACD momentum")
        if rs_spy is not None and rs_spy.rs_3m is not None and rs_spy.rs_3m <= -5.0:
            conflict_reasons.append("weak relative strength vs SPY")
    elif trend_regime == "downtrend":
        if extension_state == "bounce_in_downtrend":
            conflict_reasons.append("short-term relief bounce inside a broader downtrend")
        if macd_hist is not None and macd_hist > 0.0 and macd_dir == "rising":
            conflict_reasons.append("rising short-term MACD against a bearish primary trend")

    if conflict_reasons:
        flags.append(
            RiskFlag(
                code="signal_conflict",
                severity="caution",
                label="Mixed technical signals",
                detail=(
                    f"Primary {trend_regime} structure contrasts with "
                    + " and ".join(conflict_reasons)
                    + "."
                ),
            )
        )

    return flags


def assess_regime(
    bars: Sequence[CleanBar],
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    *,
    spy_candles: Optional[Sequence[BarInput]] = None,
    vix_candles: Optional[Sequence[BarInput]] = None,
    next_earnings_date: DateLike = None,
) -> RegimeAssessment:
    """Compute complete regime assessment and explicit risk flags."""
    market_regime, vix_level, spy_above_200, spy_slope_50 = classify_market_regime(
        spy_candles=spy_candles,
        vix_candles=vix_candles,
    )
    trend_regime = classify_trend_regime(indicators)
    volatility_regime = classify_volatility_regime(
        indicators.atr_pct,
        indicators.vol_percentile,
        vix_level=vix_level,
    )
    extension_state = classify_extension_state(trend_regime, levels)
    risk_flags = build_risk_flags(
        bars,
        indicators,
        levels,
        trend_regime=trend_regime,
        volatility_regime=volatility_regime,
        extension_state=extension_state,
        next_earnings_date=next_earnings_date,
    )

    return RegimeAssessment(
        trend_regime=trend_regime,
        volatility_regime=volatility_regime,
        extension_state=extension_state,
        market_regime=market_regime,
        vix_level=vix_level,
        spy_above_sma200=spy_above_200,
        spy_sma50_slope_pct=spy_slope_50,
        risk_flags=risk_flags,
    )
