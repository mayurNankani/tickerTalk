"""Weighted continuous fundamental scoring logic."""

from __future__ import annotations

from typing import Any, Dict, Optional

from src.scoring.constants import (
    FUNDAMENTALS_MISSING,
    SECTOR_WEIGHTS,
    _format_value,
    missing_component,
)
from src.tools.base import is_finite


def get_sector_weights(fundamental_data: Dict[str, Any]) -> Dict[str, float]:
    """Get sector-specific weights, defaulting to standard weights."""
    # Could extract sector from fundamental_data if available
    # For now, use default weights
    return SECTOR_WEIGHTS["default"]


def score_fundamental(
    fundamental_data: Dict[str, Any],
    *,
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    Generate recommendation based on fundamental analysis using weighted, continuous scoring.

    Returns a dict with: 'label', 'summary', 'score' (0-100), 'confidence' (0-100),
    'has_data' (False when nothing could be scored)
    """
    try:
        total_score = 0.0
        max_possible_score = 0.0
        reasons = []
        resolved_weights = weights if weights is not None else get_sector_weights(fundamental_data)

        # ===== VALUATION METRICS =====
        valuation_score = 0.0
        valuation_max = 0.0

        # P/E Ratio - Continuous scoring with diminishing returns
        if fundamental_data.get("pe_ratio") and fundamental_data["pe_ratio"] > 0:
            pe = fundamental_data["pe_ratio"]
            # Optimal PE around 15, score decreases as we move away
            if pe < 10:
                pe_score = 0.7  # Cheap, slightly concerning but not terrible
            elif pe < 15:
                pe_score = 1.0  # Sweet spot
            elif pe < 25:
                pe_score = 0.75 - (pe - 15) * 0.015  # Gradually decrease (more generous)
            elif pe < 40:
                pe_score = 0.5 - (pe - 25) * 0.01  # Less harsh penalty
            else:
                pe_score = max(0, 0.35 - (pe - 40) * 0.01)  # More lenient for very high PE

            valuation_score += pe_score * 3.0  # Weight of 3
            valuation_max += 3.0
            if pe_score >= 0.8:
                reasons.append(f"Attractive P/E ({_format_value(pe)})")
            elif pe_score <= 0.3:
                reasons.append(f"High P/E ({_format_value(pe)})")

        # PEG Ratio - Growth-adjusted valuation
        if fundamental_data.get("peg_ratio") and fundamental_data["peg_ratio"] > 0:
            peg = fundamental_data["peg_ratio"]
            if peg < 0.5:
                peg_score = 1.0
            elif peg < 1.0:
                peg_score = 0.95 - (peg - 0.5) * 0.3  # More generous
            elif peg < 2.0:
                peg_score = 0.7 - (peg - 1.0) * 0.25  # More generous
            elif peg < 3.0:
                peg_score = 0.45 - (peg - 2.0) * 0.15  # New tier
            else:
                peg_score = max(0, 0.3 - (peg - 3.0) * 0.1)

            valuation_score += peg_score * 4.0  # Weight of 4 (very important)
            valuation_max += 4.0
            if peg_score >= 0.8:
                reasons.append(f"Excellent PEG ({_format_value(peg)})")

        # Price-to-Book
        if fundamental_data.get("price_to_book") and fundamental_data["price_to_book"] > 0:
            pb = fundamental_data["price_to_book"]
            if pb < 1:
                pb_score = 0.9
            elif pb < 3:
                pb_score = 0.8 - (pb - 1) * 0.15
            elif pb < 5:
                pb_score = 0.5 - (pb - 3) * 0.1
            else:
                pb_score = max(0, 0.3 - (pb - 5) * 0.05)

            valuation_score += pb_score * 2.0
            valuation_max += 2.0
            if pb_score >= 0.8:
                reasons.append(f"Near/below book value (P/B: {_format_value(pb)})")

        # Apply sector weight to valuation
        if valuation_max > 0:
            weighted_valuation = (valuation_score / valuation_max) * 10 * resolved_weights["valuation"]
            total_score += weighted_valuation
            max_possible_score += 10 * resolved_weights["valuation"]

        # ===== GROWTH METRICS =====
        growth_score = 0.0
        growth_max = 0.0

        # Revenue Growth - Continuous scoring
        if fundamental_data.get("revenue_growth") is not None:
            rev_growth = fundamental_data["revenue_growth"]
            rev_pct = rev_growth * 100

            if rev_pct > 30:
                rev_score = 1.0
            elif rev_pct > 20:
                rev_score = 0.85 + (rev_pct - 20) * 0.015
            elif rev_pct > 10:
                rev_score = 0.65 + (rev_pct - 10) * 0.02
            elif rev_pct > 5:
                rev_score = 0.5 + (rev_pct - 5) * 0.03
            elif rev_pct > 0:
                rev_score = 0.4 + rev_pct * 0.02
            else:
                rev_score = max(0, 0.4 + rev_pct * 0.05)  # Penalize negative

            growth_score += rev_score * 4.0
            growth_max += 4.0
            if rev_score >= 0.8:
                reasons.append(f"Strong revenue growth ({_format_value(rev_growth)})")
            elif rev_score <= 0.3:
                reasons.append(f"Declining revenue ({_format_value(rev_growth)})")

        # Earnings Growth
        if fundamental_data.get("earnings_growth") is not None:
            earn_growth = fundamental_data["earnings_growth"]
            earn_pct = earn_growth * 100

            if earn_pct > 30:
                earn_score = 1.0
            elif earn_pct > 20:
                earn_score = 0.85 + (earn_pct - 20) * 0.015
            elif earn_pct > 10:
                earn_score = 0.65 + (earn_pct - 10) * 0.02
            elif earn_pct > 5:
                earn_score = 0.5 + (earn_pct - 5) * 0.03
            elif earn_pct > 0:
                earn_score = 0.4 + earn_pct * 0.02
            else:
                earn_score = max(0, 0.4 + earn_pct * 0.05)

            growth_score += earn_score * 5.0  # Most important growth metric
            growth_max += 5.0
            if earn_score >= 0.8:
                reasons.append(f"High earnings growth ({_format_value(earn_growth)})")
            elif earn_score <= 0.3:
                reasons.append(f"Negative earnings growth ({_format_value(earn_growth)})")

        # Apply sector weight to growth
        if growth_max > 0:
            weighted_growth = (growth_score / growth_max) * 10 * resolved_weights["growth"]
            total_score += weighted_growth
            max_possible_score += 10 * resolved_weights["growth"]

        # ===== FINANCIAL HEALTH METRICS =====
        health_score = 0.0
        health_max = 0.0

        # Debt-to-Equity
        de = fundamental_data.get("debt_to_equity")
        has_de = is_finite(de) and de >= 0
        if has_de:
            if de < 0.3:
                de_score = 1.0
            elif de < 0.5:
                de_score = 0.95
            elif de < 1.0:
                de_score = 0.85 - (de - 0.5) * 0.15  # More generous
            elif de < 1.5:
                de_score = 0.7 - (de - 1.0) * 0.2  # More generous
            elif de < 2.0:
                de_score = 0.6 - (de - 1.5) * 0.15  # More generous
            elif de < 3.0:
                de_score = 0.45 - (de - 2.0) * 0.1  # New tier - less harsh
            else:
                de_score = max(0, 0.35 - (de - 3.0) * 0.1)

            health_score += de_score * 3.5
            health_max += 3.5
            if de_score >= 0.85:
                reasons.append(f"Low debt-to-equity ({de:.2f}x)")
            elif de_score <= 0.4:
                reasons.append(f"High debt-to-equity ({de:.2f}x)")

        # Current Ratio - Liquidity
        if fundamental_data.get("current_ratio"):
            cr = fundamental_data["current_ratio"]
            if cr > 2.5:
                cr_score = 1.0
            elif cr > 2.0:
                cr_score = 0.9
            elif cr > 1.5:
                cr_score = 0.75
            elif cr > 1.2:
                cr_score = 0.6
            elif cr > 1.0:
                cr_score = 0.45
            else:
                cr_score = max(0, 0.3 - (1.0 - cr) * 0.4)

            health_score += cr_score * 2.5
            health_max += 2.5
            if cr_score >= 0.85:
                reasons.append(f"Strong liquidity (CR: {_format_value(cr)})")
            elif cr_score <= 0.4:
                reasons.append(f"Liquidity concerns (CR: {_format_value(cr)})")

        # Quick Ratio (if available)
        if fundamental_data.get("quick_ratio"):
            qr = fundamental_data["quick_ratio"]
            if qr > 1.5:
                qr_score = 1.0
            elif qr > 1.0:
                qr_score = 0.8 + (qr - 1.0) * 0.4
            elif qr > 0.8:
                qr_score = 0.6 + (qr - 0.8) * 1.0
            else:
                qr_score = qr * 0.75

            health_score += qr_score * 2.0
            health_max += 2.0

        # Apply sector weight
        if health_max > 0:
            weighted_health = (health_score / health_max) * 10 * resolved_weights["health"]
            total_score += weighted_health
            max_possible_score += 10 * resolved_weights["health"]

        # ===== PROFITABILITY METRICS =====
        profit_score = 0.0
        profit_max = 0.0

        # Profit Margins
        if fundamental_data.get("profit_margins") is not None:
            pm = fundamental_data["profit_margins"]
            pm_pct = pm * 100

            if pm_pct > 25:
                pm_score = 1.0
            elif pm_pct > 20:
                pm_score = 0.9 + (pm_pct - 20) * 0.02
            elif pm_pct > 15:
                pm_score = 0.75 + (pm_pct - 15) * 0.03
            elif pm_pct > 10:
                pm_score = 0.6 + (pm_pct - 10) * 0.03
            elif pm_pct > 5:
                pm_score = 0.45 + (pm_pct - 5) * 0.03
            elif pm_pct > 0:
                pm_score = 0.3 + pm_pct * 0.03
            else:
                pm_score = max(0, 0.3 + pm_pct * 0.1)

            profit_score += pm_score * 4.0
            profit_max += 4.0
            if pm_score >= 0.85:
                reasons.append(f"Excellent margins ({_format_value(pm)})")
            elif pm_score <= 0.3:
                reasons.append(f"Low/negative margins ({_format_value(pm)})")

        # Return on Equity
        if fundamental_data.get("return_on_equity") is not None:
            roe = fundamental_data["return_on_equity"]
            roe_pct = roe * 100

            if roe_pct > 25:
                roe_score = 1.0
            elif roe_pct > 20:
                roe_score = 0.9 + (roe_pct - 20) * 0.02
            elif roe_pct > 15:
                roe_score = 0.75 + (roe_pct - 15) * 0.03
            elif roe_pct > 10:
                roe_score = 0.6 + (roe_pct - 10) * 0.03
            elif roe_pct > 5:
                roe_score = 0.45 + (roe_pct - 5) * 0.03
            elif roe_pct > 0:
                roe_score = 0.3 + roe_pct * 0.03
            else:
                roe_score = max(0, 0.3 + roe_pct * 0.05)

            profit_score += roe_score * 4.5
            profit_max += 4.5
            if roe_score >= 0.85:
                reasons.append(f"High ROE ({_format_value(roe)})")
            elif roe_score <= 0.3:
                reasons.append(f"Poor ROE ({_format_value(roe)})")

        # Operating Margins (if available)
        if fundamental_data.get("operating_margins"):
            om = fundamental_data["operating_margins"]
            om_pct = om * 100

            if om_pct > 20:
                om_score = 1.0
            elif om_pct > 15:
                om_score = 0.85 + (om_pct - 15) * 0.03
            elif om_pct > 10:
                om_score = 0.65 + (om_pct - 10) * 0.04
            elif om_pct > 5:
                om_score = 0.45 + (om_pct - 5) * 0.04
            else:
                om_score = max(0, 0.45 + om_pct * 0.05)

            profit_score += om_score * 2.5
            profit_max += 2.5

        # Apply sector weight
        if profit_max > 0:
            weighted_profit = (profit_score / profit_max) * 10 * resolved_weights["profitability"]
            total_score += weighted_profit
            max_possible_score += 10 * resolved_weights["profitability"]

        # ===== CALCULATE FINAL SCORE AND CONFIDENCE =====
        if max_possible_score > 0:
            normalized_score = (total_score / max_possible_score) * 100
        else:
            normalized_score = 50  # Neutral if no data

        # Calculate confidence based on data availability
        metrics_available = sum([
            1 if fundamental_data.get("pe_ratio") else 0,
            1 if fundamental_data.get("peg_ratio") else 0,
            1 if fundamental_data.get("revenue_growth") is not None else 0,
            1 if fundamental_data.get("earnings_growth") is not None else 0,
            1 if has_de else 0,
            1 if fundamental_data.get("current_ratio") else 0,
            1 if fundamental_data.get("profit_margins") is not None else 0,
            1 if fundamental_data.get("return_on_equity") is not None else 0,
        ])
        confidence = min(100, (metrics_available / 8) * 100)

        # Map normalized score to label - adjusted for more decisive recommendations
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
        if max_possible_score <= 0:
            return missing_component(FUNDAMENTALS_MISSING)
        if reasons:
            summary = ", ".join(reasons)
        else:
            summary = "No strong fundamental signals detected."

        return {
            "label": label,
            "summary": summary,
            "score": round(normalized_score, 1),
            "confidence": round(confidence, 1),
            "has_data": True,
        }

    except Exception as e:
        print(f"Error in fundamental recommendation: {e}")
        return missing_component(FUNDAMENTALS_MISSING)
