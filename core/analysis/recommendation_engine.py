"""Domain-level recommendation engine.

This module performs horizon-based weighted scoring combining fundamental,
technical, and sentiment components. It is pure logic: callers must supply
already-computed sub-scores (0-100) and optional availability/confidence
metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Weight configuration (single source of truth)
WEIGHTS: Dict[str, Dict[str, float]] = {
    "short": {"technical": 0.80, "sentiment": 0.20, "fundamental": 0.0},
    "medium": {"fundamental": 0.55, "technical": 0.35, "sentiment": 0.10},
    "long": {"fundamental": 0.80, "technical": 0.20, "sentiment": 0.0},
}

RATING_THRESHOLDS: List[Tuple[float, str]] = [
    (70.0, "buy"),
    (40.0, "hold"),
    (0.0, "sell"),  # fallback
]


@dataclass(slots=True)
class ComponentScores:
    """Component sub-scores (0-100) with optional availability and confidence metadata."""

    fundamental: float
    technical: float
    sentiment: float
    fundamental_has_data: bool = True
    technical_has_data: bool = True
    sentiment_has_data: bool = True
    fundamental_confidence: Optional[float] = None
    technical_confidence: Optional[float] = None
    sentiment_confidence: Optional[float] = None


def apply_confidence_shrinkage(score: float, confidence: Optional[float]) -> float:
    """Shrink low-confidence component scores smoothly toward neutral 50.0.

    When ``confidence`` is ``None`` or ``>= 100``, returns ``score`` unchanged.
    At 50% confidence, deviation from 50 is damped by 0.75x; at 0% confidence, 0.50x.
    """
    if confidence is None:
        return float(score)
    conf = max(0.0, min(100.0, float(confidence)))
    if conf >= 100.0:
        return float(score)
    factor = 0.5 + 0.5 * (conf / 100.0)
    return 50.0 + (float(score) - 50.0) * factor


def get_effective_weights(horizon: str, scores: ComponentScores) -> Dict[str, float]:
    """Return effective component weights for ``horizon``.

    When ``sentiment_has_data`` is ``False`` on a horizon that uses sentiment
    (``short`` or ``medium``), redistributes the sentiment weight proportionally
    across the remaining active components so weights still sum to 1.0.
    """
    base = WEIGHTS[horizon]
    weights = {
        "fundamental": float(base.get("fundamental", 0.0)),
        "technical": float(base.get("technical", 0.0)),
        "sentiment": float(base.get("sentiment", 0.0)),
    }

    if not scores.sentiment_has_data and weights["sentiment"] > 0.0:
        weights["sentiment"] = 0.0
        remaining = weights["fundamental"] + weights["technical"]
        if remaining > 0.0:
            weights["fundamental"] = weights["fundamental"] / remaining
            weights["technical"] = weights["technical"] / remaining

    return weights


def has_horizon_data(
    horizon: str,
    *,
    fundamental_has_data: bool,
    technical_has_data: bool,
) -> bool:
    """Unified horizon data-coverage check shared by individual analysis and home page."""
    if horizon == "short":
        return bool(technical_has_data)
    if horizon == "medium":
        return bool(fundamental_has_data and technical_has_data)
    if horizon == "long":
        return bool(fundamental_has_data)
    return False


def confidence_tier(confidence: Optional[float]) -> str:
    """Map numeric 0-100 confidence to a concise display tier."""
    if confidence is None:
        return "N/A"
    val = float(confidence)
    if val >= 75.0:
        return "High"
    if val >= 45.0:
        return "Moderate"
    return "Low"


def compute_weighted_score(horizon: str, scores: ComponentScores) -> float:
    """Compute weighted composite score for a horizon.

    Applies missing-sentiment weight re-normalization and low-confidence
    shrinkage toward neutral 50.0 when metadata is provided.
    """
    eff_weights = get_effective_weights(horizon, scores)
    eff_fund = apply_confidence_shrinkage(scores.fundamental, scores.fundamental_confidence)
    eff_tech = apply_confidence_shrinkage(scores.technical, scores.technical_confidence)
    eff_sent = apply_confidence_shrinkage(scores.sentiment, scores.sentiment_confidence)
    return (
        eff_fund * eff_weights.get("fundamental", 0.0)
        + eff_tech * eff_weights.get("technical", 0.0)
        + eff_sent * eff_weights.get("sentiment", 0.0)
    )


def derive_rating(composite: float) -> str:
    """Map composite score to rating string using thresholds."""
    for threshold, label in RATING_THRESHOLDS:
        if composite >= threshold:
            return label
    return "sell"


def evaluate_horizon_recommendation(
    horizon: str,
    scores: ComponentScores,
    *,
    risk_flags: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Evaluate a horizon with effective weights, confidence, and risk guardrails."""
    eff_weights = get_effective_weights(horizon, scores)
    composite = compute_weighted_score(horizon, scores)
    raw_rating = derive_rating(composite)
    rating = raw_rating
    flag_set = {str(f).strip().lower() for f in (risk_flags or []) if f}

    guardrail: Optional[str] = None
    if horizon == "short" and "earnings_soon" in flag_set and rating == "buy":
        rating = "hold"
        guardrail = "Capped at HOLD: upcoming earnings event risk"
    elif horizon == "long" and "severe_fundamental_distress" in flag_set and rating == "buy":
        rating = "hold"
        guardrail = "Capped at HOLD: severe fundamental distress"

    # Weighted horizon confidence across active components that report confidence
    conf_num = 0.0
    conf_den = 0.0
    comp_confs = {
        "fundamental": scores.fundamental_confidence,
        "technical": scores.technical_confidence,
        "sentiment": scores.sentiment_confidence,
    }
    for key, w in eff_weights.items():
        if w > 0 and comp_confs[key] is not None:
            conf_num += max(0.0, min(100.0, float(comp_confs[key]))) * w
            conf_den += w
    horizon_conf = round(conf_num / conf_den, 1) if conf_den > 0 else None

    return {
        "horizon": horizon,
        "score": round(composite, 2),
        "rating": rating,
        "raw_rating": raw_rating,
        "effective_weights": {k: round(v, 4) for k, v in eff_weights.items() if v > 0},
        "confidence": horizon_conf,
        "confidence_tier": confidence_tier(horizon_conf),
        "guardrail": guardrail,
        "risk_flags": sorted(flag_set),
    }


def build_recommendation_detail(
    horizon: str,
    scores: ComponentScores,
    reasons: List[str],
    *,
    risk_flags: Optional[Iterable[str]] = None,
) -> Dict[str, object]:
    """Produce a simple serializable dict for a horizon recommendation."""
    evaluated = evaluate_horizon_recommendation(horizon, scores, risk_flags=risk_flags)
    return {
        "horizon": horizon,
        "rating": evaluated["rating"],
        "score": evaluated["score"],
        "reasons": reasons,
    }
