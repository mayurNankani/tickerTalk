"""Pure, deterministic 5-pillar fundamental analysis engine.

Entry point: ``analyze_fundamental(data, *, symbol="", peers=None) -> FundamentalReport``
Serializer: ``to_legacy_fundamental_dict(report)``
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from core.analysis.fundamental.models import (
    NOT_ENOUGH_FUNDAMENTAL_DATA,
    FundamentalReport,
    FundamentalRiskFlag,
    HorizonFundamental,
    MetricEvaluation,
    PillarScore,
)
from core.analysis.fundamental.scoring import score_fundamental_report
from core.analysis.fundamental.sector_profiles import (
    PILLAR_LABELS,
    PILLAR_ORDER,
    SECTOR_PROFILES,
    SectorProfile,
    normalize_sector,
    resolve_sector_profile,
)


def analyze_fundamental(
    data: Optional[Dict[str, Any]],
    *,
    symbol: str = "",
    peers: Optional[Sequence[Dict[str, Any]]] = None,
) -> FundamentalReport:
    """Run the pure 5-pillar fundamental analysis pipeline."""
    return score_fundamental_report(data, symbol=symbol, peers=peers)


def to_legacy_fundamental_dict(report: FundamentalReport) -> Dict[str, Any]:
    """Convert a ``FundamentalReport`` into the legacy-compatible fundamental dict contract."""
    horizon_scores = {h: report.horizons[h].score for h in ("medium", "long") if h in report.horizons}
    horizon_summaries = {
        h: report.horizons[h].summary for h in ("medium", "long") if h in report.horizons
    }
    risk_flag_codes = [f.code for f in report.risk_flags]
    return {
        "score": report.score,
        "label": report.label,
        "summary": report.summary if report.has_data else NOT_ENOUGH_FUNDAMENTAL_DATA,
        "confidence": report.confidence,
        "has_data": report.has_data,
        "sector": report.sector,
        "canonical_sector": report.canonical_sector,
        "profile_type": report.profile_type,
        "horizon_scores": horizon_scores,
        "horizon_summaries": horizon_summaries,
        "risk_flags": [
            {
                "code": f.code,
                "severity": f.severity,
                "label": f.label,
                "detail": f.detail,
            }
            for f in report.risk_flags
        ],
        "risk_flag_codes": risk_flag_codes,
        "fundamental_report": report.to_dict(),
    }


__all__ = [
    "FundamentalReport",
    "FundamentalRiskFlag",
    "HorizonFundamental",
    "MetricEvaluation",
    "NOT_ENOUGH_FUNDAMENTAL_DATA",
    "PILLAR_LABELS",
    "PILLAR_ORDER",
    "PillarScore",
    "SECTOR_PROFILES",
    "SectorProfile",
    "analyze_fundamental",
    "normalize_sector",
    "resolve_sector_profile",
    "score_fundamental_report",
    "to_legacy_fundamental_dict",
]
