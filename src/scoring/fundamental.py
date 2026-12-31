"""Weighted continuous fundamental scoring facade.

Delegates all scoring to the pure 5-pillar domain engine in
``core.analysis.fundamental`` while preserving the legacy dict contract.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from core.analysis.fundamental import (
    analyze_fundamental,
    resolve_sector_profile,
    to_legacy_fundamental_dict,
)
from src.scoring.constants import (
    FUNDAMENTALS_MISSING,
    missing_component,
)


def get_sector_weights(fundamental_data: Dict[str, Any]) -> Dict[str, float]:
    """Get sector-specific pillar weights normalized via Yahoo Finance GICS mapping."""
    sector = fundamental_data.get("sector") if isinstance(fundamental_data, dict) else None
    profile = resolve_sector_profile(sector)
    return dict(profile.pillar_weights)


def score_fundamental(
    fundamental_data: Dict[str, Any],
    *,
    weights: Optional[Dict[str, float]] = None,
    symbol: str = "",
    peers: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Generate recommendation based on 5-pillar continuous fundamental analysis.

    Returns a dict with: 'label', 'summary', 'score' (0-100), 'confidence' (0-100),
    'has_data' (False when nothing could be scored), plus 'horizon_scores',
    'horizon_summaries', 'risk_flags', and 'fundamental_report'.
    """
    try:
        if not isinstance(fundamental_data, dict) or not fundamental_data or fundamental_data.get("error"):
            return missing_component(FUNDAMENTALS_MISSING)

        report = analyze_fundamental(fundamental_data, symbol=symbol, peers=peers)
        if not report.has_data:
            return missing_component(FUNDAMENTALS_MISSING)
        return to_legacy_fundamental_dict(report)
    except Exception as e:
        print(f"Error in fundamental recommendation: {e}")
        return missing_component("Unable to evaluate fundamental data")
