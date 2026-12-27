"""Pure domain models for US broad-market pulse and regime posture.

Stdlib only — zero external I/O or third-party dependencies.
All dataclasses are frozen and slotted, with strict JSON-serializable ``.to_dict()``
methods that normalize NaN/inf floats to ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
import math
from typing import Any, Dict, List, Optional


def _sanitize_json(value: Any) -> Any:
    """Recursively convert values into strict JSON-serializable primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _sanitize_json(value.to_dict())
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _sanitize_json(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(k): _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(v) for v in value]
    if hasattr(value, "isoformat") and callable(value.isoformat):
        return value.isoformat()
    return str(value)


@dataclass(frozen=True, slots=True)
class MarketSessionInfo:
    """Current US equity market session status and timing metadata."""

    state: str  # "pre_market" | "regular" | "after_hours" | "closed"
    label: str
    is_open: bool
    as_of_et: str
    last_completed_session_date: Optional[str] = None
    delay_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "state": self.state,
                "label": self.label,
                "is_open": self.is_open,
                "as_of_et": self.as_of_et,
                "last_completed_session_date": self.last_completed_session_date,
                "delay_note": self.delay_note,
            }
        )


@dataclass(frozen=True, slots=True)
class IndexQuoteSnapshot:
    """Snapshot of a major US market index."""

    symbol: str
    name: str
    price: Optional[float] = None
    change_abs: Optional[float] = None
    change_pct: Optional[float] = None
    day_high: Optional[float] = None
    day_low: Optional[float] = None
    range_position: Optional[float] = None  # 0.0..100.0 intraday position

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "symbol": self.symbol,
                "name": self.name,
                "price": self.price,
                "change_abs": self.change_abs,
                "change_pct": self.change_pct,
                "day_high": self.day_high,
                "day_low": self.day_low,
                "range_position": self.range_position,
            }
        )


@dataclass(frozen=True, slots=True)
class BenchmarkVolumeSnapshot:
    """Liquid ETF benchmark volume, intraday pacing, and trend alignment snapshot."""

    symbol: str
    price: Optional[float] = None
    change_pct: Optional[float] = None
    current_volume: Optional[float] = None
    avg_20d_completed_volume: Optional[float] = None
    raw_rvol: Optional[float] = None
    paced_rvol: Optional[float] = None
    pace_fraction: Optional[float] = None
    band: str = "Unavailable"
    caveat: Optional[str] = None
    above_sma20: Optional[bool] = None
    above_sma50: Optional[bool] = None
    above_sma200: Optional[bool] = None
    sma50_slope_pct: Optional[float] = None
    dist_sma20_atr: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "symbol": self.symbol,
                "price": self.price,
                "change_pct": self.change_pct,
                "current_volume": self.current_volume,
                "avg_20d_completed_volume": self.avg_20d_completed_volume,
                "raw_rvol": self.raw_rvol,
                "paced_rvol": self.paced_rvol,
                "pace_fraction": self.pace_fraction,
                "band": self.band,
                "caveat": self.caveat,
                "above_sma20": self.above_sma20,
                "above_sma50": self.above_sma50,
                "above_sma200": self.above_sma200,
                "sma50_slope_pct": self.sma50_slope_pct,
                "dist_sma20_atr": self.dist_sma20_atr,
            }
        )


@dataclass(frozen=True, slots=True)
class CompositeVolumeSummary:
    """Composite broad-market participation across liquid ETF proxies (SPY/QQQ/IWM)."""

    composite_paced_rvol: Optional[float] = None
    composite_raw_rvol: Optional[float] = None
    band: str = "Unavailable"
    direction_context: str = ""
    caveat: Optional[str] = None
    components: List[BenchmarkVolumeSnapshot] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "composite_paced_rvol": self.composite_paced_rvol,
                "composite_raw_rvol": self.composite_raw_rvol,
                "band": self.band,
                "direction_context": self.direction_context,
                "caveat": self.caveat,
                "components": [c.to_dict() for c in self.components],
            }
        )


@dataclass(frozen=True, slots=True)
class VolatilityRatesSnapshot:
    """Implied volatility (^VIX) and 10Y Treasury yield (^TNX) context."""

    vix_level: Optional[float] = None
    vix_change_abs: Optional[float] = None
    vix_change_pct: Optional[float] = None
    vix_band: str = "Unavailable"
    tnx_yield_pct: Optional[float] = None
    tnx_change_bps: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "vix_level": self.vix_level,
                "vix_change_abs": self.vix_change_abs,
                "vix_change_pct": self.vix_change_pct,
                "vix_band": self.vix_band,
                "tnx_yield_pct": self.tnx_yield_pct,
                "tnx_change_bps": self.tnx_change_bps,
            }
        )


@dataclass(frozen=True, slots=True)
class SectorPerformance:
    """Single SPDR sector ETF performance entry."""

    symbol: str
    sector: str
    price: Optional[float] = None
    change_pct: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "symbol": self.symbol,
                "sector": self.sector,
                "price": self.price,
                "change_pct": self.change_pct,
            }
        )


