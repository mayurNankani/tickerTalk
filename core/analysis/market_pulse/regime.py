"""4-pillar US market regime posture synthesis.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import List, Optional

from core.analysis.market_pulse.session import _finite
from core.analysis.market_pulse.volume import EARLY_SESSION_CAVEAT
from core.analysis.technical.indicators import BarInput
from core.analysis.technical.regime import classify_market_regime
from core.models.market_pulse import (
    CompositeVolumeSummary,
    IndexQuoteSnapshot,
    MarketRegimePosture,
    SectorBreadthSnapshot,
    VolatilityRatesSnapshot,
)


def synthesize_market_regime_posture(
    *,
    spy_candles: Optional[Sequence[BarInput]] = None,
    vix_candles: Optional[Sequence[BarInput]] = None,
    indices: Sequence[IndexQuoteSnapshot] = (),
    volume: Optional[CompositeVolumeSummary] = None,
    volatility_rates: Optional[VolatilityRatesSnapshot] = None,
    sector_breadth: Optional[SectorBreadthSnapshot] = None,
) -> MarketRegimePosture:
    """Synthesize a 4-pillar US market regime posture reusing ``classify_market_regime``."""
    base_regime, regime_vix, spy_above_200, spy_slope_50 = classify_market_regime(
        spy_candles=spy_candles,
        vix_candles=vix_candles,
    )

    supporting: List[str] = []
    cautionary: List[str] = []

    # --- Pillar 1: Primary Trend & Extension (0..100) ---
    trend_score: Optional[float] = None
    components = volume.components if volume else []
    by_etf = {c.symbol: c for c in components}
    spy_comp = by_etf.get("SPY")

    if base_regime != "unknown" or any(c.above_sma50 is not None for c in components):
        score = 50.0
        if base_regime == "risk_on":
            score += 18.0
        elif base_regime == "risk_off":
            score -= 22.0

        above_200_count = sum(1 for c in components if c.above_sma200 is True)
        below_200_count = sum(1 for c in components if c.above_sma200 is False)
        above_50_count = sum(1 for c in components if c.above_sma50 is True)
        below_50_count = sum(1 for c in components if c.above_sma50 is False)

        score += (above_200_count - below_200_count) * 6.0
        score += (above_50_count - below_50_count) * 4.0

        if spy_slope_50 is not None:
            if spy_slope_50 > 0.3:
                score += 6.0
            elif spy_slope_50 < -0.3:
                score -= 6.0

        # Extension guard
        spy_ext = spy_comp.dist_sma20_atr if spy_comp else None
        if spy_ext is not None:
            if spy_ext >= 2.0:
                score -= 6.0
                cautionary.append(
                    f"SPY is stretched +{spy_ext:.1f} ATR above its 20-day SMA, raising near-term pullback risk."
                )
            elif spy_ext <= -2.0:
                cautionary.append(
                    f"SPY is extended {spy_ext:.1f} ATR below its 20-day SMA, reflecting sharp downside pressure."
                )

        if spy_above_200 is True:
            slope_note = (
                f" with a rising 50-day SMA ({spy_slope_50:+.2f}%)"
                if spy_slope_50 is not None and spy_slope_50 > 0
                else ""
            )
            supporting.append(f"Primary trend remains constructive with SPY above its 200-day SMA{slope_note}.")
        elif spy_above_200 is False:
            cautionary.append("SPY is trading below its 200-day SMA, signaling a weakened primary trend.")

        if above_50_count == 3:
            supporting.append("All three core benchmark ETFs (SPY, QQQ, IWM) are holding above their 50-day SMAs.")
        elif below_50_count >= 2:
            cautionary.append("Majority of core benchmark ETFs (SPY/QQQ/IWM) are below their 50-day SMAs.")

        trend_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 2: Intraday Momentum & Breadth (0..100) ---
    breadth_score: Optional[float] = None
    idx_changes = [i.change_pct for i in indices if _finite(i.change_pct) is not None]
    has_sectors = sector_breadth is not None and sector_breadth.total_count > 0
    if idx_changes or has_sectors:
        score = 50.0
        if idx_changes:
            avg_idx = sum(idx_changes) / len(idx_changes)
            score += max(-20.0, min(20.0, avg_idx * 12.0))
            pos_idx = sum(1 for v in idx_changes if v > 0)
            neg_idx = sum(1 for v in idx_changes if v < 0)
            if pos_idx == len(idx_changes) and avg_idx >= 0.25:
                supporting.append(
                    f"All {len(idx_changes)} major US indices are advancing (avg {avg_idx:+.2f}%)."
                )
            elif neg_idx == len(idx_changes) and avg_idx <= -0.25:
                cautionary.append(
                    f"All {len(idx_changes)} major US indices are lower (avg {avg_idx:+.2f}%)."
                )

        if has_sectors and sector_breadth is not None:
            adv_ratio = sector_breadth.advancing_count / sector_breadth.total_count
            score += (adv_ratio - 0.5) * 40.0
            if adv_ratio >= 0.7:
                supporting.append(
                    f"Broad sector participation with {sector_breadth.advancing_count}/{sector_breadth.total_count} SPDR sectors green."
                )
            elif adv_ratio <= 0.35:
                cautionary.append(
                    f"Weak sector breadth with only {sector_breadth.advancing_count}/{sector_breadth.total_count} SPDR sectors advancing."
                )

            if sector_breadth.rotation_tilt == "Cyclical / Risk-On":
                score += 6.0
                supporting.append("Sector rotation favors cyclicals over defensives.")
            elif sector_breadth.rotation_tilt == "Defensive":
                score -= 6.0
                cautionary.append("Defensive sectors are outperforming cyclicals, indicating cautious positioning.")

            if sector_breadth.rsp_spy_spread_pct is not None:
                spread = sector_breadth.rsp_spy_spread_pct
                if spread >= 0.25:
                    score += 5.0
                    supporting.append(
                        f"Equal-weight S&P (RSP) leads SPY by {spread:+.2f}%, confirming broader participation."
                    )
                elif spread <= -0.35:
                    score -= 5.0
                    cautionary.append(
                        f"Equal-weight S&P (RSP) trails SPY by {spread:+.2f}%, pointing to narrow mega-cap leadership."
                    )

        breadth_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 3: Volatility & Rates (0..100) ---
    vol_rates_score: Optional[float] = None
    vix_val = volatility_rates.vix_level if volatility_rates else regime_vix
    vix_chg = volatility_rates.vix_change_pct if volatility_rates else None
    tnx_bps = volatility_rates.tnx_change_bps if volatility_rates else None

    if vix_val is not None or tnx_bps is not None:
        score = 50.0
        if vix_val is not None:
            if vix_val < 15.0:
                score += 22.0
                supporting.append(f"VIX is low at {vix_val:.2f}, signaling calm implied volatility.")
            elif vix_val < 20.0:
                score += 10.0
                supporting.append(f"VIX is contained at {vix_val:.2f} (Normal band).")
            elif vix_val < 28.0:
                score -= 12.0
                cautionary.append(f"VIX is elevated at {vix_val:.2f}, indicating wider expected daily swings.")
            else:
                score -= 30.0
                cautionary.append(f"VIX is in High/Stress territory at {vix_val:.2f}, signaling heightened tail risk.")

            if vix_chg is not None:
                if vix_chg >= 8.0:
                    score -= 8.0
                    cautionary.append(f"VIX is spiking {vix_chg:+.1f}% intraday.")
                elif vix_chg <= -6.0:
                    score += 5.0

        if tnx_bps is not None:
            if tnx_bps >= 8.0:
                score -= 10.0
                cautionary.append(f"10Y Treasury yield jumped {tnx_bps:+.1f} bps, adding valuation pressure.")
            elif tnx_bps <= -8.0:
                score += 6.0
                supporting.append(f"10Y Treasury yield eased {tnx_bps:+.1f} bps, reducing rate pressure.")

        vol_rates_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 4: Volume Conviction (0..100) ---
    volume_score: Optional[float] = None
    if volume is not None and volume.composite_paced_rvol is not None:
        rvol = volume.composite_paced_rvol
        avg_etf_chg = (
            sum(c.change_pct for c in components if c.change_pct is not None)
            / max(1, sum(1 for c in components if c.change_pct is not None))
            if components
            else 0.0
        )
        score = 50.0
        if rvol >= 1.25:
            if avg_etf_chg >= 0.2:
                score = 72.0 if rvol > 1.60 else 65.0
                supporting.append(
                    f"Composite ETF volume is {volume.band.lower()} ({rvol:.2f}x paced RVOL) {volume.direction_context or 'on gains'}."
                )
            elif avg_etf_chg <= -0.2:
                score = 25.0 if rvol > 1.60 else 35.0
                cautionary.append(
                    f"Composite ETF volume is {volume.band.lower()} ({rvol:.2f}x paced RVOL) {volume.direction_context or 'on declines'}, confirming active distribution."
                )
            else:
                score = 50.0
                cautionary.append(
                    f"Volume is {volume.band.lower()} ({rvol:.2f}x) despite mixed price action, signaling two-way churn."
                )
        elif rvol < 0.75:
            score = 45.0
            cautionary.append(
                f"Composite ETF volume is light ({rvol:.2f}x paced RVOL), suggesting lower institutional conviction."
            )
        else:
            score = 55.0 if avg_etf_chg >= 0 else 45.0
            supporting.append(f"ETF trading volume is tracking in line with the 20-day average ({rvol:.2f}x).")
        volume_score = round(score, 1)
    elif volume is not None and volume.band == "Early session":
        volume_score = 50.0
        cautionary.append(EARLY_SESSION_CAVEAT)

    # Weighted composite across available pillars
    pillar_weights = {
        "trend": (trend_score, 0.35),
        "breadth": (breadth_score, 0.30),
        "volatility_rates": (vol_rates_score, 0.25),
        "volume": (volume_score, 0.10),
    }
    weighted_sum = 0.0
    total_weight = 0.0
    for score_val, w in pillar_weights.values():
        if score_val is not None:
            weighted_sum += score_val * w
            total_weight += w

    composite = (weighted_sum / total_weight) if total_weight > 0.0 else 50.0

    # Determine regime code with VIX stress & primary-trend guardrails
    if (vix_val is not None and vix_val >= 28.0) or (base_regime == "risk_off" and composite < 55.0):
        regime_code = "risk_off"
    elif composite >= 60.0 and base_regime != "risk_off":
        regime_code = "risk_on"
    elif composite <= 40.0:
        regime_code = "risk_off"
    else:
        regime_code = "cautious"

    label_map = {
        "risk_on": ("Constructive / Risk-On", "Risk-On"),
        "cautious": ("Mixed / Cautious", "Cautious"),
        "risk_off": ("Defensive / Risk-Off", "Risk-Off"),
    }
    regime_label, pill_label = label_map[regime_code]

    # Always guarantee non-empty supporting & cautionary signals for balanced framing
    if not supporting:
        supporting.append(
            "Sharp selloffs or stressed readings can still produce abrupt short-covering bounces; "
            "long-term investors generally weigh multi-year goals over single-day swings."
        )
    if not cautionary:
        cautionary.append(
            "Constructive intraday conditions can still reverse on macro headlines or near-term "
            "extension — manage risk rather than chasing strength."
        )

    summary_map = {
        "risk_on": "Trend, breadth, and volatility conditions lean constructive, though near-term reversals remain possible.",
        "cautious": "Cross-market signals are mixed across trend, breadth, volatility, and participation — favoring selectivity over aggressive bets.",
        "risk_off": "Elevated stress or weak trend/breadth conditions point to a defensive posture with heightened whipsaw risk.",
    }

    return MarketRegimePosture(
        regime_code=regime_code,
        regime_label=regime_label,
        pill_label=pill_label,
        pillar_scores={
            "trend": trend_score,
            "breadth": breadth_score,
            "volatility_rates": vol_rates_score,
            "volume": volume_score,
        },
        supporting_signals=supporting[:4],
        cautionary_signals=cautionary[:4],
        summary=summary_map[regime_code],
    )
