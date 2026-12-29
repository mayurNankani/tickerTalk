"""Pure domain analytics for US broad-market pulse, intraday volume pacing, and regime posture.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from core.analysis.market_pulse.assembler import (
    _extract_quote_from_candles,
    assemble_market_pulse_report,
)
from core.analysis.market_pulse.regime import synthesize_market_regime_posture
from core.analysis.market_pulse.session import (
    ET,
    classify_us_market_session,
    is_us_trading_day,
    previous_us_trading_day,
    us_market_holidays,
)
from core.analysis.market_pulse.snapshots import (
    CYCLICAL_SECTOR_ETFS,
    DEFENSIVE_SECTOR_ETFS,
    INDEX_DISPLAY_NAMES,
    build_index_quote_snapshot,
    build_sector_breadth_snapshot,
    build_volatility_rates_snapshot,
    classify_vix_band,
)
from core.analysis.market_pulse.volume import (
    BENCHMARK_ETF_SYMBOLS,
    EARLY_SESSION_CAVEAT,
    INTRADAY_VOLUME_CURVE,
    MIN_VOLUME_BASELINE_BARS,
    VOLUME_BASELINE_WINDOW,
    build_composite_volume_summary,
    classify_rvol_band,
    compute_benchmark_volume_snapshot,
    intraday_volume_pace_fraction,
)

__all__ = [
    "BENCHMARK_ETF_SYMBOLS",
    "CYCLICAL_SECTOR_ETFS",
    "DEFENSIVE_SECTOR_ETFS",
    "EARLY_SESSION_CAVEAT",
    "ET",
    "INDEX_DISPLAY_NAMES",
    "INTRADAY_VOLUME_CURVE",
    "MIN_VOLUME_BASELINE_BARS",
    "VOLUME_BASELINE_WINDOW",
    "_extract_quote_from_candles",
    "assemble_market_pulse_report",
    "build_composite_volume_summary",
    "build_index_quote_snapshot",
    "build_sector_breadth_snapshot",
    "build_volatility_rates_snapshot",
    "classify_rvol_band",
    "classify_us_market_session",
    "classify_vix_band",
    "compute_benchmark_volume_snapshot",
    "intraday_volume_pace_fraction",
    "is_us_trading_day",
    "previous_us_trading_day",
    "synthesize_market_regime_posture",
    "us_market_holidays",
]
