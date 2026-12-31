"""Canonical GICS sector normalization and sector-aware fundamental profiles.

Pure domain module — no I/O imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

PILLAR_ORDER: Tuple[str, ...] = (
    "valuation",
    "profitability",
    "cash_flow",
    "growth",
    "balance_sheet",
)

PILLAR_LABELS: Dict[str, str] = {
    "valuation": "Valuation",
    "profitability": "Profitability",
    "cash_flow": "Cash Flow & Quality",
    "growth": "Growth",
    "balance_sheet": "Balance Sheet",
}

# Maps Yahoo Finance and common sector labels to canonical 11 GICS sector names
_SECTOR_ALIAS_MAP: Dict[str, str] = {
    "technology": "Technology",
    "information technology": "Technology",
    "tech": "Technology",
    "communication services": "Communication Services",
    "communications": "Communication Services",
    "telecom": "Communication Services",
    "consumer cyclical": "Consumer Cyclical",
    "consumer discretionary": "Consumer Cyclical",
    "consumer": "Consumer Cyclical",
    "consumer defensive": "Consumer Defensive",
    "consumer staples": "Consumer Defensive",
    "healthcare": "Healthcare",
    "health care": "Healthcare",
    "financial services": "Financial Services",
    "financial": "Financial Services",
    "financials": "Financial Services",
    "industrials": "Industrials",
    "industrial": "Industrials",
    "energy": "Energy",
    "utilities": "Utilities",
    "real estate": "Real Estate",
    "reit": "Real Estate",
    "basic materials": "Basic Materials",
    "materials": "Basic Materials",
}


def normalize_sector(sector: Optional[str]) -> str:
    """Normalize a raw Yahoo Finance / GICS sector string to a canonical sector name."""
    if not sector or not isinstance(sector, str):
        return "Default"
    cleaned = " ".join(sector.strip().lower().split())
    if cleaned in _SECTOR_ALIAS_MAP:
        return _SECTOR_ALIAS_MAP[cleaned]
    for alias, canonical in _SECTOR_ALIAS_MAP.items():
        if alias in cleaned:
            return canonical
    return "Default"


@dataclass(frozen=True, slots=True)
class SectorProfile:
    """Sector-specific pillar weights, horizon tilts, and reference baselines."""

    canonical_sector: str
    profile_type: str  # "standard" | "financials" | "reit" | "unprofitable_growth"
    pillar_weights: Dict[str, float]
    medium_weights: Dict[str, float]
    long_weights: Dict[str, float]
    # Sector-calibrated reference baselines (median/healthy benchmarks)
    pe_fair: float = 20.0
    ev_ebitda_fair: float = 13.0
    op_margin_good: float = 0.15
    gross_margin_good: float = 0.40
    profit_margin_good: float = 0.12
    de_comfortable: float = 0.80
    # Metric applicability flags
    skip_liquidity_ratios: bool = False
    skip_ev_ebitda: bool = False
    de_emphasize_pe: bool = False
    de_emphasize_debt_to_equity: bool = False


_DEFAULT_MEDIUM_WEIGHTS = {
    "valuation": 0.28,
    "profitability": 0.20,
    "cash_flow": 0.14,
    "growth": 0.28,
    "balance_sheet": 0.10,
}

_DEFAULT_LONG_WEIGHTS = {
    "valuation": 0.22,
    "profitability": 0.26,
    "cash_flow": 0.24,
    "growth": 0.12,
    "balance_sheet": 0.16,
}

SECTOR_PROFILES: Dict[str, SectorProfile] = {
    "Default": SectorProfile(
        canonical_sector="Default",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.24,
            "profitability": 0.24,
            "cash_flow": 0.20,
            "growth": 0.18,
            "balance_sheet": 0.14,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
    ),
    "Technology": SectorProfile(
        canonical_sector="Technology",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.20,
            "profitability": 0.25,
            "cash_flow": 0.22,
            "growth": 0.23,
            "balance_sheet": 0.10,
        },
        medium_weights={
            "valuation": 0.24,
            "profitability": 0.20,
            "cash_flow": 0.16,
            "growth": 0.32,
            "balance_sheet": 0.08,
        },
        long_weights={
            "valuation": 0.18,
            "profitability": 0.27,
            "cash_flow": 0.25,
            "growth": 0.18,
            "balance_sheet": 0.12,
        },
        pe_fair=28.0,
        ev_ebitda_fair=18.0,
        op_margin_good=0.22,
        gross_margin_good=0.55,
        profit_margin_good=0.18,
        de_comfortable=0.70,
    ),
    "Communication Services": SectorProfile(
        canonical_sector="Communication Services",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.22,
            "profitability": 0.24,
            "cash_flow": 0.22,
            "growth": 0.20,
            "balance_sheet": 0.12,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
        pe_fair=24.0,
        ev_ebitda_fair=14.0,
        op_margin_good=0.20,
        gross_margin_good=0.50,
        profit_margin_good=0.15,
        de_comfortable=1.00,
    ),
    "Consumer Cyclical": SectorProfile(
        canonical_sector="Consumer Cyclical",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.24,
            "profitability": 0.22,
            "cash_flow": 0.20,
            "growth": 0.20,
            "balance_sheet": 0.14,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
        pe_fair=22.0,
        ev_ebitda_fair=13.0,
        op_margin_good=0.12,
        gross_margin_good=0.35,
        profit_margin_good=0.09,
        de_comfortable=1.00,
    ),
    "Consumer Defensive": SectorProfile(
        canonical_sector="Consumer Defensive",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.24,
            "profitability": 0.24,
            "cash_flow": 0.24,
            "growth": 0.12,
            "balance_sheet": 0.16,
        },
        medium_weights={
            "valuation": 0.28,
            "profitability": 0.22,
            "cash_flow": 0.20,
            "growth": 0.18,
            "balance_sheet": 0.12,
        },
        long_weights={
            "valuation": 0.22,
            "profitability": 0.25,
            "cash_flow": 0.26,
            "growth": 0.09,
            "balance_sheet": 0.18,
        },
        pe_fair=22.0,
        ev_ebitda_fair=14.0,
        op_margin_good=0.08,  # Retail leaders like WMT/COST operate on thin margins
        gross_margin_good=0.28,
        profit_margin_good=0.06,
        de_comfortable=1.00,
    ),
    "Healthcare": SectorProfile(
        canonical_sector="Healthcare",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.22,
            "profitability": 0.24,
            "cash_flow": 0.20,
            "growth": 0.22,
            "balance_sheet": 0.12,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
        pe_fair=24.0,
        ev_ebitda_fair=15.0,
        op_margin_good=0.18,
        gross_margin_good=0.55,
        profit_margin_good=0.14,
        de_comfortable=0.80,
    ),
    "Financial Services": SectorProfile(
        canonical_sector="Financial Services",
        profile_type="financials",
        pillar_weights={
            "valuation": 0.30,
            "profitability": 0.34,
            "cash_flow": 0.10,
            "growth": 0.16,
            "balance_sheet": 0.10,
        },
        medium_weights={
            "valuation": 0.32,
            "profitability": 0.30,
            "cash_flow": 0.08,
            "growth": 0.22,
            "balance_sheet": 0.08,
        },
        long_weights={
            "valuation": 0.28,
            "profitability": 0.38,
            "cash_flow": 0.12,
            "growth": 0.10,
            "balance_sheet": 0.12,
        },
        pe_fair=14.0,
        ev_ebitda_fair=10.0,
        op_margin_good=0.25,
        gross_margin_good=0.45,
        profit_margin_good=0.20,
        de_comfortable=2.50,
        skip_liquidity_ratios=True,
        skip_ev_ebitda=True,
        de_emphasize_debt_to_equity=True,
    ),
    "Industrials": SectorProfile(
        canonical_sector="Industrials",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.24,
            "profitability": 0.24,
            "cash_flow": 0.22,
            "growth": 0.16,
            "balance_sheet": 0.14,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
        pe_fair=20.0,
        ev_ebitda_fair=13.0,
        op_margin_good=0.14,
        gross_margin_good=0.32,
        profit_margin_good=0.10,
        de_comfortable=1.00,
    ),
    "Energy": SectorProfile(
        canonical_sector="Energy",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.26,
            "profitability": 0.22,
            "cash_flow": 0.28,
            "growth": 0.10,
            "balance_sheet": 0.14,
        },
        medium_weights={
            "valuation": 0.30,
            "profitability": 0.22,
            "cash_flow": 0.24,
            "growth": 0.12,
            "balance_sheet": 0.12,
        },
        long_weights={
            "valuation": 0.24,
            "profitability": 0.22,
            "cash_flow": 0.30,
            "growth": 0.08,
            "balance_sheet": 0.16,
        },
        pe_fair=13.0,
        ev_ebitda_fair=7.5,
        op_margin_good=0.16,
        gross_margin_good=0.35,
        profit_margin_good=0.10,
        de_comfortable=0.60,
    ),
    "Utilities": SectorProfile(
        canonical_sector="Utilities",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.28,
            "profitability": 0.22,
            "cash_flow": 0.22,
            "growth": 0.10,
            "balance_sheet": 0.18,
        },
        medium_weights={
            "valuation": 0.30,
            "profitability": 0.22,
            "cash_flow": 0.20,
            "growth": 0.14,
            "balance_sheet": 0.14,
        },
        long_weights={
            "valuation": 0.26,
            "profitability": 0.22,
            "cash_flow": 0.24,
            "growth": 0.08,
            "balance_sheet": 0.20,
        },
        pe_fair=18.0,
        ev_ebitda_fair=11.5,
        op_margin_good=0.18,
        gross_margin_good=0.38,
        profit_margin_good=0.12,
        de_comfortable=1.60,
    ),
    "Real Estate": SectorProfile(
        canonical_sector="Real Estate",
        profile_type="reit",
        pillar_weights={
            "valuation": 0.24,
            "profitability": 0.22,
            "cash_flow": 0.28,
            "growth": 0.10,
            "balance_sheet": 0.16,
        },
        medium_weights={
            "valuation": 0.26,
            "profitability": 0.20,
            "cash_flow": 0.26,
            "growth": 0.14,
            "balance_sheet": 0.14,
        },
        long_weights={
            "valuation": 0.22,
            "profitability": 0.22,
            "cash_flow": 0.30,
            "growth": 0.08,
            "balance_sheet": 0.18,
        },
        pe_fair=30.0,
        ev_ebitda_fair=16.0,
        op_margin_good=0.28,
        gross_margin_good=0.55,
        profit_margin_good=0.18,
        de_comfortable=1.50,
        skip_liquidity_ratios=True,
        de_emphasize_pe=True,
    ),
    "Basic Materials": SectorProfile(
        canonical_sector="Basic Materials",
        profile_type="standard",
        pillar_weights={
            "valuation": 0.26,
            "profitability": 0.24,
            "cash_flow": 0.24,
            "growth": 0.12,
            "balance_sheet": 0.14,
        },
        medium_weights=_DEFAULT_MEDIUM_WEIGHTS,
        long_weights=_DEFAULT_LONG_WEIGHTS,
        pe_fair=17.0,
        ev_ebitda_fair=10.5,
        op_margin_good=0.15,
        gross_margin_good=0.32,
        profit_margin_good=0.10,
        de_comfortable=0.80,
    ),
}


def resolve_sector_profile(
    sector: Optional[str],
    *,
    is_unprofitable_growth: bool = False,
) -> SectorProfile:
    """Resolve the appropriate SectorProfile for a company."""
    canonical = normalize_sector(sector)
    base = SECTOR_PROFILES.get(canonical, SECTOR_PROFILES["Default"])
    if is_unprofitable_growth and base.profile_type not in ("financials", "reit"):
        return SectorProfile(
            canonical_sector=base.canonical_sector,
            profile_type="unprofitable_growth",
            pillar_weights={
                "valuation": 0.18,
                "profitability": 0.18,
                "cash_flow": 0.22,
                "growth": 0.26,
                "balance_sheet": 0.16,
            },
            medium_weights={
                "valuation": 0.20,
                "profitability": 0.16,
                "cash_flow": 0.18,
                "growth": 0.34,
                "balance_sheet": 0.12,
            },
            long_weights={
                "valuation": 0.16,
                "profitability": 0.22,
                "cash_flow": 0.26,
                "growth": 0.18,
                "balance_sheet": 0.18,
            },
            pe_fair=base.pe_fair,
            ev_ebitda_fair=base.ev_ebitda_fair,
            op_margin_good=base.op_margin_good,
            gross_margin_good=base.gross_margin_good,
            profit_margin_good=base.profit_margin_good,
            de_comfortable=base.de_comfortable,
            skip_liquidity_ratios=base.skip_liquidity_ratios,
            skip_ev_ebitda=base.skip_ev_ebitda,
            de_emphasize_pe=True,
            de_emphasize_debt_to_equity=base.de_emphasize_debt_to_equity,
        )
    return base
