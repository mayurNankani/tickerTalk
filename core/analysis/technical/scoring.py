"""Regime-conditioned, horizon-specific daily technical scoring and narratives."""

from __future__ import annotations

from typing import List

from core.analysis.technical._horizons import (
    _clamp,
    _lerp,
    _score_long_horizon,
    _score_medium_horizon,
    _score_short_horizon,
    _sr_room_score,
    _volume_confirmation_score,
    _weighted_avg,
    score_to_label,
)
from core.analysis.technical.models import (
    LONG_HISTORY_BARS,
    MIN_BARS_REQUIRED,
    NOT_ENOUGH_DATA,
    HorizonTechnical,
    IndicatorSnapshot,
    LevelStructure,
    RegimeAssessment,
    TechnicalReport,
)
from core.analysis.technical.narratives import (
    _build_setup_label,
    _build_takeaway,
    _collect_drivers,
    _compute_confidence,
)


def score_technical_report(
    *,
    symbol: str,
    indicators: IndicatorSnapshot,
    levels: LevelStructure,
    regime: RegimeAssessment,
) -> TechnicalReport:
    """Build the complete ``TechnicalReport`` from indicators, levels, and regime."""
    if indicators.bar_count < MIN_BARS_REQUIRED or indicators.close is None:
        empty_horizons = {
            h: HorizonTechnical(
                horizon=h,
                score=50.0,
                label="N/A",
                summary=NOT_ENOUGH_DATA,
                drivers=[NOT_ENOUGH_DATA],
            )
            for h in ("short", "medium", "long")
        }
        return TechnicalReport(
            symbol=symbol,
            as_of=indicators.as_of,
            bar_count=indicators.bar_count,
            has_data=False,
            score=50.0,
            label="N/A",
            confidence=0.0,
            setup_label="Insufficient History",
            takeaway=(
                f"{NOT_ENOUGH_DATA} ({indicators.bar_count} valid daily bar(s) available; "
                f"at least {MIN_BARS_REQUIRED} required)."
            ),
            bullish_drivers=[],
            bearish_drivers=[],
            horizons=empty_horizons,
            indicators=indicators,
            levels=levels,
            regime=regime,
            data_notes=[NOT_ENOUGH_DATA],
        )

    short_h = _score_short_horizon(indicators, levels, regime)
    medium_h = _score_medium_horizon(indicators, levels, regime)
    long_h = _score_long_horizon(indicators, levels, regime)

    headline = round(
        _clamp(0.35 * short_h.score + 0.40 * medium_h.score + 0.25 * long_h.score),
        2,
    )
    label = score_to_label(headline, has_data=True)
    confidence = _compute_confidence(indicators)
    range_sr = _sr_room_score(levels, "range") if regime.trend_regime == "range" else None
    setup_label = _build_setup_label(
        regime, levels, headline, has_data=True, sr_room_score=range_sr
    )
    bullish_drivers, bearish_drivers = _collect_drivers(
        indicators, levels, regime, sr_room_score=range_sr
    )
    takeaway = _build_takeaway(symbol, setup_label, regime, levels, indicators)

    data_notes: List[str] = []
    if indicators.bar_count < LONG_HISTORY_BARS:
        data_notes.append(
            f"Limited history ({indicators.bar_count} bars): 200-day SMA unavailable and omitted from scoring."
        )

    return TechnicalReport(
        symbol=symbol,
        as_of=indicators.as_of,
        bar_count=indicators.bar_count,
        has_data=True,
        score=headline,
        label=label,
        confidence=confidence,
        setup_label=setup_label,
        takeaway=takeaway,
        bullish_drivers=bullish_drivers,
        bearish_drivers=bearish_drivers,
        horizons={
            "short": short_h,
            "medium": medium_h,
            "long": long_h,
        },
        indicators=indicators,
        levels=levels,
        regime=regime,
        data_notes=data_notes,
    )


__all__ = [
    "_build_setup_label",
    "_build_takeaway",
    "_clamp",
    "_collect_drivers",
    "_compute_confidence",
    "_lerp",
    "_score_long_horizon",
    "_score_medium_horizon",
    "_score_short_horizon",
    "_sr_room_score",
    "_volume_confirmation_score",
    "_weighted_avg",
    "score_technical_report",
    "score_to_label",
]
