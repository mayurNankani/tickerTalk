"""Pure-Python moving averages, oscillators, volatility, ADX, MACD, and Bollinger Bands.

Zero third-party libraries — stdlib + ``core.*`` only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import List, Optional

from core.analysis.technical._candles import BarInput, _ensure_clean_bars
from core.analysis.technical.models import ADXState, BollingerBands, MACDState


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
