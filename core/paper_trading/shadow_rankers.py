"""Pure, deterministic shadow rankers for TickerTradeLab evaluation.

Shadow rankers are recorded into ``shadow_scores`` via ``strategy.evaluate_entries`` and
never influence live selection, sizing, exits, or risk guardrails. All parameters below
are interpretable starting points for forward-only shadow screening, not fitted weights.

Pure domain module: zero I/O, no clock reads, and no external dependencies.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from core.paper_trading import constants as c
from core.paper_trading.features import FEATURE_SCHEMA_VERSION, Features
from core.paper_trading.ranking import Ranker, RuleRanker

# BalancedMomentumPullbackRanker parameters.
OVEREXTENSION_VOL_MULTIPLE = 1.5
OVEREXTENSION_PENALTY_WEIGHT = 1.0

# VwapPullbackContrastRanker parameters.
PULLBACK_MIN_VWAP_DISTANCE = 0.0
PULLBACK_MAX_VWAP_DISTANCE = 0.006
PULLBACK_TARGET_VWAP_DISTANCE = 0.003
PULLBACK_MOMENTUM_CAP = 0.015
PULLBACK_VOL_Z_WEIGHT = 0.5
PULLBACK_VOL_Z_CLIP = 3.0

# DailyContextOverlayShadowRanker parameters (prior-day T-1 overlay).
TREND_UPTREND_MULTIPLIER = 1.15
TREND_DOWNTREND_MULTIPLIER = 0.80
RS_SPY_3M_MAX_ADJUSTMENT = 0.10
RS_SPY_3M_SCALE = 2.0
ATR_HIGH_THRESHOLD = 0.04
ATR_PENALTY_SLOPE = 5.0
ATR_MIN_MULTIPLIER = 0.80
EARNINGS_SOON_MULTIPLIER = 0.70
CONTEXT_MULTIPLIER_MIN = 0.50
CONTEXT_MULTIPLIER_MAX = 1.35


@dataclass(frozen=True)
class DailyContextSnapshot:
    """Read-only prior-day (T-1) daily context for a symbol.

    ``as_of_date`` must be strictly earlier than ``Features.session_date`` (ISO
    ``YYYY-MM-DD``) to guarantee no same-day or future lookahead.
    """

    symbol: str
    as_of_date: str
    trend_regime: str
    rs_spy_3m: float | None = None
    atr_pct: float | None = None
    earnings_soon: bool = False


DailyContextProvider = (
    Mapping[str, DailyContextSnapshot] | Callable[[], Mapping[str, DailyContextSnapshot]]
)


def _expected_30m_volatility(row: Features) -> float:
    return max(row.volatility, c.RANK_VOLATILITY_FLOOR) * math.sqrt(c.MOMENTUM_WINDOW_MINUTES)


def _cross_sectional_zscores(values: Mapping[str, float]) -> dict[str, float]:
    """Population z-scores across symbols; returns 0.0 when fewer than 2 or zero spread."""
    if not values:
        return {}
    ordered_keys = sorted(values)
    nums = [values[key] for key in ordered_keys]
    n = len(nums)
    if n < 2:
        return {key: 0.0 for key in ordered_keys}
    mean = sum(nums) / n
    variance = sum((value - mean) ** 2 for value in nums) / n
    std = math.sqrt(variance)
    if std <= c.EPSILON:
        return {key: 0.0 for key in ordered_keys}
    return {key: (values[key] - mean) / std for key in ordered_keys}


def _is_prior_day(as_of_date: str, session_date: str) -> bool:
    """Return True iff ``as_of_date`` is a valid ISO date strictly before ``session_date``."""
    try:
        return date.fromisoformat(as_of_date) < date.fromisoformat(session_date)
    except (TypeError, ValueError):
        return False


def daily_context_multiplier(
    snapshot: DailyContextSnapshot | None,
    *,
    symbol: str,
    session_date: str,
) -> float:
    """Deterministic multiplier from a validated T-1 daily snapshot; 1.0 if missing/invalid."""
    if snapshot is None:
        return 1.0
    if snapshot.symbol != symbol or not _is_prior_day(snapshot.as_of_date, session_date):
        return 1.0

    multiplier = 1.0
    regime = (snapshot.trend_regime or "").strip().lower()
    if regime == "uptrend":
        multiplier *= TREND_UPTREND_MULTIPLIER
    elif regime == "downtrend":
        multiplier *= TREND_DOWNTREND_MULTIPLIER

    if snapshot.rs_spy_3m is not None and math.isfinite(snapshot.rs_spy_3m):
        rs_adj = max(
            -RS_SPY_3M_MAX_ADJUSTMENT,
            min(RS_SPY_3M_MAX_ADJUSTMENT, RS_SPY_3M_SCALE * snapshot.rs_spy_3m),
        )
        multiplier *= 1.0 + rs_adj

    if (
        snapshot.atr_pct is not None
        and math.isfinite(snapshot.atr_pct)
        and snapshot.atr_pct > ATR_HIGH_THRESHOLD
    ):
        atr_mult = max(
            ATR_MIN_MULTIPLIER,
            1.0 - ATR_PENALTY_SLOPE * (snapshot.atr_pct - ATR_HIGH_THRESHOLD),
        )
        multiplier *= atr_mult

    if snapshot.earnings_soon:
        multiplier *= EARNINGS_SOON_MULTIPLIER

    return max(CONTEXT_MULTIPLIER_MIN, min(CONTEXT_MULTIPLIER_MAX, multiplier))


class VwapDistanceOverVolatilityRanker:
    """Session VWAP distance normalized by expected 30-minute volatility."""

    ranker_id = "shadow-vwap-over-vol-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        scores: dict[str, float] = {}
        for row in rows:
            if row.vwap_distance is None or not math.isfinite(row.vwap_distance):
                continue
            expected_vol = _expected_30m_volatility(row)
            value = row.vwap_distance / expected_vol
            if math.isfinite(value):
                scores[row.symbol] = value
        return scores


class BalancedMomentumPullbackRanker:
    """Cross-sectional vol-adjusted 30m momentum minus VWAP overextension penalty."""

    ranker_id = "shadow-balanced-mom-vwap-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        valid_rows: list[Features] = []
        vol_adj_mom: dict[str, float] = {}
        expected_vols: dict[str, float] = {}
        for row in rows:
            if (
                row.vwap_distance is None
                or not math.isfinite(row.vwap_distance)
                or not math.isfinite(row.return_30m)
                or not math.isfinite(row.volatility)
            ):
                continue
            expected_vol = _expected_30m_volatility(row)
            mom = row.return_30m / expected_vol
            if not math.isfinite(mom):
                continue
            valid_rows.append(row)
            vol_adj_mom[row.symbol] = mom
            expected_vols[row.symbol] = expected_vol

        mom_z = _cross_sectional_zscores(vol_adj_mom)
        scores: dict[str, float] = {}
        for row in valid_rows:
            vwap_vol_ratio = row.vwap_distance / expected_vols[row.symbol]  # type: ignore[operator]
            excess_extension = max(0.0, vwap_vol_ratio - OVEREXTENSION_VOL_MULTIPLE)
            penalty = OVEREXTENSION_PENALTY_WEIGHT * excess_extension
            value = mom_z[row.symbol] - penalty
            if math.isfinite(value):
                scores[row.symbol] = value
        return scores


class VwapPullbackContrastRanker:
    """Contrast baseline favoring smooth, positive-momentum names modestly above VWAP."""

    ranker_id = "shadow-vwap-pullback-contrast-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        valid_rows: list[Features] = []
        neg_log_vol: dict[str, float] = {}
        for row in rows:
            if (
                row.vwap_distance is None
                or not math.isfinite(row.vwap_distance)
                or not math.isfinite(row.return_30m)
                or not math.isfinite(row.volatility)
            ):
                continue
            vol = max(row.volatility, c.RANK_VOLATILITY_FLOOR)
            valid_rows.append(row)
            neg_log_vol[row.symbol] = -math.log(vol)

        low_vol_z = _cross_sectional_zscores(neg_log_vol)
        scores: dict[str, float] = {}
        half_band = PULLBACK_TARGET_VWAP_DISTANCE
        for row in valid_rows:
            dist = row.vwap_distance
            assert dist is not None
            if dist <= PULLBACK_MIN_VWAP_DISTANCE:
                band_score = -abs(dist) / half_band
            elif dist <= PULLBACK_MAX_VWAP_DISTANCE:
                band_score = 1.0 - 0.5 * abs(dist - PULLBACK_TARGET_VWAP_DISTANCE) / half_band
            else:
                band_score = 0.5 - (dist - PULLBACK_MAX_VWAP_DISTANCE) / half_band

            if row.return_30m > 0.0:
                mom_score = 1.0 + min(row.return_30m, PULLBACK_MOMENTUM_CAP) / PULLBACK_MOMENTUM_CAP
            else:
                mom_score = (
                    -1.0 + max(row.return_30m, -PULLBACK_MOMENTUM_CAP) / PULLBACK_MOMENTUM_CAP
                )

            clipped_vol_z = max(
                -PULLBACK_VOL_Z_CLIP,
                min(PULLBACK_VOL_Z_CLIP, low_vol_z[row.symbol]),
            )
            value = band_score + mom_score + PULLBACK_VOL_Z_WEIGHT * clipped_vol_z
            if math.isfinite(value):
                scores[row.symbol] = value
        return scores


class DailyContextOverlayShadowRanker:
    """Wraps RuleRanker with a deterministic prior-day (T-1) daily-context multiplier.

    When daily context is empty, missing for a symbol, or not strictly prior-day
    (``as_of_date < session_date``), falls back cleanly to a neutral ``1.0`` multiplier.
    """

    ranker_id = "shadow-daily-context-mom-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def __init__(self, daily_context: DailyContextProvider | None = None):
        self._daily_context = daily_context
        self._base_ranker = RuleRanker()

    def _resolve_context(self) -> Mapping[str, DailyContextSnapshot]:
        if self._daily_context is None:
            return {}
        if callable(self._daily_context):
            resolved = self._daily_context()
            return resolved if resolved is not None else {}
        return self._daily_context

    def score(self, rows: Sequence[Features]) -> Mapping[str, float]:
        base_scores = self._base_ranker.score(rows)
        context = self._resolve_context()
        scores: dict[str, float] = {}
        for row in rows:
            base = base_scores.get(row.symbol)
            if base is None or not math.isfinite(base):
                continue
            multiplier = daily_context_multiplier(
                context.get(row.symbol),
                symbol=row.symbol,
                session_date=row.session_date,
            )
            # Keep monotonicity for both positive and negative base scores.
            adjusted = base * multiplier if base >= 0.0 else base / multiplier
            if math.isfinite(adjusted):
                scores[row.symbol] = adjusted
        return scores


def default_shadow_rankers(
    daily_context_provider: DailyContextProvider | None = None,
) -> tuple[Ranker, ...]:
    """Return the default shadow rankers for forward-only paper-trading evaluation."""
    rankers: list[Ranker] = [
        VwapDistanceOverVolatilityRanker(),
        BalancedMomentumPullbackRanker(),
        VwapPullbackContrastRanker(),
    ]
    if daily_context_provider is not None:
        rankers.append(DailyContextOverlayShadowRanker(daily_context_provider))
    return tuple(rankers)


__all__ = [
    "BalancedMomentumPullbackRanker",
    "DailyContextOverlayShadowRanker",
    "DailyContextProvider",
    "DailyContextSnapshot",
    "VwapDistanceOverVolatilityRanker",
    "VwapPullbackContrastRanker",
    "daily_context_multiplier",
    "default_shadow_rankers",
]
