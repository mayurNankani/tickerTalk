"""Horizon label, data-availability, and summary builders."""

from __future__ import annotations

from typing import Any, Dict

from core.analysis.recommendation_engine import (
    derive_rating,
    has_horizon_data as _engine_has_horizon_data,
)
from src.scoring.constants import (
    FUNDAMENTALS_MISSING,
    NOT_ENOUGH_DATA,
    SHORT_HISTORY_NOTE,
    TECHNICALS_MISSING,
)

# Component each horizon cannot be rated without, with the summary prefix it is reported under
_HORIZON_REQUIRES = {
    "short": ("technical", "Technical"),
    "medium": ("fundamental", "Fundamentals"),
    "long": ("fundamental", "Fundamentals"),
}


def horizon_label(score: float) -> str:
    """Horizon badge label, using the recommendation engine thresholds."""
    return derive_rating(score).upper()


def has_horizon_data(horizon: str, fundamental: Dict[str, Any], technical: Dict[str, Any]) -> bool:
    return _engine_has_horizon_data(
        horizon,
        fundamental_has_data=bool((fundamental or {}).get("has_data", True)),
        technical_has_data=bool((technical or {}).get("has_data", True)),
    )


def _reason_items(summary: str) -> list[str]:
    """Split component summary into individual reason items."""
    text = (summary or "").strip()
    if not text:
        return []
    return [item.strip() for item in text.split(",") if item.strip()]


def _select_horizon_items(section: str, horizon: str, summary: str) -> str:
    """Pick the most relevant subset of reason items for the requested horizon."""
    items = _reason_items(summary)
    if section == "technical" and horizon != "long":
        # The 200-day note only matters for the long-term view.
        items = [item for item in items if item != SHORT_HISTORY_NOTE]
    if not items:
        return ""

    if section == "fundamental" and horizon == "medium":
        # Medium term should lean toward valuation + growth/execution.
        return ", ".join(items[:2])

    if section == "fundamental" and horizon == "long":
        # Long term should lean toward durability/quality first.
        quality_terms = (
            "debt", "liquidity", "margin", "roe", "book value", "current ratio"
        )
        quality_items = [item for item in items if any(term in item.lower() for term in quality_terms)]
        chosen = quality_items[:2] or items[-2:]
        return ", ".join(chosen)

    if section == "technical" and horizon == "medium":
        # Medium term should favor actionable momentum/trend confirmation.
        medium_terms = ("macd", "rsi", "adx", "sma20", "sma50", "stochastic", "mfi")
        medium_items = [item for item in items if any(term in item.lower() for term in medium_terms)]
        chosen = medium_items[:2] or items[:2]
        return ", ".join(chosen)

    if section == "technical" and horizon == "long":
        # Long term should favor structural trend markers.
        long_terms = ("sma200", "200-day", "golden cross", "long-term uptrend", "long-term downtrend")
        long_items = [item for item in items if any(term in item.lower() for term in long_terms)]
        return ", ".join(long_items[:2])

    if section == "sentiment" and horizon == "medium":
        return ", ".join(items[:1])

    return ", ".join(items)


def _horizon_reason(section: str, horizon: str, summary: str) -> str:
    """Wrap component summaries with horizon-specific framing so each horizon reads differently."""
    if summary in (FUNDAMENTALS_MISSING, TECHNICALS_MISSING):
        return summary
    text = _select_horizon_items(section, horizon, summary)
    if not text:
        return ""

    if section == "technical" and horizon == "short":
        return f"Near-term momentum setup: {text}"
    if section == "sentiment" and horizon == "short":
        return f"News tone (past 7 days): {text}"

    if section == "fundamental" and horizon == "medium":
        return f"Fundamental setup for the next quarter: {text}"
    if section == "technical" and horizon == "medium":
        return f"Trend confirmation over the next few months: {text}"
    if section == "sentiment" and horizon == "medium":
        return f"Sentiment tailwind/headwind for medium term: {text}"

    if section == "fundamental" and horizon == "long":
        return f"Long-horizon business quality and valuation: {text}"
    if section == "technical" and horizon == "long":
        return f"Primary trend structure for 6-12 months: {text}"

    return text


def build_horizon_summaries(
    fundamental: Dict[str, Any], technical: Dict[str, Any], sentiment: Dict[str, Any]
) -> Dict[str, str]:
    """Build the 'Section: reasons | Section: reasons' summary for each horizon."""
    components = {"fundamental": fundamental, "technical": technical, "sentiment": sentiment}
    layout = {
        "short": (("technical", "Technical"), ("sentiment", "Sentiment")),
        "medium": (("fundamental", "Fundamentals"), ("technical", "Technical"), ("sentiment", "Sentiment")),
        "long": (("fundamental", "Fundamentals"), ("technical", "Technical")),
    }

    summaries = {}
    for horizon, sections in layout.items():
        if not has_horizon_data(horizon, fundamental, technical):
            summaries[horizon] = f"{_HORIZON_REQUIRES[horizon][1]}: {NOT_ENOUGH_DATA}"
            continue
        parts = []
        for section, title in sections:
            text = _horizon_reason(section, horizon, components[section].get("summary", ""))
            if text:
                parts.append(f"{title}: {text}")
        summaries[horizon] = " | ".join(parts)
    return summaries
