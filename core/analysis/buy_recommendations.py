"""Pure domain logic for multi-horizon home-page Buy recommendations.

No I/O, HTTP, Flask, or database imports are permitted here.
All horizon weights and Buy thresholds come directly from
``core.analysis.recommendation_engine``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.analysis.recommendation_engine import (
    ComponentScores,
    compute_weighted_score,
    derive_rating,
)

HORIZON_ORDER: Tuple[str, ...] = ("short", "medium", "long")
MAX_PICKS_PER_HORIZON = 4

# Curated, sector-diversified universe of liquid US large-cap equities
DEFAULT_BUY_CANDIDATES: Tuple[str, ...] = (
    # Technology & Semiconductors
    "AAPL",
    "MSFT",
    "NVDA",
    "AVGO",
    "ORCL",
    "CRM",
    "AMD",
    # Communication Services
    "GOOGL",
    "META",
    "NFLX",
    # Consumer Discretionary
    "AMZN",
    "TSLA",
    "HD",
    "MCD",
    # Financials
    "JPM",
    "V",
    "MA",
    "GS",
    # Healthcare
    "LLY",
    "UNH",
    "JNJ",
    "ABBV",
    # Industrials
    "CAT",
    "GE",
    "UNP",
    # Consumer Staples
    "COST",
    "WMT",
    # Energy
    "XOM",
)


@dataclass(slots=True)
class BuyRecommendationCandidate:
    """Pre-scored candidate stock ready for multi-horizon Buy ranking."""

    symbol: str
    name: str
    price: Optional[float]
    change_percent: Optional[float]
    fundamental_score: float = 50.0
    fundamental_has_data: bool = False
    fundamental_summary: str = ""
    technical_score: float = 50.0
    technical_has_data: bool = False
    technical_summary: str = ""
    horizon_tech_scores: Dict[str, float] = field(default_factory=dict)
    horizon_tech_summaries: Dict[str, str] = field(default_factory=dict)
    sentiment_score: float = 50.0
    sentiment_has_data: bool = False
    sentiment_summary: str = ""
    sector: Optional[str] = None


def _has_required_data(horizon: str, candidate: BuyRecommendationCandidate) -> bool:
    """Mirror StockAnalysisUseCase horizon data-coverage requirements."""
    if horizon == "short":
        return bool(candidate.technical_has_data)
    if horizon == "medium":
        return bool(candidate.fundamental_has_data and candidate.technical_has_data)
    if horizon == "long":
        return bool(candidate.fundamental_has_data)
    return False


def _clean_snippet(text: str, max_len: int = 96) -> str:
    """Trim a component summary to a crisp single-clause snippet."""
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return ""
    # Take the first clause if semicolon-delimited so cards stay scannable
    if ";" in cleaned:
        cleaned = cleaned.split(";", 1)[0].strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip(" ,;:-") + "…"


def _build_rationale(
    horizon: str,
    candidate: BuyRecommendationCandidate,
    *,
    target_rating: str = "buy",
) -> str:
    """Synthesize a concise 1-line rationale from the horizon's dominant factors."""
    tech_text = _clean_snippet(
        candidate.horizon_tech_summaries.get(horizon) or candidate.technical_summary,
        max_len=80,
    )
    fund_text = _clean_snippet(candidate.fundamental_summary, max_len=80)
    sent_text = (
        _clean_snippet(candidate.sentiment_summary, max_len=60)
        if candidate.sentiment_has_data
        else ""
    )

    parts: List[str] = []
    if horizon == "short":
        if tech_text:
            parts.append(tech_text)
        if sent_text:
            parts.append(sent_text)
    elif horizon == "medium":
        if fund_text:
            parts.append(fund_text)
        if tech_text:
            parts.append(tech_text)
    else:  # long
        if fund_text:
            parts.append(fund_text)
        if tech_text:
            parts.append(tech_text)

    if parts:
        return " · ".join(parts[:2])

    if target_rating == "sell":
        fallback = {
            "short": "Weak near-term technical momentum and bearish sentiment pressure",
            "medium": "Deteriorating fundamentals paired with weak intermediate trend",
            "long": "Weak fundamental profile and unfavorable long-term trend structure",
        }
        return fallback.get(horizon, "Meets multi-factor Sell criteria")

    fallback = {
        "short": "Strong near-term technical momentum and sentiment alignment",
        "medium": "Balanced fundamental strength and constructive intermediate trend",
        "long": "High-quality fundamentals supported by long-term trend structure",
    }
    return fallback.get(horizon, "Meets multi-factor Buy criteria")


