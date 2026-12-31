"""Pure, deterministic daily technical analysis engine.

Entry point: ``analyze_technical(...) -> TechnicalReport``
Adapters/serializers: ``to_legacy_technical_dict(report)`` and ``to_brief_dict(report)``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any, Dict, Optional

from core.analysis.technical.indicators import (
    SECTOR_ETF_MAP,
    BarInput,
    clean_candles,
    compute_indicators,
    reconcile_candles_with_live_price,
    resolve_sector_etf,
)
from core.analysis.technical.levels import attach_invalidation_level, compute_levels
from core.analysis.technical.models import (
    NOT_ENOUGH_DATA,
    ADXState,
    BollingerBands,
    CleanBar,
    DetectedPattern,
    ExpectedMoveBand,
    HorizonTechnical,
    IndicatorSnapshot,
    LevelStructure,
    MACDState,
    MovingAverageState,
    PriceLevel,
    RegimeAssessment,
    RelativeStrengthMetrics,
    RiskFlag,
    TechnicalReport,
    VolumeMetrics,
)
from core.analysis.technical.patterns import detect_patterns
from core.analysis.technical.regime import DateLike, assess_regime
from core.analysis.technical.scoring import score_technical_report


def _round_opt(value: Optional[float], ndigits: int = 4) -> Optional[float]:
    if value is None:
        return None
    return round(value, ndigits)


def analyze_technical(
    candles: Optional[Sequence[BarInput]],
    *,
    symbol: str = "",
    spy_candles: Optional[Sequence[BarInput]] = None,
    sector_candles: Optional[Sequence[BarInput]] = None,
    vix_candles: Optional[Sequence[BarInput]] = None,
    sector: Optional[str] = None,
    sector_etf: Optional[str] = None,
    next_earnings_date: DateLike = None,
) -> TechnicalReport:
    """Run the pure deterministic daily technical analysis pipeline.

    Args:
        candles: Sequence of daily ``Candle`` (or ``CleanBar``) records.
        symbol: Ticker symbol for labeling narratives.
        spy_candles: Optional SPY daily candles for relative strength & market regime.
        sector_candles: Optional sector ETF daily candles for sector relative strength.
        vix_candles: Optional ``^VIX`` daily candles for market volatility regime.
        sector: Optional Yahoo Finance sector string (mapped via ``SECTOR_ETF_MAP``).
        sector_etf: Optional explicit sector ETF ticker override.
        next_earnings_date: Optional upcoming earnings date (date, datetime, or YYYY-MM-DD).

    Returns:
        ``TechnicalReport`` with indicators, levels, regime, risk flags, and
        horizon-specific scores.
    """
    bars = clean_candles(candles)
    spy_bars = clean_candles(spy_candles) if spy_candles else None
    sector_bars = clean_candles(sector_candles) if sector_candles else None
    vix_bars = clean_candles(vix_candles) if vix_candles else None

    indicators = compute_indicators(
        bars,
        spy_candles=spy_bars,
        sector_candles=sector_bars,
        sector=sector,
        sector_etf=sector_etf,
    )
    levels = compute_levels(bars, indicators)
    regime = assess_regime(
        bars,
        indicators,
        levels,
        spy_candles=spy_bars,
        vix_candles=vix_bars,
        next_earnings_date=next_earnings_date,
    )
    levels = attach_invalidation_level(
        levels,
        indicators.close,
        indicators.atr_14,
        regime.trend_regime,
    )
    report = score_technical_report(
        symbol=symbol.strip().upper() if symbol else "",
        indicators=indicators,
        levels=levels,
        regime=regime,
    )
    patterns = detect_patterns(bars, indicators, levels, regime)
    return replace(report, patterns=patterns)


def to_legacy_technical_dict(report: TechnicalReport) -> Dict[str, Any]:
    """Convert a ``TechnicalReport`` into the legacy-compatible technical dict contract."""
    ind = report.indicators
    lv = report.levels
    rs_spy = ind.rs_spy
    rs_sec = ind.rs_sector

    flat_indicators: Dict[str, Optional[float]] = {
        "current_price": _round_opt(ind.close, 4),
        "price_change_1d_pct": _round_opt(ind.price_change_1d_pct, 2),
        "return_5d_pct": _round_opt(ind.return_5d_pct, 2),
        "return_20d_pct": _round_opt(ind.return_20d_pct, 2),
        "rsi": _round_opt(ind.rsi_14, 2),
        "macd": _round_opt(ind.macd.macd_line, 4),
        "macd_signal": _round_opt(ind.macd.signal_line, 4),
        "macd_histogram": _round_opt(ind.macd.histogram, 4),
        "adx": _round_opt(ind.adx.adx, 2),
        "plus_di": _round_opt(ind.adx.plus_di, 2),
        "minus_di": _round_opt(ind.adx.minus_di, 2),
        "atr": _round_opt(ind.atr_14, 4),
        "atr_pct": _round_opt(ind.atr_pct, 2),
        "realized_vol_20d": _round_opt(ind.realized_vol_20d, 2),
        "vol_percentile": _round_opt(ind.vol_percentile, 1),
        "bb_upper": _round_opt(ind.bollinger.upper, 4),
        "bb_middle": _round_opt(ind.bollinger.middle, 4),
        "bb_lower": _round_opt(ind.bollinger.lower, 4),
        "bb_width": _round_opt(ind.bollinger.width, 4),
        "bb_percent_b": _round_opt(ind.bollinger.percent_b, 4),
        "rvol": _round_opt(ind.volume.rvol, 2),
        "rvol_5d": _round_opt(ind.volume.rvol_5d, 2),
        "obv_slope_pct": _round_opt(ind.volume.obv_slope_pct, 2),
        "up_down_volume_ratio": _round_opt(ind.volume.up_down_volume_ratio, 2),
        "sma_20": _round_opt(ind.sma_20, 4),
        "ema_20": _round_opt(ind.ema_20, 4),
        "sma_50": _round_opt(ind.sma_50, 4),
        "sma_200": _round_opt(ind.sma_200, 4),
        "sma_20_slope_pct": _round_opt(ind.sma_20_slope_pct, 2),
        "sma_50_slope_pct": _round_opt(ind.sma_50_slope_pct, 2),
        "sma_200_slope_pct": _round_opt(ind.sma_200_slope_pct, 2),
        "high_52w": lv.high_52w,
        "low_52w": lv.low_52w,
        "pct_from_52w_high": lv.pct_from_52w_high,
        "range_52w_position": lv.range_52w_position,
        "rs_spy_1m": _round_opt(rs_spy.rs_1m, 2) if rs_spy else None,
        "rs_spy_3m": _round_opt(rs_spy.rs_3m, 2) if rs_spy else None,
        "rs_spy_6m": _round_opt(rs_spy.rs_6m, 2) if rs_spy else None,
        "rs_spy_12_1m": _round_opt(rs_spy.rs_12_1m, 2) if rs_spy else None,
        "rs_sector_1m": _round_opt(rs_sec.rs_1m, 2) if rs_sec else None,
        "rs_sector_3m": _round_opt(rs_sec.rs_3m, 2) if rs_sec else None,
        "rs_sector_6m": _round_opt(rs_sec.rs_6m, 2) if rs_sec else None,
        "rs_sector_12_1m": _round_opt(rs_sec.rs_12_1m, 2) if rs_sec else None,
    }

    horizon_scores = {h: report.horizons[h].score for h in ("short", "medium", "long")}
    horizon_summaries = {h: report.horizons[h].summary for h in ("short", "medium", "long")}
    horizon_drivers = {h: list(report.horizons[h].drivers) for h in ("short", "medium", "long")}

    return {
        "score": report.score,
        "label": report.label,
        "summary": report.takeaway if report.has_data else NOT_ENOUGH_DATA,
        "confidence": report.confidence,
        "has_data": report.has_data,
        "horizon_scores": horizon_scores,
        "horizon_summaries": horizon_summaries,
        "horizon_drivers": horizon_drivers,
        "indicators": flat_indicators,
        "technical_report": report.to_dict(),
    }


def _compact_level(level: PriceLevel) -> Dict[str, Any]:
    return {
        "price": level.price,
        "label": level.label,
        "distance_pct": level.distance_pct,
        "distance_atr": level.distance_atr,
    }


def _compact_rs(rs: Optional[RelativeStrengthMetrics]) -> Optional[Dict[str, Any]]:
    if rs is None:
        return None
    return {
        "benchmark": rs.benchmark,
        "rs_1m": _round_opt(rs.rs_1m, 2),
        "rs_3m": _round_opt(rs.rs_3m, 2),
        "rs_6m": _round_opt(rs.rs_6m, 2),
        "rs_12_1m": _round_opt(rs.rs_12_1m, 2),
        "rs_ratio_above_sma50": rs.rs_ratio_above_sma50,
    }


def to_brief_dict(report: TechnicalReport) -> Dict[str, Any]:
    """Build a compact, LLM-friendly plain dictionary of the technical setup."""
    lv = report.levels
    reg = report.regime
    ind = report.indicators

    expected_move: Dict[str, Optional[Dict[str, Any]]] = {
        "1d": (
            {
                "move_abs": lv.expected_move_1d.move_abs,
                "move_pct": lv.expected_move_1d.move_pct,
                "lower": lv.expected_move_1d.lower,
                "upper": lv.expected_move_1d.upper,
            }
            if lv.expected_move_1d
            else None
        ),
        "1w": (
            {
                "move_abs": lv.expected_move_1w.move_abs,
                "move_pct": lv.expected_move_1w.move_pct,
                "lower": lv.expected_move_1w.lower,
                "upper": lv.expected_move_1w.upper,
            }
            if lv.expected_move_1w
            else None
        ),
    }

    moving_averages: Dict[str, Dict[str, Any]] = {}
    for name, ma in lv.moving_averages.items():
        if ma.value is not None:
            moving_averages[name] = {
                "value": ma.value,
                "distance_pct": ma.distance_pct,
                "distance_atr": ma.distance_atr,
                "slope_pct": ma.slope_pct,
                "above": ma.above,
            }

    return {
        "symbol": report.symbol,
        "as_of": report.as_of,
        "has_data": report.has_data,
        "bar_count": report.bar_count,
        "close": _round_opt(ind.close, 4),
        "score": report.score,
        "label": report.label,
        "confidence": report.confidence,
        "setup_label": report.setup_label,
        "takeaway": report.takeaway,
        "regime": {
            "trend": reg.trend_regime,
            "volatility": reg.volatility_regime,
            "extension": reg.extension_state,
            "market": reg.market_regime,
            "vix_level": reg.vix_level,
        },
        "horizon_scores": {h: report.horizons[h].score for h in ("short", "medium", "long")},
        "horizon_labels": {h: report.horizons[h].label for h in ("short", "medium", "long")},
        "supports": [_compact_level(s) for s in lv.supports],
        "resistances": [_compact_level(r) for r in lv.resistances],
        "moving_averages": moving_averages,
        "expected_move": expected_move,
        "invalidation_level": (
            _compact_level(lv.invalidation_level) if lv.invalidation_level else None
        ),
        "relative_strength": {
            "spy": _compact_rs(ind.rs_spy),
            "sector": _compact_rs(ind.rs_sector),
            "sector_etf": ind.sector_etf,
        },
        "risk_flags": [
            {
                "code": f.code,
                "severity": f.severity,
                "label": f.label,
                "detail": f.detail,
            }
            for f in reg.risk_flags
        ],
        "patterns": [asdict(p) for p in report.patterns],
        "bullish_drivers": list(report.bullish_drivers),
        "bearish_drivers": list(report.bearish_drivers),
    }


__all__ = [
    "ADXState",
    "BollingerBands",
    "CleanBar",
    "DetectedPattern",
    "ExpectedMoveBand",
    "HorizonTechnical",
    "IndicatorSnapshot",
    "LevelStructure",
    "MACDState",
    "MovingAverageState",
    "NOT_ENOUGH_DATA",
    "PriceLevel",
    "RegimeAssessment",
    "RelativeStrengthMetrics",
    "RiskFlag",
    "SECTOR_ETF_MAP",
    "TechnicalReport",
    "VolumeMetrics",
    "analyze_technical",
    "detect_patterns",
    "reconcile_candles_with_live_price",
    "resolve_sector_etf",
    "to_brief_dict",
    "to_legacy_technical_dict",
]
