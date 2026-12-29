"""Index, volatility/rates, and sector breadth snapshot builders.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Dict, Optional

from core.analysis.market_pulse.session import _finite, _round_opt
from core.models.market_pulse import (
    IndexQuoteSnapshot,
    SectorBreadthSnapshot,
    SectorPerformance,
    VolatilityRatesSnapshot,
)

INDEX_DISPLAY_NAMES: Dict[str, str] = {
    "^GSPC": "S&P 500",
    "^IXIC": "Nasdaq",
    "^DJI": "Dow Jones",
    "^RUT": "Russell 2000",
}

CYCLICAL_SECTOR_ETFS: frozenset[str] = frozenset(
    {"XLK", "XLY", "XLI", "XLF", "XLB", "XLC", "XLE"}
)
DEFENSIVE_SECTOR_ETFS: frozenset[str] = frozenset({"XLP", "XLU", "XLV", "XLRE"})


def build_index_quote_snapshot(
    symbol: str,
    name: str,
    *,
    price: Optional[float],
    prev_close: Optional[float],
    day_high: Optional[float] = None,
    day_low: Optional[float] = None,
) -> Optional[IndexQuoteSnapshot]:
    """Build a sanitized index snapshot (returns None when price is missing/invalid)."""
    px = _finite(price)
    if px is None or px <= 0.0:
        return None
    prev = _finite(prev_close)
    hi = _finite(day_high)
    lo = _finite(day_low)

    change_abs: Optional[float] = None
    change_pct: Optional[float] = None
    if prev is not None and prev > 0.0:
        change_abs = round(px - prev, 2)
        change_pct = round(((px - prev) / prev) * 100.0, 2)

    range_pos: Optional[float] = None
    if hi is not None and lo is not None and hi > lo:
        raw_pos = ((px - lo) / (hi - lo)) * 100.0
        range_pos = round(max(0.0, min(100.0, raw_pos)), 1)

    return IndexQuoteSnapshot(
        symbol=symbol.upper().strip(),
        name=name,
        price=round(px, 2),
        change_abs=change_abs,
        change_pct=change_pct,
        day_high=_round_opt(hi, 2),
        day_low=_round_opt(lo, 2),
        range_position=range_pos,
    )


def classify_vix_band(vix_level: Optional[float]) -> str:
    """Map ^VIX level to qualitative volatility band."""
    val = _finite(vix_level)
    if val is None or val <= 0.0:
        return "Unavailable"
    if val < 15.0:
        return "Low"
    if val < 20.0:
        return "Normal"
    if val < 28.0:
        return "Elevated"
    return "High / Stress"


def build_volatility_rates_snapshot(
    *,
    vix_level: Optional[float] = None,
    vix_prev_close: Optional[float] = None,
    tnx_yield_pct: Optional[float] = None,
    tnx_prev_close: Optional[float] = None,
) -> VolatilityRatesSnapshot:
    """Build validated ^VIX and ^TNX snapshot (strict 0 < ^TNX < 20 validation)."""
    vix = _finite(vix_level)
    if vix is not None and vix <= 0.0:
        vix = None
    vix_prev = _finite(vix_prev_close)
    vix_chg_abs: Optional[float] = None
    vix_chg_pct: Optional[float] = None
    if vix is not None and vix_prev is not None and vix_prev > 0.0:
        vix_chg_abs = round(vix - vix_prev, 2)
        vix_chg_pct = round(((vix - vix_prev) / vix_prev) * 100.0, 2)

    tnx = _finite(tnx_yield_pct)
    if tnx is not None and not (0.0 < tnx < 20.0):
        tnx = None
    tnx_prev = _finite(tnx_prev_close)
    if tnx_prev is not None and not (0.0 < tnx_prev < 20.0):
        tnx_prev = None

    tnx_bps: Optional[float] = None
    if tnx is not None and tnx_prev is not None:
        tnx_bps = round((tnx - tnx_prev) * 100.0, 1)

    return VolatilityRatesSnapshot(
        vix_level=_round_opt(vix, 2),
        vix_change_abs=vix_chg_abs,
        vix_change_pct=vix_chg_pct,
        vix_band=classify_vix_band(vix),
        tnx_yield_pct=_round_opt(tnx, 2),
        tnx_change_bps=tnx_bps,
    )


def build_sector_breadth_snapshot(
    sectors: Sequence[SectorPerformance],
    *,
    rsp_change_pct: Optional[float] = None,
    spy_change_pct: Optional[float] = None,
) -> SectorBreadthSnapshot:
    """Summarize 11-sector SPDR breadth, leaders/laggards, rotation tilt, and RSP-SPY spread."""
    valid = [s for s in sectors if _finite(s.change_pct) is not None]
    total_count = len(valid)
    advancing_count = sum(1 for s in valid if s.change_pct is not None and s.change_pct > 0.0)

    ranked = sorted(valid, key=lambda s: float(s.change_pct or 0.0), reverse=True)
    leaders = ranked[:2]
    laggards = list(reversed(ranked[-2:])) if len(ranked) >= 2 else ranked[-1:]

    cyc_vals = [float(s.change_pct) for s in valid if s.symbol in CYCLICAL_SECTOR_ETFS and s.change_pct is not None]
    def_vals = [float(s.change_pct) for s in valid if s.symbol in DEFENSIVE_SECTOR_ETFS and s.change_pct is not None]

    cyc_avg = round(sum(cyc_vals) / len(cyc_vals), 2) if cyc_vals else None
    def_avg = round(sum(def_vals) / len(def_vals), 2) if def_vals else None

    rotation_tilt = "Unavailable"
    if cyc_avg is not None and def_avg is not None:
        spread = cyc_avg - def_avg
        if spread >= 0.35:
            rotation_tilt = "Cyclical / Risk-On"
        elif spread <= -0.35:
            rotation_tilt = "Defensive"
        else:
            rotation_tilt = "Balanced"

    rsp = _finite(rsp_change_pct)
    spy = _finite(spy_change_pct)
    rsp_spy_spread = round(rsp - spy, 2) if (rsp is not None and spy is not None) else None

    return SectorBreadthSnapshot(
        advancing_count=advancing_count,
        total_count=total_count,
        leaders=leaders,
        laggards=laggards,
        cyclical_avg_pct=cyc_avg,
        defensive_avg_pct=def_avg,
        rotation_tilt=rotation_tilt,
        rsp_spy_spread_pct=rsp_spy_spread,
    )
