"""Pure domain dataclasses for the 5-pillar fundamental analysis engine.

No I/O, HTTP, Flask, or database imports are permitted here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

NOT_ENOUGH_FUNDAMENTAL_DATA = "Not enough fundamental data available."


@dataclass(slots=True)
class MetricEvaluation:
    """Single scored fundamental metric within a pillar."""

    key: str
    label: str
    pillar: str
    raw_value: Optional[float]
    formatted_value: str
    score: Optional[float]  # 0-100, None if unscored/informational
    weight: float
    status: str  # "strong" | "good" | "neutral" | "weak" | "risk" | "na"
    note: str = ""
    peer_median: Optional[float] = None


@dataclass(slots=True)
class PillarScore:
    """Score and metric breakdown for one of the 5 fundamental pillars."""

    key: str  # "valuation" | "profitability" | "cash_flow" | "growth" | "balance_sheet"
    label: str
    score: float  # 0-100
    weight: float  # effective pillar weight in composite
    confidence: float  # 0-100 metric coverage within pillar
    has_data: bool
    metrics: List[MetricEvaluation] = field(default_factory=list)
    summary: str = ""
    highlights: List[str] = field(default_factory=list)


@dataclass(slots=True)
class FundamentalRiskFlag:
    """Explicit fundamental risk flag surfaced to users and guardrails."""

    code: str
    severity: str  # "high" | "medium" | "low"
    label: str
    detail: str


@dataclass(slots=True)
class HorizonFundamental:
    """Horizon-specific fundamental sub-score (medium 3M vs long 6-12M)."""

    horizon: str  # "medium" | "long"
    score: float  # 0-100
    label: str  # "STRONG BUY" | "BUY" | "HOLD" | "SELL" | "STRONG SELL" | "N/A"
    summary: str
    drivers: List[str] = field(default_factory=list)


@dataclass(slots=True)
class FundamentalReport:
    """Complete deterministic 5-pillar fundamental analysis report."""

    symbol: str
    sector: Optional[str]
    industry: Optional[str]
    canonical_sector: str
    profile_type: str  # "standard" | "financials" | "reit" | "unprofitable_growth" | "defensive_retail"
    score: float  # 0-100 overall fundamental score
    label: str
    confidence: float  # 0-100 weighted data coverage
    has_data: bool
    data_coverage_pct: float
    pillars: Dict[str, PillarScore] = field(default_factory=dict)
    horizons: Dict[str, HorizonFundamental] = field(default_factory=dict)
    risk_flags: List[FundamentalRiskFlag] = field(default_factory=list)
    strengths: List[str] = field(default_factory=list)
    concerns: List[str] = field(default_factory=list)
    peer_context: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    data_notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize into a plain JSON-safe dictionary."""
        return asdict(self)
