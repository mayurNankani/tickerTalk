"""Pure-Python deterministic daily technical indicators.

Zero third-party libraries (no numpy/pandas/ta/yfinance). All functions handle
unsorted candles, missing/NaN/non-positive prices, missing volumes, and short
histories safely.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple, Union

from core.analysis.technical.models import (
    ADXState,
    BollingerBands,
    CleanBar,
    IndicatorSnapshot,
    MACDState,
    RelativeStrengthMetrics,
    VolumeMetrics,
)
from core.models.price import Candle

SECTOR_ETF_MAP: Dict[str, str] = {
    "Technology": "XLK",
    "Financial Services": "XLF",
    "Healthcare": "XLV",
    "Consumer Cyclical": "XLY",
    "Consumer Defensive": "XLP",
    "Energy": "XLE",
    "Industrials": "XLI",
    "Basic Materials": "XLB",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
    "Communication Services": "XLC",
}

_SECTOR_ALIASES: Dict[str, str] = {
    **{k.lower(): v for k, v in SECTOR_ETF_MAP.items()},
    "information technology": "XLK",
    "tech": "XLK",
    "financials": "XLF",
    "financial": "XLF",
    "health care": "XLV",
    "consumer discretionary": "XLY",
    "consumer staples": "XLP",
    "materials": "XLB",
    "telecom": "XLC",
    "telecommunication services": "XLC",
    "communications": "XLC",
}

BarInput = Union[Candle, CleanBar]


def resolve_sector_etf(sector: Optional[str]) -> Optional[str]:
    """Map a Yahoo Finance sector string to its corresponding SPDR sector ETF."""
    if not sector or not isinstance(sector, str):
        return None
    cleaned = sector.strip()
    if not cleaned:
        return None
    if cleaned in SECTOR_ETF_MAP:
        return SECTOR_ETF_MAP[cleaned]
    return _SECTOR_ALIASES.get(cleaned.lower())


def clean_candles(candles: Optional[Sequence[BarInput]]) -> List[CleanBar]:
    """Validate, sanitize, deduplicate by calendar date, and sort candles ascending.

    - Drops rows with missing timestamp or invalid/non-positive close.
    - Fills missing/invalid open conservatively from close.
    - Ensures ``high >= max(open, close) >= min(open, close) >= low > 0``.
    - Converts invalid/negative volumes to ``None``.
    - Deduplicates same-day bars by keeping the latest timestamp for each date.
    """
    if not candles:
        return []

    isfinite = math.isfinite
    by_day: Dict[date, Tuple[datetime, CleanBar]] = {}
    for raw in candles:
        if isinstance(raw, CleanBar):
            c_val = raw.close
            if not (isfinite(c_val) and c_val > 0.0):
                continue
            bar = raw
            ts = raw.timestamp
            sort_ts = ts.replace(tzinfo=None) if ts.tzinfo is not None else ts
        else:
            ts = raw.timestamp
            if not isinstance(ts, datetime):
                continue
            close_raw = raw.close
            if close_raw is None:
                continue
            try:
                close_val = float(close_raw)
            except (TypeError, ValueError):
                continue
            if not (isfinite(close_val) and close_val > 0.0):
                continue

            open_raw = raw.open
            open_val = close_val
            if open_raw is not None:
                try:
                    ov = float(open_raw)
                    if isfinite(ov) and ov > 0.0:
                        open_val = ov
                except (TypeError, ValueError):
                    pass

            hi_floor = open_val if open_val >= close_val else close_val
            lo_ceil = close_val if open_val >= close_val else open_val

            high_raw = raw.high
            high_val = hi_floor
            if high_raw is not None:
                try:
                    hv = float(high_raw)
                    if isfinite(hv) and hv > hi_floor:
                        high_val = hv
                except (TypeError, ValueError):
                    pass

            low_raw = raw.low
            low_val = lo_ceil
            if low_raw is not None:
                try:
                    lv = float(low_raw)
                    if isfinite(lv) and 0.0 < lv < lo_ceil:
                        low_val = lv
                except (TypeError, ValueError):
                    pass

            vol_raw = raw.volume
            vol_val: Optional[float] = None
            if vol_raw is not None:
                try:
                    vv = float(vol_raw)
                    if isfinite(vv) and vv >= 0.0:
                        vol_val = vv
                except (TypeError, ValueError):
                    pass

            bar = CleanBar(
                timestamp=ts,
                day=ts.date(),
                open=open_val,
                high=high_val,
                low=low_val,
                close=close_val,
                volume=vol_val,
            )
            sort_ts = ts.replace(tzinfo=None) if ts.tzinfo is not None else ts

        prev = by_day.get(bar.day)
        if prev is None or sort_ts >= prev[0]:
            by_day[bar.day] = (sort_ts, bar)

    return [by_day[d][1] for d in sorted(by_day)]


def _ensure_clean_bars(candles: Sequence[BarInput]) -> List[CleanBar]:
    if not candles:
        return []
    if isinstance(candles[0], CleanBar) and isinstance(candles[-1], CleanBar):
        if all(isinstance(c, CleanBar) for c in candles):
            bars = list(candles)  # type: ignore[arg-type]
            if len(bars) <= 1 or all(bars[i].day <= bars[i + 1].day for i in range(len(bars) - 1)):
                return bars
            return clean_candles(bars)
    return clean_candles(candles)


def sma_series(values: Sequence[float], period: int) -> List[Optional[float]]:
    """O(N) simple moving average series."""
    n = len(values)
    if period <= 0 or n == 0:
        return [None] * n
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    running = sum(values[:period])
    out[period - 1] = running / period
    for i in range(period, n):
        running += values[i] - values[i - period]
        out[i] = running / period
    return out


def sma(values: Sequence[float], period: int) -> Optional[float]:
    """Latest simple moving average value."""
    if period <= 0 or len(values) < period:
        return None
    return sum(values[-period:]) / period


def ema_series(values: Sequence[float], period: int) -> List[Optional[float]]:
    """Standard exponential moving average seeded with the initial SMA."""
    n = len(values)
    if period <= 0 or n == 0:
        return [None] * n
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    k = 2.0 / (period + 1.0)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, n):
        prev = (values[i] - prev) * k + prev
        out[i] = prev
    return out


def ema(values: Sequence[float], period: int) -> Optional[float]:
    """Latest exponential moving average value."""
    series = ema_series(values, period)
    return series[-1] if series else None


def sma_slope_pct(values: Sequence[float], period: int, lookback: int = 10) -> Optional[float]:
    """Percentage change of SMA(period) over ``lookback`` bars."""
    if period <= 0 or lookback <= 0 or len(values) < period + lookback:
        return None
    now = sum(values[-period:]) / period
    prev = sum(values[-(period + lookback) : -lookback]) / period
    if prev <= 0.0:
        return None
    return ((now - prev) / prev) * 100.0


def ema_slope_pct(values: Sequence[float], period: int, lookback: int = 10) -> Optional[float]:
    """Percentage change of EMA(period) over ``lookback`` bars."""
    if period <= 0 or lookback <= 0 or len(values) < period + lookback:
        return None
    series = ema_series(values, period)
    now = series[-1]
    prev = series[-(lookback + 1)]
    if now is None or prev is None or prev <= 0.0:
        return None
    return ((now - prev) / prev) * 100.0


def rsi(closes: Sequence[float], period: int = 14) -> Optional[float]:
    """Wilder-smoothed Relative Strength Index (0-100)."""
    if period <= 0 or len(closes) < period + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        if delta > 0.0:
            gains += delta
        elif delta < 0.0:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period

    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = delta if delta > 0.0 else 0.0
        loss = -delta if delta < 0.0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period

    if avg_loss == 0.0:
        return 50.0 if avg_gain == 0.0 else 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def atr(candles: Sequence[BarInput], period: int = 14) -> Optional[float]:
    """Wilder-smoothed Average True Range."""
    bars = _ensure_clean_bars(candles)
    if period <= 0 or len(bars) < period + 1:
        return None

    trs: List[float] = []
    for i in range(1, len(bars)):
        cur = bars[i]
        prev_close = bars[i - 1].close
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev_close),
            abs(cur.low - prev_close),
        )
        trs.append(tr)

    val = sum(trs[:period]) / period
    for tr in trs[period:]:
        val = (val * (period - 1) + tr) / period
    return val


def atr_pct(atr_value: Optional[float], close: Optional[float]) -> Optional[float]:
    """ATR expressed as percentage of current close."""
    if atr_value is None or close is None or close <= 0.0:
        return None
    return (atr_value / close) * 100.0


def _midrank_percentile(value: float, history: Sequence[float]) -> Optional[float]:
    """Mid-rank percentile (0-100) handling ties smoothly."""
    n = len(history)
    if n == 0:
        return None
    below = 0
    equal = 0
    for item in history:
        if item < value:
            below += 1
        elif item == value:
            equal += 1
    return ((below + 0.5 * equal) / n) * 100.0


def _realized_vol_series(
    closes: Sequence[float], window: int = 20, max_points: Optional[int] = None
) -> List[Optional[float]]:
    """Rolling annualized log-return volatility (%) with sample stdev (ddof=1)."""
    n = len(closes)
    if window < 2 or n < window + 1:
        return [None] * n

    if max_points is not None and n > max_points + window:
        closes = closes[-(max_points + window) :]
        n = len(closes)

    log = math.log
    sqrt = math.sqrt
    log_rets = [log(closes[i] / closes[i - 1]) for i in range(1, n)]
    scale = sqrt(252.0) * 100.0
    inv_w = 1.0 / window
    inv_wm1 = 1.0 / (window - 1)

    out: List[Optional[float]] = [None] * n
    # O(N) sliding mean/sum-of-squares with periodic exact recalc to prevent drift
    s1 = sum(log_rets[:window])
    s2 = sum(r * r for r in log_rets[:window])
    var = (s2 - (s1 * s1) * inv_w) * inv_wm1
    out[window] = sqrt(var if var > 0.0 else 0.0) * scale

    for idx in range(window, len(log_rets)):
        old_r = log_rets[idx - window]
        new_r = log_rets[idx]
        s1 += new_r - old_r
        s2 += new_r * new_r - old_r * old_r
        var = (s2 - (s1 * s1) * inv_w) * inv_wm1
        out[idx + 1] = sqrt(var if var > 0.0 else 0.0) * scale
    return out


def realized_vol_20d(closes: Sequence[float], window: int = 20) -> Optional[float]:
    """Latest 20-day annualized realized volatility (%)."""
    if window < 2 or len(closes) < window + 1:
        return None
    tail = closes[-(window + 1) :]
    log_rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail))]
    mean = sum(log_rets) / window
    var = sum((r - mean) ** 2 for r in log_rets) / (window - 1)
    return math.sqrt(max(var, 0.0)) * math.sqrt(252.0) * 100.0


def vol_percentile(
    closes: Sequence[float], window: int = 20, lookback: int = 252
) -> Optional[float]:
    """Percentile (0-100) of latest 20d realized vol within trailing ``lookback`` bars."""
    series = _realized_vol_series(closes, window=window, max_points=lookback)
    if not series or series[-1] is None:
        return None
    current = series[-1]
    trailing = [v for v in series[-lookback:] if v is not None]
    if len(trailing) < 20:
        return None
    return _midrank_percentile(current, trailing)


def adx(candles: Sequence[BarInput], period: int = 14) -> ADXState:
    """Wilder ADX returning ``ADXState(adx, plus_di, minus_di)``."""
    bars = _ensure_clean_bars(candles)
    if period <= 0 or len(bars) < 2 * period + 1:
        return ADXState()

    trs: List[float] = []
    plus_dms: List[float] = []
    minus_dms: List[float] = []

    for i in range(1, len(bars)):
        cur = bars[i]
        prev = bars[i - 1]
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev.close),
            abs(cur.low - prev.close),
        )
        up_move = cur.high - prev.high
        down_move = prev.low - cur.low
        plus_dm = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm = down_move if (down_move > up_move and down_move > 0.0) else 0.0

        trs.append(tr)
        plus_dms.append(plus_dm)
        minus_dms.append(minus_dm)

    tr_smooth = sum(trs[:period])
    plus_smooth = sum(plus_dms[:period])
    minus_smooth = sum(minus_dms[:period])

    dxs: List[float] = []
    last_plus_di = 0.0
    last_minus_di = 0.0

    for idx in range(period - 1, len(trs)):
        if idx > period - 1:
            tr_smooth = tr_smooth - (tr_smooth / period) + trs[idx]
            plus_smooth = plus_smooth - (plus_smooth / period) + plus_dms[idx]
            minus_smooth = minus_smooth - (minus_smooth / period) + minus_dms[idx]

        if tr_smooth > 0.0:
            last_plus_di = 100.0 * (plus_smooth / tr_smooth)
            last_minus_di = 100.0 * (minus_smooth / tr_smooth)
        else:
            last_plus_di = 0.0
            last_minus_di = 0.0

        di_sum = last_plus_di + last_minus_di
        dx = 100.0 * abs(last_plus_di - last_minus_di) / di_sum if di_sum > 0.0 else 0.0
        dxs.append(dx)

    if len(dxs) < period:
        return ADXState()

    adx_val = sum(dxs[:period]) / period
    for dx in dxs[period:]:
        adx_val = (adx_val * (period - 1) + dx) / period

    return ADXState(adx=adx_val, plus_di=last_plus_di, minus_di=last_minus_di)


def macd(
    closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> MACDState:
    """MACD line, signal line, histogram, and recent histogram slope/direction."""
    if fast <= 0 or slow <= fast or signal <= 0 or len(closes) < slow + signal:
        return MACDState()

    ema_fast = ema_series(closes, fast)
    ema_slow = ema_series(closes, slow)

    macd_vals: List[float] = []
    for f_val, s_val in zip(ema_fast, ema_slow):
        if f_val is not None and s_val is not None:
            macd_vals.append(f_val - s_val)

    sig_series = ema_series(macd_vals, signal)
    hist_vals: List[float] = []
    for m_val, sig_val in zip(macd_vals, sig_series):
        if sig_val is not None:
            hist_vals.append(m_val - sig_val)

    if not hist_vals:
        return MACDState()

    macd_line = macd_vals[-1]
    signal_line = sig_series[-1]
    histogram = hist_vals[-1]

    if len(hist_vals) >= 4:
        slope = (hist_vals[-1] - hist_vals[-4]) / 3.0
    elif len(hist_vals) >= 2:
        slope = hist_vals[-1] - hist_vals[-2]
    else:
        slope = 0.0

    eps = max(closes[-1] * 1e-4, 1e-6)
    if slope > eps:
        direction = "rising"
    elif slope < -eps:
        direction = "falling"
    else:
        direction = "flat"

    return MACDState(
        macd_line=macd_line,
        signal_line=signal_line,
        histogram=histogram,
        histogram_slope=slope,
        histogram_direction=direction,
    )


def bollinger_bands(
    closes: Sequence[float],
    period: int = 20,
    num_std: float = 2.0,
    squeeze_lookback: int = 120,
) -> BollingerBands:
    """Bollinger Bands with width, %B, and squeeze detection (bottom 20th pct of 120d)."""
    n = len(closes)
    if period <= 1 or n < period:
        return BollingerBands()

    start_idx = max(period - 1, n - squeeze_lookback)
    widths: List[float] = []
    upper = middle = lower = width = percent_b = None

    for idx in range(start_idx, n):
        window = closes[idx - period + 1 : idx + 1]
        mid = sum(window) / period
        var = sum((x - mid) ** 2 for x in window) / period
        std = math.sqrt(max(var, 0.0))
        up = mid + num_std * std
        lo = mid - num_std * std
        w = (up - lo) / mid if mid > 0.0 else 0.0
        widths.append(w)
        if idx == n - 1:
            middle = mid
            upper = up
            lower = lo
            width = w
            band_span = up - lo
            percent_b = (closes[-1] - lo) / band_span if band_span > 0.0 else 0.5

    width_pct = _midrank_percentile(width, widths) if (width is not None and len(widths) >= 20) else None
    is_squeeze = width_pct is not None and width_pct <= 20.0

    return BollingerBands(
        upper=upper,
        middle=middle,
        lower=lower,
        width=width,
        percent_b=percent_b,
        is_squeeze=is_squeeze,
        width_percentile=width_pct,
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
