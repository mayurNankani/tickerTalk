"""Legacy weighted technical scoring logic."""

from __future__ import annotations

from typing import Any, Dict

from src.scoring.constants import (
    SHORT_HISTORY_NOTE,
    TECHNICALS_MISSING,
    _format_value,
    missing_component,
)
from src.tools.base import is_finite


def score_technical(technical_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Generate recommendation based on technical analysis using weighted scoring.

    Indicators without a finite value are left out of the score and the coverage count.

    Returns a dict with: 'label', 'summary', 'score' (0-100), 'confidence' (0-100),
    'has_data' (False when nothing could be scored)
    """
    try:
        total_score = 0.0
        max_possible_score = 0.0
        indicators_available = 0
        reasons = []

        # ===== MOMENTUM INDICATORS =====

        # RSI - Weighted by strength of signal
        rsi = technical_data.get("rsi")
        if is_finite(rsi):
            # Calculate distance from extremes (30 and 70)
            if rsi < 30:  # Oversold: 0.8 at 30, rising to 1.0 at 0
                rsi_score = 0.8 + (30 - rsi) / 30 * 0.2
                reasons.append(f"RSI oversold ({_format_value(rsi)})")
            elif rsi < 40:
                rsi_score = 0.6 + (40 - rsi) * 0.02
            elif rsi > 70:  # Overbought
                rsi_score = max(0, 0.3 - (rsi - 70) * 0.02)
                reasons.append(f"RSI overbought ({_format_value(rsi)})")
            elif rsi > 60:
                rsi_score = 0.6 - (rsi - 60) * 0.02
            else:  # Neutral zone 40-60
                rsi_score = 0.5

            total_score += rsi_score * 5.0
            max_possible_score += 5.0
            indicators_available += 1

        # Stochastic - More nuanced crossover analysis
        stoch_k = technical_data.get("stoch_k")
        stoch_d = technical_data.get("stoch_d")
        if is_finite(stoch_k) and is_finite(stoch_d):
            # Level scoring
            if stoch_k < 20 and stoch_d < 20:
                level_score = 1.0
                reasons.append(f"Stochastic oversold (K={_format_value(stoch_k)})")
            elif stoch_k > 80 and stoch_d > 80:
                level_score = 0.0
                reasons.append(f"Stochastic overbought (K={_format_value(stoch_k)})")
            else:
                level_score = 0.5

            # Crossover scoring
            cross_diff = stoch_k - stoch_d
            if cross_diff > 5:  # Strong bullish
                cross_score = 0.8
            elif cross_diff > 0:  # Mild bullish
                cross_score = 0.6
            elif cross_diff > -5:  # Mild bearish
                cross_score = 0.4
            else:  # Strong bearish
                cross_score = 0.2

            stoch_combined = level_score * 0.6 + cross_score * 0.4
            total_score += stoch_combined * 4.0
            max_possible_score += 4.0
            indicators_available += 1

        # MFI (Money Flow Index)
        mfi = technical_data.get("mfi")
        if is_finite(mfi):
            if mfi < 20:
                mfi_score = 1.0
                reasons.append(f"MFI oversold ({_format_value(mfi)})")
            elif mfi < 30:
                mfi_score = 0.7 + (30 - mfi) * 0.03
            elif mfi > 80:
                mfi_score = 0.0
                reasons.append(f"MFI overbought ({_format_value(mfi)})")
            elif mfi > 70:
                mfi_score = 0.3 - (mfi - 70) * 0.03
            else:
                mfi_score = 0.5

            total_score += mfi_score * 4.0
            max_possible_score += 4.0
            indicators_available += 1

        # ===== TREND INDICATORS =====

        # MACD - Histogram strength relative to price, so share price level does not matter
        macd_hist = technical_data.get("macd_hist")
        price = technical_data.get("current_price")
        if is_finite(macd_hist) and is_finite(price) and price > 0:
            strength = min(0.4, abs(macd_hist) / price * 100 * 0.1)
            if macd_hist > 0:
                macd_score = 0.6 + strength
                reasons.append("MACD above its signal line")
            elif macd_hist < 0:
                macd_score = 0.4 - strength
                reasons.append("MACD below its signal line")
            else:
                macd_score = 0.5

            total_score += macd_score * 5.0
            max_possible_score += 5.0
            indicators_available += 1

        # ADX - Trend strength
        adx = technical_data.get("adx")
        adx_pos = technical_data.get("adx_positive")
        adx_neg = technical_data.get("adx_negative")
        if is_finite(adx) and is_finite(adx_pos) and is_finite(adx_neg):
            # Only strong trends matter (ADX > 25)
            if adx > 25:
                trend_strength = min(1.0, (adx - 25) / 25)
                if adx_pos > adx_neg:
                    adx_score = 0.6 + trend_strength * 0.4
                    reasons.append(f"Strong uptrend (ADX={_format_value(adx)})")
                else:
                    adx_score = 0.4 - trend_strength * 0.4
                    reasons.append(f"Strong downtrend (ADX={_format_value(adx)})")
            else:
                adx_score = 0.5  # Weak trend, neutral

            total_score += adx_score * 4.5
            max_possible_score += 4.5
            indicators_available += 1

        # Moving Averages - Position and crossovers
        ma_score = 0.0
        ma_weight = 0.0

        if technical_data.get("above_sma_20") is not None:
            if technical_data["above_sma_20"]:
                ma_score += 0.7 * 2.0
                reasons.append("Price above SMA20")
            else:
                ma_score += 0.3 * 2.0
                reasons.append("Price below SMA20")
            ma_weight += 2.0
            indicators_available += 1

        if technical_data.get("above_sma_50") is not None:
            if technical_data["above_sma_50"]:
                ma_score += 0.75 * 2.5
                reasons.append("Price above SMA50")
            else:
                ma_score += 0.25 * 2.5
                reasons.append("Price below SMA50")
            ma_weight += 2.5
            indicators_available += 1

        # SMA 200 - Long-term trend (important for all timeframes)
        if technical_data.get("above_sma_200") is not None:
            if technical_data["above_sma_200"]:
                ma_score += 0.8 * 3.0  # Strong signal
                reasons.append("Price above SMA200 (long-term uptrend)")
            else:
                ma_score += 0.2 * 3.0
                reasons.append("Price below SMA200 (long-term downtrend)")
            ma_weight += 3.0
            indicators_available += 1

        if technical_data.get("sma_20_cross_50"):
            ma_score += 1.0 * 3.0
            reasons.append("SMA20 crossed above SMA50 on latest bar")
            ma_weight += 3.0

        if technical_data.get("sma_50_cross_200"):
            ma_score += 1.0 * 4.0
            reasons.append("Golden cross: SMA50 crossed above SMA200 on latest bar")
            ma_weight += 4.0

        if ma_weight > 0:
            total_score += ma_score
            max_possible_score += ma_weight

        # ===== VOLATILITY INDICATORS =====

        # Bollinger Bands
        bb_upper = technical_data.get("bb_upper")
        bb_lower = technical_data.get("bb_lower")
        bb_width = technical_data.get("bb_width")
        if all(is_finite(v) for v in (price, bb_upper, bb_lower, bb_width)):
            # Position within bands
            if price < bb_lower:
                bb_position_score = 1.0  # Oversold
                reasons.append("Price below lower Bollinger Band")
            elif price > bb_upper:
                bb_position_score = 0.0  # Overbought
                reasons.append("Price above upper Bollinger Band")
            else:
                # Normalize position within bands
                band_range = bb_upper - bb_lower
                if band_range > 0:
                    position = (price - bb_lower) / band_range
                    bb_position_score = 1.0 - position  # Lower in band = higher score
                else:
                    bb_position_score = 0.5

            # High volatility weakens the signal by pulling it toward neutral
            if bb_width > 0.2:  # High volatility
                volatility_factor = 0.7
            elif bb_width > 0.1:
                volatility_factor = 0.85
            else:
                volatility_factor = 1.0

            adjusted_score = 0.5 + (bb_position_score - 0.5) * volatility_factor
            total_score += adjusted_score * 3.5
            max_possible_score += 3.5
            indicators_available += 1

        # ===== CALCULATE FINAL SCORE =====
        if max_possible_score <= 0:
            return missing_component(TECHNICALS_MISSING)
        normalized_score = (total_score / max_possible_score) * 100

        # Calculate data coverage
        confidence = min(100, (indicators_available / 9) * 100)

        # Map to label - adjusted for more decisive recommendations
        if normalized_score >= 70:
            label = "STRONG BUY"
        elif normalized_score >= 55:
            label = "BUY"
        elif normalized_score >= 45:
            label = "HOLD"
        elif normalized_score >= 30:
            label = "SELL"
        else:
            label = "STRONG SELL"

        # Build summary
        if not reasons:
            reasons.append("No strong technical signals detected.")
        if "above_sma_200" in technical_data and technical_data["above_sma_200"] is None:
            reasons.append(SHORT_HISTORY_NOTE)

        return {
            "label": label,
            "summary": ", ".join(reasons),
            "score": round(normalized_score, 1),
            "confidence": round(confidence, 1),
            "has_data": True,
        }

    except Exception as e:
        print(f"Error in technical recommendation: {e}")
        return missing_component(TECHNICALS_MISSING)
