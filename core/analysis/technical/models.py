"""Pure domain models for the daily technical analysis engine.

All models use Python stdlib dataclasses only and serialize cleanly to JSON
via ``dataclasses.asdict`` without any third-party dependencies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional

NOT_ENOUGH_DATA = "Not enough data to rate this horizon"
MIN_BARS_REQUIRED = 50
LONG_HISTORY_BARS = 200


@dataclass(frozen=True, slots=True)
class CleanBar:
    """Validated, chronologically sortable OHLCV bar."""

    timestamp: datetime
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: Optional[float] = None


@dataclass(frozen=True, slots=True)
class BollingerBands:
    """Bollinger Bands state including bandwidth squeeze detection."""

    upper: Optional[float] = None
    middle: Optional[float] = None
    lower: Optional[float] = None
    width: Optional[float] = None
    percent_b: Optional[float] = None
    is_squeeze: bool = False
    width_percentile: Optional[float] = None


@dataclass(frozen=True, slots=True)
class MACDState:
    """MACD line, signal line, histogram, and recent histogram slope."""

    macd_line: Optional[float] = None
    signal_line: Optional[float] = None
    histogram: Optional[float] = None
    histogram_slope: Optional[float] = None
    histogram_direction: str = "unknown"  # "rising" | "falling" | "flat" | "unknown"


@dataclass(frozen=True, slots=True)
class ADXState:
    """Wilder ADX and directional movement indicators (+DI / -DI)."""

    adx: Optional[float] = None
    plus_di: Optional[float] = None
    minus_di: Optional[float] = None


@dataclass(frozen=True, slots=True)
class VolumeMetrics:
    """Volume confirmation metrics over trailing 20-day window."""

    rvol: Optional[float] = None
    rvol_5d: Optional[float] = None
    obv_slope_pct: Optional[float] = None
    obv_trend: str = "unknown"  # "rising" | "falling" | "flat" | "unknown"
    up_down_volume_ratio: Optional[float] = None
    avg_volume_20d: Optional[float] = None


@dataclass(frozen=True, slots=True)
class RelativeStrengthMetrics:
    """Calendar-date-aligned excess return and RS ratio trend vs a benchmark."""

    benchmark: str
    rs_1m: Optional[float] = None
    rs_3m: Optional[float] = None
    rs_6m: Optional[float] = None
    rs_12_1m: Optional[float] = None
    rs_ratio_above_sma50: Optional[bool] = None
    aligned_bars: int = 0


@dataclass(frozen=True, slots=True)
class IndicatorSnapshot:
    """Complete snapshot of computed daily technical indicators."""

    bar_count: int
    as_of: Optional[str] = None
    close: Optional[float] = None
    price_change_1d_pct: Optional[float] = None
    return_5d_pct: Optional[float] = None
    return_20d_pct: Optional[float] = None
    sma_20: Optional[float] = None
    ema_20: Optional[float] = None
    sma_50: Optional[float] = None
    sma_200: Optional[float] = None
    sma_20_slope_pct: Optional[float] = None
    ema_20_slope_pct: Optional[float] = None
    sma_50_slope_pct: Optional[float] = None
    sma_200_slope_pct: Optional[float] = None
    rsi_14: Optional[float] = None
    atr_14: Optional[float] = None
    atr_pct: Optional[float] = None
    realized_vol_20d: Optional[float] = None
    vol_percentile: Optional[float] = None
    adx: ADXState = field(default_factory=ADXState)
    macd: MACDState = field(default_factory=MACDState)
    bollinger: BollingerBands = field(default_factory=BollingerBands)
    volume: VolumeMetrics = field(default_factory=VolumeMetrics)
    rs_spy: Optional[RelativeStrengthMetrics] = None
    rs_sector: Optional[RelativeStrengthMetrics] = None
    sector_etf: Optional[str] = None


@dataclass(frozen=True, slots=True)
class PriceLevel:
    """Structural support, resistance, or technical invalidation reference level."""

    price: float
    kind: str  # "support" | "resistance" | "invalidation"
    label: str
    distance_pct: float  # signed: (level - close) / close * 100
    distance_atr: Optional[float]  # signed: (level - close) / atr
    strength: float = 1.0


@dataclass(frozen=True, slots=True)
class MovingAverageState:
    """Exact moving average value, distance from price, slope, and side."""

    name: str
    value: Optional[float] = None
    distance_pct: Optional[float] = None  # signed: (close - ma) / ma * 100
    distance_atr: Optional[float] = None  # signed: (close - ma) / atr
    slope_pct: Optional[float] = None
    above: Optional[bool] = None


@dataclass(frozen=True, slots=True)
class ExpectedMoveBand:
    """ATR-based statistical range estimate for educational volatility framing."""

    horizon: str  # "1d" | "1w"
    atr_multiple: float
    move_abs: float
    move_pct: float
    lower: float
    upper: float


@dataclass(frozen=True, slots=True)
class LevelStructure:
    """Structural price levels, moving averages, 52w position, and invalidation."""

    supports: List[PriceLevel] = field(default_factory=list)
    resistances: List[PriceLevel] = field(default_factory=list)
    moving_averages: Dict[str, MovingAverageState] = field(default_factory=dict)
    expected_move_1d: Optional[ExpectedMoveBand] = None
    expected_move_1w: Optional[ExpectedMoveBand] = None
    high_52w: Optional[float] = None
    low_52w: Optional[float] = None
    pct_from_52w_high: Optional[float] = None
    range_52w_position: Optional[float] = None
    invalidation_level: Optional[PriceLevel] = None


@dataclass(frozen=True, slots=True)
class RiskFlag:
    """Explicit risk or context warning surfaced alongside the technical view."""

    code: str
    severity: str  # "info" | "caution" | "warning"
    label: str
    detail: str


@dataclass(frozen=True, slots=True)
class RegimeAssessment:
    """Market, trend, volatility, and extension classification with risk flags."""

    trend_regime: str  # "uptrend" | "downtrend" | "range" | "transition"
    volatility_regime: str  # "low" | "normal" | "elevated" | "high"
    extension_state: str  # "stretched_high" | "extended_low" | "pullback_in_uptrend" | "bounce_in_downtrend" | "neutral"
    market_regime: str  # "risk_on" | "cautious" | "risk_off" | "unknown"
    vix_level: Optional[float] = None
    spy_above_sma200: Optional[bool] = None
    spy_sma50_slope_pct: Optional[float] = None
    risk_flags: List[RiskFlag] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class HorizonTechnical:
    """Horizon-specific technical score, rating label, summary, and drivers."""

    horizon: str  # "short" | "medium" | "long"
    score: float
    label: str
    summary: str
    drivers: List[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DetectedPattern:
    """Observational chart or price-action pattern detected from daily OHLCV bars."""

    code: str
    name: str
    bias: str  # "bullish" | "bearish" | "neutral"
    category: str  # "continuation" | "breakout" | "reversal" | "volatility" | "risk"
    strength: str  # "emerging" | "confirmed"
    detail: str
    reference_level: Optional[float] = None


@dataclass(frozen=True, slots=True)
class TechnicalReport:
    """Complete deterministic daily technical analysis report."""

    symbol: str
    as_of: Optional[str]
    bar_count: int
    has_data: bool
    score: float
    label: str
    confidence: float
    setup_label: str
    takeaway: str
    bullish_drivers: List[str]
    bearish_drivers: List[str]
    horizons: Dict[str, HorizonTechnical]
    indicators: IndicatorSnapshot
    levels: LevelStructure
    regime: RegimeAssessment
    data_notes: List[str] = field(default_factory=list)
    patterns: List[DetectedPattern] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable plain dictionary representation."""
        return asdict(self)
