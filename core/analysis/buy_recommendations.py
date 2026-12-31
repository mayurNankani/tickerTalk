"""Pure domain logic for multi-horizon home-page Buy/Sell/Watchlist recommendations.

No I/O, HTTP, Flask, or database imports are permitted here.
All horizon weights, thresholds, shrinkage, re-normalization, and guardrails come
directly from ``core.analysis.recommendation_engine``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.analysis.fundamental.sector_profiles import normalize_sector
from core.analysis.recommendation_engine import (
    ComponentScores,
    evaluate_horizon_recommendation,
    has_horizon_data,
)

HORIZON_ORDER: Tuple[str, ...] = ("short", "medium", "long")
MAX_PICKS_PER_HORIZON = 4
MAX_WATCHLIST_PER_HORIZON = 3
MAX_PICKS_PER_SECTOR = 2

# Curated, sector-balanced universe of 55 liquid US stocks (5 per GICS sector)
DEFAULT_BUY_CANDIDATES: Tuple[str, ...] = (
    # Technology (5)
    "AAPL",
    "MSFT",
    "NVDA",
    "AVGO",
    "ORCL",
    # Communication Services (5)
    "GOOGL",
    "META",
    "NFLX",
    "DIS",
    "TMUS",
    # Consumer Cyclical (5)
    "AMZN",
    "TSLA",
    "HD",
    "MCD",
    "NKE",
    # Consumer Defensive (5)
    "COST",
    "WMT",
    "PG",
    "KO",
    "PEP",
    # Healthcare (5)
    "LLY",
    "UNH",
    "JNJ",
    "ABBV",
    "TMO",
    # Financial Services (5)
    "JPM",
    "V",
    "MA",
    "GS",
    "BRK-B",
    # Industrials (5)
    "CAT",
    "GE",
    "UNP",
    "HON",
    "RTX",
    # Energy (5)
    "XOM",
    "CVX",
    "COP",
    "SLB",
    "EOG",
    # Utilities (5)
    "NEE",
    "SO",
    "DUK",
    "CEG",
    "AEP",
    # Real Estate (5)
    "PLD",
    "AMT",
    "EQIX",
    "WELL",
    "O",
    # Basic Materials (5)
    "LIN",
    "SHW",
    "FCX",
    "ECL",
    "NEM",
)


@dataclass(slots=True)
class BuyRecommendationCandidate:
    """Pre-scored candidate stock ready for multi-horizon ranking."""

    symbol: str
    name: str
    price: Optional[float]
    change_percent: Optional[float]
    fundamental_score: float = 50.0
    fundamental_has_data: bool = False
    fundamental_summary: str = ""
    fundamental_confidence: Optional[float] = None
    horizon_fund_scores: Dict[str, float] = field(default_factory=dict)
    horizon_fund_summaries: Dict[str, str] = field(default_factory=dict)
    technical_score: float = 50.0
    technical_has_data: bool = False
    technical_summary: str = ""
    technical_confidence: Optional[float] = None
    horizon_tech_scores: Dict[str, float] = field(default_factory=dict)
    horizon_tech_summaries: Dict[str, str] = field(default_factory=dict)
    sentiment_score: float = 50.0
    sentiment_has_data: bool = False
    sentiment_summary: str = ""
    sentiment_confidence: Optional[float] = None
    sector: Optional[str] = None
    risk_flags: List[Dict[str, str]] = field(default_factory=list)


def _has_required_data(horizon: str, candidate: BuyRecommendationCandidate) -> bool:
    """Mirror StockAnalysisUseCase horizon data-coverage requirements."""
    return has_horizon_data(
        horizon,
        fundamental_has_data=candidate.fundamental_has_data,
        technical_has_data=candidate.technical_has_data,
    )


def _clean_snippet(text: str, max_len: int = 96) -> str:
    """Trim a component summary to a crisp single-clause snippet."""
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return ""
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
    fund_text = _clean_snippet(
        candidate.horizon_fund_summaries.get(horizon) or candidate.fundamental_summary,
        max_len=80,
    )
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

    if target_rating == "watchlist":
        return "Constructive setup approaching Buy threshold (60–69)"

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
    horizon_fund_score: float,
) -> Dict[str, Optional[int]]:
    """Return horizon-relevant component sub-scores matching WEIGHTS."""
    tech_int = int(round(horizon_tech_score))
    fund_int = int(round(horizon_fund_score))
    sent_int = int(round(candidate.sentiment_score)) if candidate.sentiment_has_data else None

    if horizon == "short":
        return {"technical": tech_int, "sentiment": sent_int}
    if horizon == "medium":
        return {"fundamental": fund_int, "technical": tech_int, "sentiment": sent_int}
    return {"fundamental": fund_int, "technical": tech_int}


def _extract_risk_flag_codes(risk_flags: List[Dict[str, str]]) -> List[str]:
    codes: List[str] = []
    for rf in risk_flags or []:
        if isinstance(rf, dict) and rf.get("code"):
            codes.append(str(rf["code"]))
        elif isinstance(rf, str) and rf.strip():
            codes.append(rf.strip())
    return codes


def _select_diversified(
    sorted_items: List[Dict[str, Any]],
    limit: int,
    max_per_sector: int = MAX_PICKS_PER_SECTOR,
) -> List[Dict[str, Any]]:
    """Pick up to ``limit`` items while capping each canonical sector at ``max_per_sector``.

    Falls back to remaining items in score order if fewer than ``limit`` diversified items exist.
    """
    if limit <= 0 or not sorted_items:
        return []
    selected: List[Dict[str, Any]] = []
    deferred: List[Dict[str, Any]] = []
    sector_counts: Dict[str, int] = {}

    for item in sorted_items:
        if len(selected) >= limit:
            break
        sec = normalize_sector(item.get("sector"))
        if sec == "Default" or sector_counts.get(sec, 0) < max_per_sector:
            selected.append(item)
            if sec != "Default":
                sector_counts[sec] = sector_counts.get(sec, 0) + 1
        else:
            deferred.append(item)

    if len(selected) < limit and deferred:
        selected.extend(deferred[: limit - len(selected)])
    return selected


def _build_horizon_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    target_rating: str,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
    max_per_sector: int = MAX_PICKS_PER_SECTOR,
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
            h_fund_raw = cand.horizon_fund_scores.get(horizon)
            h_fund_score = (
                float(h_fund_raw) if h_fund_raw is not None else float(cand.fundamental_score)
            )
            scores = ComponentScores(
                fundamental=h_fund_score,
                technical=h_tech_score,
                sentiment=float(cand.sentiment_score),
                fundamental_has_data=cand.fundamental_has_data,
                technical_has_data=cand.technical_has_data,
                sentiment_has_data=cand.sentiment_has_data,
                fundamental_confidence=cand.fundamental_confidence,
                technical_confidence=cand.technical_confidence,
                sentiment_confidence=(
                    cand.sentiment_confidence if cand.sentiment_has_data else None
                ),
            )
            flag_codes = _extract_risk_flag_codes(cand.risk_flags)
            evaluated = evaluate_horizon_recommendation(
                horizon,
                scores,
                risk_flags=flag_codes,
            )
            composite = float(evaluated["score"])
            rating = str(evaluated["rating"])

            if target_rating == "watchlist":
                if not (60.0 <= composite < 70.0 and rating == "hold"):
                    continue
                item_rating = "watchlist"
            else:
                if rating != target_rating:
                    continue
                item_rating = rating

            display_sector = normalize_sector(cand.sector)
            sector_label = None if display_sector == "Default" else display_sector

            # Surface compact risk badges relevant to investors on the card
            badge_flags = [
                {
                    "code": rf.get("code", ""),
                    "severity": rf.get("severity", "medium"),
                    "label": rf.get("label", rf.get("code", "")),
                }
                for rf in (cand.risk_flags or [])
                if isinstance(rf, dict) and rf.get("label")
            ][:3]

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
                    "rating": item_rating,
                    "score": round(composite, 1),
                    "confidence": evaluated["confidence"],
                    "confidence_tier": evaluated["confidence_tier"],
                    "effective_weights": evaluated["effective_weights"],
                    "guardrail": evaluated["guardrail"],
                    "sector": sector_label,
                    "risk_flags": badge_flags,
                    "rationale": _build_rationale(horizon, cand, target_rating=target_rating),
                    "sub_scores": _build_sub_scores(horizon, cand, h_tech_score, h_fund_score),
                    "score_details": {
                        "fundamental_summary": (
                            (
                                cand.horizon_fund_summaries.get(horizon)
                                or cand.fundamental_summary
                                or ""
                            ).strip()
                            or None
                        ),
                        "technical_summary": (
                            (
                                cand.horizon_tech_summaries.get(horizon)
                                or cand.technical_summary
                                or ""
                            ).strip()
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
            qualifying.sort(key=lambda item: (item["score"], item["symbol"]))
        else:
            qualifying.sort(key=lambda item: (-item["score"], item["symbol"]))
        results[horizon] = _select_diversified(qualifying, limit, max_per_sector=max_per_sector)

    return results


def build_horizon_buy_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
    max_per_sector: int = MAX_PICKS_PER_SECTOR,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidates into Short-, Medium-, and Long-Term Buy lists (score >= 70.0)."""
    return _build_horizon_recommendations(
        candidates,
        target_rating="buy",
        max_per_horizon=max_per_horizon,
        max_per_sector=max_per_sector,
    )


def build_horizon_sell_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    max_per_horizon: int = MAX_PICKS_PER_HORIZON,
    max_per_sector: int = MAX_PICKS_PER_SECTOR,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidates into Short-, Medium-, and Long-Term Sell lists (score < 40.0)."""
    return _build_horizon_recommendations(
        candidates,
        target_rating="sell",
        max_per_horizon=max_per_horizon,
        max_per_sector=max_per_sector,
    )


def build_horizon_watchlist_recommendations(
    candidates: Iterable[BuyRecommendationCandidate],
    *,
    max_per_horizon: int = MAX_WATCHLIST_PER_HORIZON,
    max_per_sector: int = MAX_PICKS_PER_SECTOR,
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank near-threshold (60–69) setups as Watchlist fallback ideas."""
    return _build_horizon_recommendations(
        candidates,
        target_rating="watchlist",
        max_per_horizon=max_per_horizon,
        max_per_sector=max_per_sector,
    )