@dataclass(frozen=True, slots=True)
class SectorBreadthSnapshot:
    """11-sector breadth, leaders/laggards, cyclical vs defensive tilt, and RSP-SPY spread."""

    advancing_count: int = 0
    total_count: int = 0
    leaders: List[SectorPerformance] = field(default_factory=list)
    laggards: List[SectorPerformance] = field(default_factory=list)
    cyclical_avg_pct: Optional[float] = None
    defensive_avg_pct: Optional[float] = None
    rotation_tilt: str = "Unavailable"
    rsp_spy_spread_pct: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "advancing_count": self.advancing_count,
                "total_count": self.total_count,
                "leaders": [s.to_dict() for s in self.leaders],
                "laggards": [s.to_dict() for s in self.laggards],
                "cyclical_avg_pct": self.cyclical_avg_pct,
                "defensive_avg_pct": self.defensive_avg_pct,
                "rotation_tilt": self.rotation_tilt,
                "rsp_spy_spread_pct": self.rsp_spy_spread_pct,
            }
        )


@dataclass(frozen=True, slots=True)
class MarketRegimePosture:
    """4-pillar synthesized US market regime posture."""

    regime_code: str  # "risk_on" | "cautious" | "risk_off"
    regime_label: str  # "Constructive / Risk-On" | "Mixed / Cautious" | "Defensive / Risk-Off"
    pill_label: str  # "Risk-On" | "Cautious" | "Risk-Off"
    pillar_scores: Dict[str, Optional[float]] = field(default_factory=dict)
    supporting_signals: List[str] = field(default_factory=list)
    cautionary_signals: List[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "regime_code": self.regime_code,
                "regime_label": self.regime_label,
                "pill_label": self.pill_label,
                "pillar_scores": self.pillar_scores,
                "supporting_signals": list(self.supporting_signals),
                "cautionary_signals": list(self.cautionary_signals),
                "summary": self.summary,
            }
        )


@dataclass(frozen=True, slots=True)
class MarketHeadline:
    """Single top broad-market news headline with clickable URL."""

    headline: str
    url: str
    source: str = ""
    published_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "headline": self.headline,
                "url": self.url,
                "source": self.source,
                "published_at": self.published_at,
            }
        )


@dataclass(frozen=True, slots=True)
class MarketPulseReport:
    """Complete US broad-market pulse report."""

    available: bool
    unavailable_reason: Optional[str] = None
    session: Optional[MarketSessionInfo] = None
    posture: Optional[MarketRegimePosture] = None
    indices: List[IndexQuoteSnapshot] = field(default_factory=list)
    volume: Optional[CompositeVolumeSummary] = None
    volatility_rates: Optional[VolatilityRatesSnapshot] = None
    sector_breadth: Optional[SectorBreadthSnapshot] = None
    movers: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    headlines: List[MarketHeadline] = field(default_factory=list)
    unavailable_sections: List[str] = field(default_factory=list)
    as_of_utc: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return _sanitize_json(
            {
                "available": self.available,
                "unavailable_reason": self.unavailable_reason,
                "session": self.session.to_dict() if self.session is not None else None,
                "posture": self.posture.to_dict() if self.posture is not None else None,
                "indices": [idx.to_dict() for idx in self.indices],
                "volume": self.volume.to_dict() if self.volume is not None else None,
                "volatility_rates": (
                    self.volatility_rates.to_dict() if self.volatility_rates is not None else None
                ),
                "sector_breadth": (
                    self.sector_breadth.to_dict() if self.sector_breadth is not None else None
                ),
                "movers": self.movers,
                "headlines": [h.to_dict() for h in self.headlines],
                "unavailable_sections": list(self.unavailable_sections),
                "as_of_utc": self.as_of_utc,
            }
        )

    def to_one_line_backdrop(self) -> str:
        """Render a concise 1-line broad-market summary for contextual stock replies."""
        if not self.available:
            return ""

        header_bits: List[str] = []
        if self.session and self.session.label:
            header_bits.append(self.session.label)
        if self.posture and self.posture.pill_label:
            header_bits.append(self.posture.pill_label)
        header = f" ({' · '.join(header_bits)})" if header_bits else ""

        metric_bits: List[str] = []
        by_symbol = {idx.symbol: idx for idx in self.indices}
        for sym, short_name in (("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq")):
            idx = by_symbol.get(sym)
            if idx and idx.change_pct is not None and math.isfinite(idx.change_pct):
                metric_bits.append(f"{short_name} {idx.change_pct:+.2f}%")

        if (
            self.volatility_rates
            and self.volatility_rates.vix_level is not None
            and math.isfinite(self.volatility_rates.vix_level)
        ):
            vix_band = (
                f" ({self.volatility_rates.vix_band})"
                if self.volatility_rates.vix_band and self.volatility_rates.vix_band != "Unavailable"
                else ""
            )
            metric_bits.append(f"VIX {self.volatility_rates.vix_level:.1f}{vix_band}")

        if self.volume:
            if (
                self.volume.composite_paced_rvol is not None
                and math.isfinite(self.volume.composite_paced_rvol)
            ):
                metric_bits.append(
                    f"ETF vol {self.volume.composite_paced_rvol:.2f}x ({self.volume.band})"
                )
            elif self.volume.band and self.volume.band != "Unavailable":
                metric_bits.append(f"ETF vol: {self.volume.band}")

        if self.sector_breadth and self.sector_breadth.total_count > 0:
            metric_bits.append(
                f"{self.sector_breadth.advancing_count}/{self.sector_breadth.total_count} sectors green"
            )

        if not metric_bits:
            return f"Broad market backdrop{header}."
        return f"Broad market backdrop{header}: {', '.join(metric_bits)}."
