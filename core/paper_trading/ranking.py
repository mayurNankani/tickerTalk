"""Deterministic cross-sectional ranking and the seam for a future shadow ranker.

Selection order always comes from ``RuleRanker``. Other rankers can only be passed to
``strategy.evaluate_entries`` as shadow rankers: their scores are recorded and never
reach selection, sizing or risk checks. No ML model exists here.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from core.paper_trading import constants as c
from core.paper_trading.features import FEATURE_SCHEMA_VERSION, Features


class Ranker(Protocol):
    ranker_id: str
    feature_schema_version: str

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        """Map symbol to score; higher ranks first."""
        ...


class RuleRanker:
    """30-minute return divided by the volatility expected over 30 minutes."""

    ranker_id = "rule-momentum-over-volatility-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        scale = math.sqrt(c.MOMENTUM_WINDOW_MINUTES)
        return {
            row.symbol: row.return_30m / (max(row.volatility, c.RANK_VOLATILITY_FLOOR) * scale)
            for row in rows
        }


@dataclass(frozen=True)
class Ranked:
    symbol: str
    rank: int
    score: float


def rank(rows: Sequence[Features], ranker: Ranker) -> tuple[Ranked, ...]:
    """Rank all rows together: score descending, then ticker. Non-finite scores are dropped."""
    if ranker.feature_schema_version != FEATURE_SCHEMA_VERSION:
        raise ValueError("Ranker feature schema does not match the current feature schema.")
    ordered_rows = tuple(sorted(rows, key=lambda row: row.symbol))
    scores = ranker.score(ordered_rows)
    scored = [
        (row.symbol, float(scores[row.symbol]))
        for row in ordered_rows
        if row.symbol in scores and math.isfinite(scores[row.symbol])
    ]
    scored.sort(key=lambda item: (-item[1], item[0]))
    return tuple(
        Ranked(symbol, position, score) for position, (symbol, score) in enumerate(scored, start=1)
    )