def _build_sub_scores(
    horizon: str,
    candidate: BuyRecommendationCandidate,
    horizon_tech_score: float,
) -> Dict[str, Optional[int]]:
    """Return horizon-relevant component sub-scores matching WEIGHTS."""
    tech_int = int(round(horizon_tech_score))
    fund_int = int(round(candidate.fundamental_score))
    sent_int = int(round(candidate.sentiment_score)) if candidate.sentiment_has_data else None

    if horizon == "short":
        return {"technical": tech_int, "sentiment": sent_int}
    if horizon == "medium":
        return {"fundamental": fund_int, "technical": tech_int, "sentiment": sent_int}
    return {"fundamental": fund_int, "technical": tech_int}


def _build_horizon_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    target_rating: str,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidates into Short-, Medium-, and Long-Term lists for a target rating."""
    limit = max(0, int(max_per_horizon))
    candidate_list = list(candidates)
    results: Dict[str, List[Dict[str, Any]]] = {h: [] for h in HORIZON_ORDER}

    for horizon in HORIZON_ORDER:
        qualifying: List[Dict[str, Any]] = []
        for cand in candidate_list:
            if not cand.symbol or cand.price is None:
                continue
            if not _has_required_data(horizon, cand):
                continue

            h_tech_raw = cand.horizon_tech_scores.get(horizon)
            h_tech_score = (
                float(h_tech_raw) if h_tech_raw is not None else float(cand.technical_score)
            )
            scores = ComponentScores(
                fundamental=float(cand.fundamental_score),
                technical=h_tech_score,
                sentiment=float(cand.sentiment_score),
            )
            composite = compute_weighted_score(horizon, scores)
            rating = derive_rating(composite)
            if rating != target_rating:
                continue

            qualifying.append(
                {
                    "symbol": cand.symbol.upper(),
                    "name": cand.name or cand.symbol.upper(),
                    "price": round(float(cand.price), 2),
                    "change_percent": (
                        round(float(cand.change_percent), 2)
                        if cand.change_percent is not None
                        else 0.0
                    ),
                    "rating": rating,
                    "score": round(composite, 1),
                    "rationale": _build_rationale(horizon, cand, target_rating=target_rating),
                    "sub_scores": _build_sub_scores(horizon, cand, h_tech_score),
                    "score_details": {
                        "fundamental_summary": (cand.fundamental_summary or "").strip() or None,
                        "technical_summary": (
                            (cand.horizon_tech_summaries.get(horizon) or cand.technical_summary or "").strip()
                            or None
                        ),
                        "sentiment_summary": (
                            (cand.sentiment_summary or "").strip() or None
                            if cand.sentiment_has_data
                            else None
                        ),
                    },
                    "logo_url": f"/api/logo/{cand.symbol.upper()}",
                    "horizon": horizon,
                }
            )

        if target_rating == "sell":
            # Lowest composite score = strongest sell conviction first
            qualifying.sort(key=lambda item: (item["score"], item["symbol"]))
        else:
            # Highest composite score = strongest buy conviction first
            qualifying.sort(key=lambda item: (-item["score"], item["symbol"]))
        results[horizon] = qualifying[:limit]

    return results


def build_horizon_buy_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidates into Short-, Medium-, and Long-Term Buy lists (score >= 70.0)."""
    return _build_horizon_recommendations(
        candidates,
        target_rating="buy",
        max_per_horizon=max_per_horizon,
    )


def build_horizon_sell_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidates into Short-, Medium-, and Long-Term Sell lists (score < 40.0)."""
    return _build_horizon_recommendations(
        candidates,
        target_rating="sell",
        max_per_horizon=max_per_horizon,
    )
