"""Intraday US ETF volume pacing and benchmark volume snapshots.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, Optional, Tuple

from core.analysis.market_pulse.session import ET, _finite, _round_opt, _to_et
from core.analysis.technical.indicators import (
    BarInput,
    atr,
    clean_candles,
    sma,
    sma_slope_pct,
)
from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    CompositeVolumeSummary,
    MarketSessionInfo,
)

BENCHMARK_ETF_SYMBOLS: Tuple[str, ...] = ("SPY", "QQQ", "IWM")

# Piecewise-linear US ETF intraday cumulative volume U-curve (minutes since midnight ET -> fraction)
INTRADAY_VOLUME_CURVE: Tuple[Tuple[int, float], ...] = (
    (9 * 60 + 30, 0.00),   # 09:30
    (9 * 60 + 45, 0.09),   # 09:45
    (10 * 60 + 0, 0.16),   # 10:00
    (10 * 60 + 30, 0.25),  # 10:30
    (11 * 60 + 0, 0.33),   # 11:00
    (12 * 60 + 0, 0.45),   # 12:00
    (13 * 60 + 0, 0.54),   # 13:00
    (14 * 60 + 0, 0.64),   # 14:00
    (15 * 60 + 0, 0.75),   # 15:00
    (15 * 60 + 30, 0.84),  # 15:30
    (16 * 60 + 0, 1.00),   # 16:00
)

EARLY_SESSION_CAVEAT = (
    "First 15 minutes of regular trading — full-day volume pace estimates "
    "stabilize after 9:45–10:00 AM ET."
)

MIN_VOLUME_BASELINE_BARS = 10
VOLUME_BASELINE_WINDOW = 20


def intraday_volume_pace_fraction(et_dt: datetime) -> Optional[float]:
    """Return expected cumulative fraction of daily US ETF volume elapsed by ``et_dt``."""
    dt = et_dt.astimezone(ET) if et_dt.tzinfo is not None else et_dt
    minutes = dt.hour * 60 + dt.minute + dt.second / 60.0
    start_min = INTRADAY_VOLUME_CURVE[0][0]
    end_min = INTRADAY_VOLUME_CURVE[-1][0]
    if minutes < start_min:
        return None
    if minutes >= end_min:
        return 1.0

    for idx in range(len(INTRADAY_VOLUME_CURVE) - 1):
        m0, f0 = INTRADAY_VOLUME_CURVE[idx]
        m1, f1 = INTRADAY_VOLUME_CURVE[idx + 1]
        if m0 <= minutes <= m1:
            span = m1 - m0
            if span <= 0:
                return f1
            ratio = (minutes - m0) / span
            return f0 + ratio * (f1 - f0)
    return 1.0


def classify_rvol_band(rvol: Optional[float]) -> str:
    """Map numeric RVOL to qualitative participation band."""
    val = _finite(rvol)
    if val is None or val <= 0.0:
        return "Unavailable"
    if val < 0.75:
        return "Light"
    if val <= 1.25:
        return "Normal"
    if val <= 1.60:
        return "Elevated"
    return "Heavy"


def _compute_20d_avg_volume(bars: Sequence[Any]) -> Optional[float]:
    valid_vols = [
        float(b.volume)
        for b in bars
        if _finite(getattr(b, "volume", None)) is not None and float(b.volume) > 0.0
    ]
    recent = valid_vols[-VOLUME_BASELINE_WINDOW:]
    if len(recent) < MIN_VOLUME_BASELINE_BARS:
        return None
    return sum(recent) / len(recent)


def compute_benchmark_volume_snapshot(
    symbol: str,
    candles: Optional[Sequence[BarInput]],
    session: MarketSessionInfo,
    now: Optional[datetime] = None,
    *,
    live_price: Optional[float] = None,
    live_prev_close: Optional[float] = None,
    live_volume: Optional[float] = None,
) -> BenchmarkVolumeSnapshot:
    """Compute pace-adjusted RVOL, 20d completed baseline, and trend alignment for one ETF."""
    sym = symbol.upper().strip()
    et_now = _to_et(now)
    today_et = et_now.date()
    bars = clean_candles(candles)

    # Determine price and daily % change
    price = _finite(live_price)
    prev_close = _finite(live_prev_close)
    if price is None and bars:
        price = bars[-1].close

    if prev_close is None and bars:
        if session.state == "regular" and bars[-1].day == today_et and len(bars) >= 2:
            prev_close = bars[-2].close
        elif len(bars) >= 2:
            prev_close = bars[-2].close

    change_pct: Optional[float] = None
    if price is not None and prev_close is not None and prev_close > 0.0:
        change_pct = round(((price - prev_close) / prev_close) * 100.0, 2)

    # Trend and extension metrics from daily history (using live price if newer)
    closes = [b.close for b in bars]
    if price is not None and closes:
        if bars[-1].day == today_et:
            closes[-1] = price
        elif session.state == "regular":
            closes.append(price)

    sma20_val = sma(closes, 20)
    sma50_val = sma(closes, 50)
    sma200_val = sma(closes, 200)
    slope50_val = sma_slope_pct(closes, 50, lookback=10)
    atr14_val = atr(bars, 14)

    above_sma20 = (price > sma20_val) if (price is not None and sma20_val is not None) else None
    above_sma50 = (price > sma50_val) if (price is not None and sma50_val is not None) else None
    above_sma200 = (price > sma200_val) if (price is not None and sma200_val is not None) else None
    dist_sma20_atr: Optional[float] = None
    if price is not None and sma20_val is not None and atr14_val is not None and atr14_val > 0.0:
        dist_sma20_atr = round((price - sma20_val) / atr14_val, 2)

    # Volume calculation by session state
    current_volume: Optional[float] = None
    avg_20d: Optional[float] = None
    raw_rvol: Optional[float] = None
    paced_rvol: Optional[float] = None
    pace_fraction: Optional[float] = None
    band = "Unavailable"
    caveat: Optional[str] = None

    if session.state == "regular":
        # Strictly exclude today's in-progress bar from the 20-day completed baseline
        completed_bars = [b for b in bars if b.day < today_et]
        avg_20d = _compute_20d_avg_volume(completed_bars)

        live_vol = _finite(live_volume)
        if live_vol is not None and live_vol > 0.0:
            current_volume = live_vol
        elif bars and bars[-1].day == today_et:
            today_vol = _finite(bars[-1].volume)
            if today_vol is not None and today_vol > 0.0:
                current_volume = today_vol

        if current_volume is not None and avg_20d is not None and avg_20d > 0.0:
            raw_rvol = round(current_volume / avg_20d, 2)

        et_minutes = et_now.hour * 60 + et_now.minute + et_now.second / 60.0
        pace_fraction = intraday_volume_pace_fraction(et_now)

        if 9 * 60 + 30 <= et_minutes < 9 * 60 + 45:
            paced_rvol = None
            band = "Early session"
            caveat = EARLY_SESSION_CAVEAT
        elif (
            current_volume is not None
            and avg_20d is not None
            and avg_20d > 0.0
            and pace_fraction is not None
            and pace_fraction > 0.0
        ):
            paced_rvol = round((current_volume / pace_fraction) / avg_20d, 2)
            band = classify_rvol_band(paced_rvol)
    elif session.state == "pre_market":
        # Regular session has not opened yet — report prior completed session's closing RVOL
        completed_bars = [b for b in bars if b.day < today_et]
        if completed_bars:
            last_bar = completed_bars[-1]
            last_vol = _finite(last_bar.volume)
            if last_vol is not None and last_vol > 0.0:
                current_volume = last_vol
            prior_bars = [b for b in completed_bars if b.day < last_bar.day]
            avg_20d = _compute_20d_avg_volume(prior_bars)
            if current_volume is not None and avg_20d is not None and avg_20d > 0.0:
                raw_rvol = round(current_volume / avg_20d, 2)
                paced_rvol = raw_rvol
                pace_fraction = 1.0
                band = classify_rvol_band(raw_rvol)
            last_date_str = last_bar.day.isoformat()
        else:
            last_date_str = session.last_completed_session_date or "prior session"
        caveat = (
            f"Pre-market: regular session has not opened yet; "
            f"showing prior completed session ({last_date_str}) closing RVOL."
        )
    else:
        # after_hours or closed: unpaced final regular-session RVOL with exact session date
        if session.last_completed_session_date:
            try:
                target_day = date.fromisoformat(session.last_completed_session_date)
                completed_bars = [b for b in bars if b.day <= target_day]
            except ValueError:
                completed_bars = list(bars)
        else:
            completed_bars = list(bars)

        if completed_bars:
            last_bar = completed_bars[-1]
            last_vol = _finite(last_bar.volume)
            live_vol = _finite(live_volume)
            # Use today's live regular volume if bar volume is missing for today's after-hours session
            if last_vol is not None and last_vol > 0.0:
                current_volume = last_vol
            elif (
                session.state == "after_hours"
                and last_bar.day == today_et
                and live_vol is not None
                and live_vol > 0.0
            ):
                current_volume = live_vol
            prior_bars = [b for b in completed_bars if b.day < last_bar.day]
            avg_20d = _compute_20d_avg_volume(prior_bars)
            if current_volume is not None and avg_20d is not None and avg_20d > 0.0:
                raw_rvol = round(current_volume / avg_20d, 2)
                paced_rvol = raw_rvol
                pace_fraction = 1.0
                band = classify_rvol_band(raw_rvol)
            last_date_str = last_bar.day.isoformat()
        else:
            last_date_str = session.last_completed_session_date or "last session"
        caveat = f"Unpaced final regular-session RVOL ({last_date_str})."

    return BenchmarkVolumeSnapshot(
        symbol=sym,
        price=_round_opt(price, 2),
        change_pct=change_pct,
        current_volume=_round_opt(current_volume, 0),
        avg_20d_completed_volume=_round_opt(avg_20d, 0),
        raw_rvol=raw_rvol,
        paced_rvol=paced_rvol,
        pace_fraction=_round_opt(pace_fraction, 3),
        band=band,
        caveat=caveat,
        above_sma20=above_sma20,
        above_sma50=above_sma50,
        above_sma200=above_sma200,
        sma50_slope_pct=_round_opt(slope50_val, 2),
        dist_sma20_atr=dist_sma20_atr,
    )


def build_composite_volume_summary(
    components: Sequence[BenchmarkVolumeSnapshot],
    session: MarketSessionInfo,
) -> CompositeVolumeSummary:
    """Aggregate liquid benchmark ETF volume snapshots into a composite market reading."""
    comp_list = list(components)
    raw_vals = [c.raw_rvol for c in comp_list if _finite(c.raw_rvol) is not None]
    paced_vals = [c.paced_rvol for c in comp_list if _finite(c.paced_rvol) is not None]
    change_vals = [c.change_pct for c in comp_list if _finite(c.change_pct) is not None]

    comp_raw = round(sum(raw_vals) / len(raw_vals), 2) if raw_vals else None
    comp_paced = round(sum(paced_vals) / len(paced_vals), 2) if paced_vals else None

    is_early_session = any(c.band == "Early session" for c in comp_list)
    if is_early_session and comp_paced is None:
        band = "Early session"
        caveat = EARLY_SESSION_CAVEAT
    else:
        band = classify_rvol_band(comp_paced)
        caveats = [c.caveat for c in comp_list if c.caveat]
        caveat = caveats[0] if caveats else None

    # Pair volume band with price direction
    direction_context = ""
    if change_vals:
        avg_chg = sum(change_vals) / len(change_vals)
        pos = sum(1 for v in change_vals if v > 0.1)
        neg = sum(1 for v in change_vals if v < -0.1)
        if pos == len(change_vals) and avg_chg >= 0.2:
            direction_context = "on broad ETF gains"
        elif neg == len(change_vals) and avg_chg <= -0.2:
            direction_context = "on broad ETF selling"
        elif avg_chg >= 0.2:
            direction_context = "on positive ETF tone"
        elif avg_chg <= -0.2:
            direction_context = "on soft ETF tone"
        else:
            direction_context = "on flat/mixed index action"

    return CompositeVolumeSummary(
        composite_paced_rvol=comp_paced,
        composite_raw_rvol=comp_raw,
        band=band,
        direction_context=direction_context,
        caveat=caveat,
        components=comp_list,
    )
