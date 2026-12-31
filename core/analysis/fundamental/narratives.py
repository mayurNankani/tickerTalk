"""Formatting helpers and human-readable narrative builders for fundamental analysis.

Pure domain module — no I/O imports.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional

from core.analysis.fundamental.models import (
    NOT_ENOUGH_FUNDAMENTAL_DATA,
    FundamentalRiskFlag,
    HorizonFundamental,
    MetricEvaluation,
    PillarScore,
)


def fmt_pct(value: Optional[float], decimals: int = 1) -> str:
    """Format a decimal fraction (e.g. 0.1523) as a percentage string ('15.2%')."""
    if value is None or not math.isfinite(value):
        return "N/A"
    return f"{value * 100:.{decimals}f}%"


def fmt_ratio(value: Optional[float], decimals: int = 1, suffix: str = "x") -> str:
    """Format a valuation or leverage multiple (e.g. 18.4x)."""
    if value is None or not math.isfinite(value):
        return "N/A"
    return f"{value:.{decimals}f}{suffix}"


def fmt_number(value: Optional[float], decimals: int = 2) -> str:
    """Format a plain finite number."""
    if value is None or not math.isfinite(value):
        return "N/A"
    return f"{value:.{decimals}f}"


def fmt_compact_currency(value: Optional[float]) -> str:
    """Format large dollar values compactly (e.g. $42.5B, $850M)."""
    if value is None or not math.isfinite(value):
        return "N/A"
    sign = "-" if value < 0 else ""
    av = abs(value)
    if av >= 1e12:
        return f"{sign}${av / 1e12:.2f}T"
    if av >= 1e9:
        return f"{sign}${av / 1e9:.1f}B"
    if av >= 1e6:
        return f"{sign}${av / 1e6:.0f}M"
    return f"{sign}${av:,.0f}"


def build_pillar_summary(pillar: PillarScore) -> str:
    """Build a concise 1-line summary for a single pillar."""
    if not pillar.has_data:
        return f"Limited {pillar.label.lower()} data available"
    if pillar.highlights:
        return "; ".join(pillar.highlights[:2])
    if pillar.score >= 70:
        return f"Strong {pillar.label.lower()} profile ({round(pillar.score)}/100)"
    if pillar.score >= 55:
        return f"Constructive {pillar.label.lower()} ({round(pillar.score)}/100)"
    if pillar.score >= 45:
        return f"Mixed {pillar.label.lower()} ({round(pillar.score)}/100)"
    return f"Weak {pillar.label.lower()} ({round(pillar.score)}/100)"


def collect_strengths_and_concerns(
    pillars: Dict[str, PillarScore],
    risk_flags: List[FundamentalRiskFlag],
) -> tuple[List[str], List[str]]:
    """Extract top strengths and concerns across all scored metrics."""
    scored_metrics: List[MetricEvaluation] = []
    for pillar in pillars.values():
        for m in pillar.metrics:
            if m.score is not None and m.note:
                scored_metrics.append(m)

    strengths_sorted = sorted(
        [m for m in scored_metrics if m.score is not None and m.score >= 68.0],
        key=lambda m: (-m.score, -m.weight),
    )
    concerns_sorted = sorted(
        [m for m in scored_metrics if m.score is not None and m.score <= 38.0],
        key=lambda m: (m.score, -m.weight),
    )

    strengths = [m.note for m in strengths_sorted[:5]]
    concerns: List[str] = []
    for flag in risk_flags:
        if flag.severity in ("high", "medium"):
            concerns.append(flag.detail)
    for m in concerns_sorted:
        if m.note not in concerns:
            concerns.append(m.note)
    return strengths[:5], concerns[:5]


def build_overall_summary(
    has_data: bool,
    strengths: List[str],
    concerns: List[str],
) -> str:
    """Build a crisp comma-free/clean summary string compatible with card reason parsers."""
    if not has_data:
        return NOT_ENOUGH_FUNDAMENTAL_DATA
    chosen: List[str] = []
    if strengths:
        chosen.extend(strengths[:2])
    if concerns:
        chosen.append(concerns[0])
    if not chosen:
        return "Balanced fundamental profile with no extreme outliers"
    return "; ".join(chosen[:3])


def build_horizon_fundamentals(
    medium_score: float,
    long_score: float,
    pillars: Dict[str, PillarScore],
    risk_flags: List[FundamentalRiskFlag],
    *,
    has_data: bool,
    label_fn,
) -> Dict[str, HorizonFundamental]:
    """Produce distinct 3M (medium) and 6-12M (long) fundamental narratives & drivers."""
    if not has_data:
        return {
            "medium": HorizonFundamental(
                horizon="medium",
                score=50.0,
                label="N/A",
                summary=NOT_ENOUGH_FUNDAMENTAL_DATA,
                drivers=[],
            ),
            "long": HorizonFundamental(
                horizon="long",
                score=50.0,
                label="N/A",
                summary=NOT_ENOUGH_FUNDAMENTAL_DATA,
                drivers=[],
            ),
        }

    # Medium (3M): emphasize forward valuation, growth momentum, and margin execution
    med_drivers: List[str] = []
    for pkey in ("growth", "valuation", "profitability"):
        p = pillars.get(pkey)
        if p and p.has_data and p.highlights:
            med_drivers.append(p.highlights[0])
    if not med_drivers:
        med_drivers.append(f"3M fundamental score {round(medium_score)}/100")

    # Long (6-12M): emphasize cash flow quality, profitability durability, balance sheet, valuation
    long_drivers: List[str] = []
    for pkey in ("profitability", "cash_flow", "balance_sheet", "valuation"):
        p = pillars.get(pkey)
        if p and p.has_data and p.highlights:
            long_drivers.append(p.highlights[0])
    for flag in risk_flags:
        if flag.severity == "high" and len(long_drivers) < 4:
            long_drivers.append(flag.label)
    if not long_drivers:
        long_drivers.append(f"6–12M fundamental score {round(long_score)}/100")

    return {
        "medium": HorizonFundamental(
            horizon="medium",
            score=round(medium_score, 1),
            label=label_fn(medium_score),
            summary="; ".join(med_drivers[:3]),
            drivers=med_drivers[:4],
        ),
        "long": HorizonFundamental(
            horizon="long",
            score=round(long_score, 1),
            label=label_fn(long_score),
            summary="; ".join(long_drivers[:3]),
            drivers=long_drivers[:4],
        ),
    }
