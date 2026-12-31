"""Pure-Python deterministic daily technical indicators.

Zero third-party libraries (no numpy/pandas/ta/yfinance). All functions handle
unsorted candles, missing/NaN/non-positive prices, missing volumes, and short
histories safely.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from core.analysis.technical._candles import (
    SECTOR_ETF_MAP,
    BarInput,
    _ensure_clean_bars,
    _SECTOR_ALIASES,
    clean_candles,
    reconcile_candles_with_live_price,
    resolve_sector_etf,
)
from core.analysis.technical._oscillators import (
    _midrank_percentile,
    _realized_vol_series,
    adx,
    atr,
    atr_pct,
    bollinger_bands,
    ema,
    ema_series,
    ema_slope_pct,
    macd,
    realized_vol_20d,
    rsi,
    sma,
    sma_series,
    sma_slope_pct,
    vol_percentile,
)
from core.analysis.technical.models import (
    CleanBar,
    IndicatorSnapshot,
    RelativeStrengthMetrics,
    VolumeMetrics,
)


def compute_volume_metrics(candles: Sequence[BarInput]) -> VolumeMetrics:
    """Compute RVOL (1d and 5d vs 20d), 20d OBV slope/trend, and up/down volume ratio."""
    bars = _ensure_clean_bars(candles)
    if len(bars) < 20:
        return VolumeMetrics()

    recent_20 = bars[-20:]
    valid_vols_20 = [b.volume for b in recent_20 if b.volume is not None]
    if len(valid_vols_20) < 15:
        return VolumeMetrics()

    avg_20 = sum(valid_vols_20) / len(valid_vols_20)
    if avg_20 <= 0.0:
        return VolumeMetrics()

    latest_vol = bars[-1].volume
    rvol = (latest_vol / avg_20) if latest_vol is not None else None

    recent_5_vols = [b.volume for b in bars[-5:] if b.volume is not None]
    rvol_5d = (sum(recent_5_vols) / len(recent_5_vols)) / avg_20 if recent_5_vols else None

    # 20-day OBV net directional flow & up/down volume ratio
    # Need previous bar close for each of the last 20 bars where possible
    start_idx = max(1, len(bars) - 20)
    up_vol = 0.0
    down_vol = 0.0
    total_vol = 0.0

    for i in range(start_idx, len(bars)):
        vol = bars[i].volume
        if vol is None:
            continue
        total_vol += vol
        if bars[i].close > bars[i - 1].close:
            up_vol += vol
        elif bars[i].close < bars[i - 1].close:
            down_vol += vol

    obv_slope_pct: Optional[float] = None
    obv_trend = "unknown"
    if total_vol > 0.0:
        obv_slope_pct = ((up_vol - down_vol) / total_vol) * 100.0
        if obv_slope_pct >= 5.0:
            obv_trend = "rising"
        elif obv_slope_pct <= -5.0:
            obv_trend = "falling"
        else:
            obv_trend = "flat"

    up_down_ratio: Optional[float] = None
    if down_vol > 0.0:
        up_down_ratio = up_vol / down_vol
    elif up_vol > 0.0:
        up_down_ratio = 5.0

    return VolumeMetrics(
        rvol=rvol,
        rvol_5d=rvol_5d,
        obv_slope_pct=obv_slope_pct,
        obv_trend=obv_trend,
        up_down_volume_ratio=up_down_ratio,
        avg_volume_20d=avg_20,
    )


def relative_strength(
    target_candles: Sequence[BarInput],
    benchmark_candles: Optional[Sequence[BarInput]],
    benchmark_symbol: str = "SPY",
) -> Optional[RelativeStrengthMetrics]:
    """Calendar-date-aligned relative strength vs a benchmark series.

    Aligns strictly on ``timestamp.date()`` intersection so market holidays or
    missing bars in either series never shift dates.
    """
    if not benchmark_candles:
        return None
    target_bars = _ensure_clean_bars(target_candles)
    bench_bars = _ensure_clean_bars(benchmark_candles)
    if not target_bars or not bench_bars:
        return None

    target_map = {b.day: b.close for b in target_bars}
    bench_map = {b.day: b.close for b in bench_bars}
    common_days = sorted(target_map.keys() & bench_map.keys())
    n = len(common_days)
    if n == 0:
        return None

    t_closes = [target_map[d] for d in common_days]
    b_closes = [bench_map[d] for d in common_days]

    def _excess_return(lookback: int) -> Optional[float]:
        if n <= lookback:
            return None
        t_base = t_closes[-(lookback + 1)]
        b_base = b_closes[-(lookback + 1)]
        if t_base <= 0.0 or b_base <= 0.0:
            return None
        t_ret = (t_closes[-1] / t_base) - 1.0
        b_ret = (b_closes[-1] / b_base) - 1.0
        return (t_ret - b_ret) * 100.0

    rs_1m = _excess_return(21)
    rs_3m = _excess_return(63)
    rs_6m = _excess_return(126)

    rs_12_1m: Optional[float] = None
    if n >= 253:
        t_start = t_closes[-253]
        t_end = t_closes[-22]
        b_start = b_closes[-253]
        b_end = b_closes[-22]
        if t_start > 0.0 and b_start > 0.0:
            rs_12_1m = ((t_end / t_start - 1.0) - (b_end / b_start - 1.0)) * 100.0

    rs_ratio_above_sma50: Optional[bool] = None
    if n >= 50:
        ratios = [t / b for t, b in zip(t_closes[-50:], b_closes[-50:])]
        ratio_sma50 = sum(ratios) / 50.0
        rs_ratio_above_sma50 = ratios[-1] > ratio_sma50

    return RelativeStrengthMetrics(
        benchmark=benchmark_symbol,
        rs_1m=rs_1m,
        rs_3m=rs_3m,
        rs_6m=rs_6m,
        rs_12_1m=rs_12_1m,
        rs_ratio_above_sma50=rs_ratio_above_sma50,
        aligned_bars=n,
    )


def _pct_return(closes: Sequence[float], lookback: int) -> Optional[float]:
    if lookback <= 0 or len(closes) <= lookback:
        return None
    base = closes[-(lookback + 1)]
    if base <= 0.0:
        return None
    return ((closes[-1] / base) - 1.0) * 100.0


def compute_indicators(
    bars: Sequence[CleanBar],
    *,
    spy_candles: Optional[Sequence[BarInput]] = None,
    sector_candles: Optional[Sequence[BarInput]] = None,
    sector: Optional[str] = None,
    sector_etf: Optional[str] = None,
) -> IndicatorSnapshot:
    """Compute the full daily indicator snapshot from cleaned, sorted bars."""
    resolved_etf = sector_etf or resolve_sector_etf(sector)
    n = len(bars)
    if n == 0:
        return IndicatorSnapshot(bar_count=0, sector_etf=resolved_etf)

    closes = [b.close for b in bars]
    latest = bars[-1]
    close_val = latest.close

    atr_val = atr(bars, period=14)
    atr_p = atr_pct(atr_val, close_val)
    rvol_20 = realized_vol_20d(closes, window=20)
    vol_pct = vol_percentile(closes, window=20, lookback=252)

    rs_spy = relative_strength(bars, spy_candles, benchmark_symbol="SPY") if spy_candles else None
    rs_sec = (
        relative_strength(bars, sector_candles, benchmark_symbol=resolved_etf or "SECTOR")
        if sector_candles
        else None
    )

    return IndicatorSnapshot(
        bar_count=n,
        as_of=latest.day.isoformat(),
        close=close_val,
        price_change_1d_pct=_pct_return(closes, 1),
        return_5d_pct=_pct_return(closes, 5),
        return_20d_pct=_pct_return(closes, 20),
        sma_20=sma(closes, 20),
        ema_20=ema(closes, 20),
        sma_50=sma(closes, 50),
        sma_200=sma(closes, 200),
        sma_20_slope_pct=sma_slope_pct(closes, 20, lookback=10),
        ema_20_slope_pct=ema_slope_pct(closes, 20, lookback=10),
        sma_50_slope_pct=sma_slope_pct(closes, 50, lookback=10),
        sma_200_slope_pct=sma_slope_pct(closes, 200, lookback=20),
        rsi_14=rsi(closes, 14),
        atr_14=atr_val,
        atr_pct=atr_p,
        realized_vol_20d=rvol_20,
        vol_percentile=vol_pct,
        adx=adx(bars, 14),
        macd=macd(closes),
        bollinger=bollinger_bands(closes, period=20, num_std=2.0, squeeze_lookback=120),
        volume=compute_volume_metrics(bars),
        rs_spy=rs_spy,
        rs_sector=rs_sec,
        sector_etf=resolved_etf,
    )


__all__ = [
    "BarInput",
    "SECTOR_ETF_MAP",
    "_SECTOR_ALIASES",
    "_ensure_clean_bars",
    "_midrank_percentile",
    "_pct_return",
    "_realized_vol_series",
    "adx",
    "atr",
    "atr_pct",
    "bollinger_bands",
    "clean_candles",
    "compute_indicators",
    "compute_volume_metrics",
    "ema",
    "ema_series",
    "ema_slope_pct",
    "macd",
    "realized_vol_20d",
    "relative_strength",
    "resolve_sector_etf",
    "rsi",
    "sma",
    "sma_series",
    "sma_slope_pct",
    "vol_percentile",
]
