"""Pure domain analytics for US broad-market pulse, intraday volume pacing, and regime posture.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
import math
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from core.analysis.technical.indicators import (
    SECTOR_ETF_MAP,
    BarInput,
    atr,
    clean_candles,
    sma,
    sma_slope_pct,
)
from core.analysis.technical.regime import classify_market_regime
from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    CompositeVolumeSummary,
    IndexQuoteSnapshot,
    MarketHeadline,
    MarketPulseReport,
    MarketRegimePosture,
    MarketSessionInfo,
    SectorBreadthSnapshot,
    SectorPerformance,
    VolatilityRatesSnapshot,
)

ET = ZoneInfo("America/New_York")

INDEX_DISPLAY_NAMES: Dict[str, str] = {
    "^GSPC": "S&P 500",
    "^IXIC": "Nasdaq",
    "^DJI": "Dow Jones",
    "^RUT": "Russell 2000",
}

BENCHMARK_ETF_SYMBOLS: Tuple[str, ...] = ("SPY", "QQQ", "IWM")

CYCLICAL_SECTOR_ETFS: frozenset[str] = frozenset(
    {"XLK", "XLY", "XLI", "XLF", "XLB", "XLC", "XLE"}
)
DEFENSIVE_SECTOR_ETFS: frozenset[str] = frozenset({"XLP", "XLU", "XLV", "XLRE"})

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


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _round_opt(value: Optional[float], ndigits: int = 2) -> Optional[float]:
    num = _finite(value)
    return round(num, ndigits) if num is not None else None


# ---------------------------------------------------------------------------
# US NYSE Holiday Calendar & Market Session Classifier
# ---------------------------------------------------------------------------


def _gregorian_easter(year: int) -> date:
    """Compute Gregorian Easter Sunday using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l_val = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_val) // 451
    month = (h + l_val - 7 * m + 114) // 31
    day = ((h + l_val - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th occurrence (1-indexed) of ``weekday`` (Mon=0..Sun=6) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    """Return the last occurrence of ``weekday`` (Mon=0..Sun=6) in month."""
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _observed_fixed(year: int, month: int, day: int) -> date:
    """Apply NYSE weekend observation rule (Sat -> Fri, Sun -> Mon)."""
    actual = date(year, month, day)
    if actual.weekday() == 5:
        return actual - timedelta(days=1)
    if actual.weekday() == 6:
        return actual + timedelta(days=1)
    return actual


def us_market_holidays(year: int) -> Set[date]:
    """Return the set of NYSE full-day market holidays falling in ``year``."""
    holidays: Set[date] = set()

    # New Year's Day (Jan 1; Sat -> Dec 31 of prior year, Sun -> Jan 2)
    jan1 = date(year, 1, 1)
    if jan1.weekday() == 6:
        holidays.add(date(year, 1, 2))
    elif jan1.weekday() < 5:
        holidays.add(jan1)
    # If next year's Jan 1 falls on Saturday, NYSE observes it on Dec 31 of this year
    if date(year + 1, 1, 1).weekday() == 5:
        holidays.add(date(year, 12, 31))

    # Martin Luther King Jr. Day — 3rd Monday of January
    holidays.add(_nth_weekday_of_month(year, 1, 0, 3))
    # Presidents' Day — 3rd Monday of February
    holidays.add(_nth_weekday_of_month(year, 2, 0, 3))
    # Good Friday — Friday before Easter Sunday
    holidays.add(_gregorian_easter(year) - timedelta(days=2))
    # Memorial Day — last Monday of May
    holidays.add(_last_weekday_of_month(year, 5, 0))
    # Juneteenth National Independence Day — June 19 (NYSE observed starting 2022)
    if year >= 2022:
        holidays.add(_observed_fixed(year, 6, 19))
    # Independence Day — July 4
    holidays.add(_observed_fixed(year, 7, 4))
    # Labor Day — 1st Monday of September
    holidays.add(_nth_weekday_of_month(year, 9, 0, 1))
    # Thanksgiving Day — 4th Thursday of November
    holidays.add(_nth_weekday_of_month(year, 11, 3, 4))
    # Christmas Day — December 25
    holidays.add(_observed_fixed(year, 12, 25))

    return holidays


def is_us_trading_day(day: date) -> bool:
    """Return True when ``day`` is a regular NYSE weekday trading session."""
    return day.weekday() < 5 and day not in us_market_holidays(day.year)


def previous_us_trading_day(day: date) -> date:
    """Return the most recent US trading day strictly before ``day``."""
    cursor = day - timedelta(days=1)
    while not is_us_trading_day(cursor):
        cursor -= timedelta(days=1)
    return cursor


def _to_et(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now(timezone.utc).astimezone(ET)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc).astimezone(ET)
    return now.astimezone(ET)


def _format_et_timestamp(et_dt: datetime) -> str:
    clock = et_dt.strftime("%I:%M %p").lstrip("0")
    return f"{et_dt.strftime('%b')} {et_dt.day}, {et_dt.year} · {clock} ET"


def classify_us_market_session(now: Optional[datetime] = None) -> MarketSessionInfo:
    """Classify current US equity market session state in America/New_York time."""
    et_now = _to_et(now)
    today = et_now.date()
    as_of_et = _format_et_timestamp(et_now)

    if not is_us_trading_day(today):
        last_session = previous_us_trading_day(today)
        return MarketSessionInfo(
            state="closed",
            label="Market Closed",
            is_open=False,
            as_of_et=as_of_et,
            last_completed_session_date=last_session.isoformat(),
            delay_note="US equity markets closed (weekend/holiday)",
        )

    current_time = et_now.time()
    if time(9, 30) <= current_time < time(16, 0):
        last_session = previous_us_trading_day(today)
        return MarketSessionInfo(
            state="regular",
            label="Market Open",
            is_open=True,
            as_of_et=as_of_et,
            last_completed_session_date=last_session.isoformat(),
            delay_note="Quotes may be delayed ~15 min",
        )
    if time(4, 0) <= current_time < time(9, 30):
        last_session = previous_us_trading_day(today)
        return MarketSessionInfo(
            state="pre_market",
            label="Pre-Market",
            is_open=False,
            as_of_et=as_of_et,
            last_completed_session_date=last_session.isoformat(),
            delay_note="Regular session opens 9:30 AM ET",
        )
    if time(16, 0) <= current_time < time(20, 0):
        return MarketSessionInfo(
            state="after_hours",
            label="After-Hours",
            is_open=False,
            as_of_et=as_of_et,
            last_completed_session_date=today.isoformat(),
            delay_note="Regular-session close",
        )

    # Overnight closed (before 04:00 ET or >= 20:00 ET on a trading day)
    last_session = today if current_time >= time(20, 0) else previous_us_trading_day(today)
    return MarketSessionInfo(
        state="closed",
        label="Market Closed",
        is_open=False,
        as_of_et=as_of_et,
        last_completed_session_date=last_session.isoformat(),
        delay_note="US equity markets closed",
    )


# ---------------------------------------------------------------------------
# Intraday Volume Pacing & Benchmark Volume Snapshots
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Index, Volatility/Rates, and Sector Breadth Builders
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# 4-Pillar Market Regime Synthesis
# ---------------------------------------------------------------------------


def synthesize_market_regime_posture(
    *,
    spy_candles: Optional[Sequence[BarInput]] = None,
    vix_candles: Optional[Sequence[BarInput]] = None,
    indices: Sequence[IndexQuoteSnapshot] = (),
    volume: Optional[CompositeVolumeSummary] = None,
    volatility_rates: Optional[VolatilityRatesSnapshot] = None,
    sector_breadth: Optional[SectorBreadthSnapshot] = None,
) -> MarketRegimePosture:
    """Synthesize a 4-pillar US market regime posture reusing ``classify_market_regime``."""
    base_regime, regime_vix, spy_above_200, spy_slope_50 = classify_market_regime(
        spy_candles=spy_candles,
        vix_candles=vix_candles,
    )

    supporting: List[str] = []
    cautionary: List[str] = []

    # --- Pillar 1: Primary Trend & Extension (0..100) ---
    trend_score: Optional[float] = None
    components = volume.components if volume else []
    by_etf = {c.symbol: c for c in components}
    spy_comp = by_etf.get("SPY")

    if base_regime != "unknown" or any(c.above_sma50 is not None for c in components):
        score = 50.0
        if base_regime == "risk_on":
            score += 18.0
        elif base_regime == "risk_off":
            score -= 22.0

        above_200_count = sum(1 for c in components if c.above_sma200 is True)
        below_200_count = sum(1 for c in components if c.above_sma200 is False)
        above_50_count = sum(1 for c in components if c.above_sma50 is True)
        below_50_count = sum(1 for c in components if c.above_sma50 is False)

        score += (above_200_count - below_200_count) * 6.0
        score += (above_50_count - below_50_count) * 4.0

        if spy_slope_50 is not None:
            if spy_slope_50 > 0.3:
                score += 6.0
            elif spy_slope_50 < -0.3:
                score -= 6.0

        # Extension guard
        spy_ext = spy_comp.dist_sma20_atr if spy_comp else None
        if spy_ext is not None:
            if spy_ext >= 2.0:
                score -= 6.0
                cautionary.append(
                    f"SPY is stretched +{spy_ext:.1f} ATR above its 20-day SMA, raising near-term pullback risk."
                )
            elif spy_ext <= -2.0:
                cautionary.append(
                    f"SPY is extended {spy_ext:.1f} ATR below its 20-day SMA, reflecting sharp downside pressure."
                )

        if spy_above_200 is True:
            slope_note = (
                f" with a rising 50-day SMA ({spy_slope_50:+.2f}%)"
                if spy_slope_50 is not None and spy_slope_50 > 0
                else ""
            )
            supporting.append(f"Primary trend remains constructive with SPY above its 200-day SMA{slope_note}.")
        elif spy_above_200 is False:
            cautionary.append("SPY is trading below its 200-day SMA, signaling a weakened primary trend.")

        if above_50_count == 3:
            supporting.append("All three core benchmark ETFs (SPY, QQQ, IWM) are holding above their 50-day SMAs.")
        elif below_50_count >= 2:
            cautionary.append("Majority of core benchmark ETFs (SPY/QQQ/IWM) are below their 50-day SMAs.")

        trend_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 2: Intraday Momentum & Breadth (0..100) ---
    breadth_score: Optional[float] = None
    idx_changes = [i.change_pct for i in indices if _finite(i.change_pct) is not None]
    has_sectors = sector_breadth is not None and sector_breadth.total_count > 0
    if idx_changes or has_sectors:
        score = 50.0
        if idx_changes:
            avg_idx = sum(idx_changes) / len(idx_changes)
            score += max(-20.0, min(20.0, avg_idx * 12.0))
            pos_idx = sum(1 for v in idx_changes if v > 0)
            neg_idx = sum(1 for v in idx_changes if v < 0)
            if pos_idx == len(idx_changes) and avg_idx >= 0.25:
                supporting.append(
                    f"All {len(idx_changes)} major US indices are advancing (avg {avg_idx:+.2f}%)."
                )
            elif neg_idx == len(idx_changes) and avg_idx <= -0.25:
                cautionary.append(
                    f"All {len(idx_changes)} major US indices are lower (avg {avg_idx:+.2f}%)."
                )

        if has_sectors and sector_breadth is not None:
            adv_ratio = sector_breadth.advancing_count / sector_breadth.total_count
            score += (adv_ratio - 0.5) * 40.0
            if adv_ratio >= 0.7:
                supporting.append(
                    f"Broad sector participation with {sector_breadth.advancing_count}/{sector_breadth.total_count} SPDR sectors green."
                )
            elif adv_ratio <= 0.35:
                cautionary.append(
                    f"Weak sector breadth with only {sector_breadth.advancing_count}/{sector_breadth.total_count} SPDR sectors advancing."
                )

            if sector_breadth.rotation_tilt == "Cyclical / Risk-On":
                score += 6.0
                supporting.append("Sector rotation favors cyclicals over defensives.")
            elif sector_breadth.rotation_tilt == "Defensive":
                score -= 6.0
                cautionary.append("Defensive sectors are outperforming cyclicals, indicating cautious positioning.")

            if sector_breadth.rsp_spy_spread_pct is not None:
                spread = sector_breadth.rsp_spy_spread_pct
                if spread >= 0.25:
                    score += 5.0
                    supporting.append(
                        f"Equal-weight S&P (RSP) leads SPY by {spread:+.2f}%, confirming broader participation."
                    )
                elif spread <= -0.35:
                    score -= 5.0
                    cautionary.append(
                        f"Equal-weight S&P (RSP) trails SPY by {spread:+.2f}%, pointing to narrow mega-cap leadership."
                    )

        breadth_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 3: Volatility & Rates (0..100) ---
    vol_rates_score: Optional[float] = None
    vix_val = volatility_rates.vix_level if volatility_rates else regime_vix
    vix_chg = volatility_rates.vix_change_pct if volatility_rates else None
    tnx_bps = volatility_rates.tnx_change_bps if volatility_rates else None

    if vix_val is not None or tnx_bps is not None:
        score = 50.0
        if vix_val is not None:
            if vix_val < 15.0:
                score += 22.0
                supporting.append(f"VIX is low at {vix_val:.2f}, signaling calm implied volatility.")
            elif vix_val < 20.0:
                score += 10.0
                supporting.append(f"VIX is contained at {vix_val:.2f} (Normal band).")
            elif vix_val < 28.0:
                score -= 12.0
                cautionary.append(f"VIX is elevated at {vix_val:.2f}, indicating wider expected daily swings.")
            else:
                score -= 30.0
                cautionary.append(f"VIX is in High/Stress territory at {vix_val:.2f}, signaling heightened tail risk.")

            if vix_chg is not None:
                if vix_chg >= 8.0:
                    score -= 8.0
                    cautionary.append(f"VIX is spiking {vix_chg:+.1f}% intraday.")
                elif vix_chg <= -6.0:
                    score += 5.0

        if tnx_bps is not None:
            if tnx_bps >= 8.0:
                score -= 10.0
                cautionary.append(f"10Y Treasury yield jumped {tnx_bps:+.1f} bps, adding valuation pressure.")
            elif tnx_bps <= -8.0:
                score += 6.0
                supporting.append(f"10Y Treasury yield eased {tnx_bps:+.1f} bps, reducing rate pressure.")

        vol_rates_score = round(max(0.0, min(100.0, score)), 1)

    # --- Pillar 4: Volume Conviction (0..100) ---
    volume_score: Optional[float] = None
    if volume is not None and volume.composite_paced_rvol is not None:
        rvol = volume.composite_paced_rvol
        avg_etf_chg = (
            sum(c.change_pct for c in components if c.change_pct is not None)
            / max(1, sum(1 for c in components if c.change_pct is not None))
            if components
            else 0.0
        )
        score = 50.0
        if rvol >= 1.25:
            if avg_etf_chg >= 0.2:
                score = 72.0 if rvol > 1.60 else 65.0
                supporting.append(
                    f"Composite ETF volume is {volume.band.lower()} ({rvol:.2f}x paced RVOL) {volume.direction_context or 'on gains'}."
                )
            elif avg_etf_chg <= -0.2:
                score = 25.0 if rvol > 1.60 else 35.0
                cautionary.append(
                    f"Composite ETF volume is {volume.band.lower()} ({rvol:.2f}x paced RVOL) {volume.direction_context or 'on declines'}, confirming active distribution."
                )
            else:
                score = 50.0
                cautionary.append(
                    f"Volume is {volume.band.lower()} ({rvol:.2f}x) despite mixed price action, signaling two-way churn."
                )
        elif rvol < 0.75:
            score = 45.0
            cautionary.append(
                f"Composite ETF volume is light ({rvol:.2f}x paced RVOL), suggesting lower institutional conviction."
            )
        else:
            score = 55.0 if avg_etf_chg >= 0 else 45.0
            supporting.append(f"ETF trading volume is tracking in line with the 20-day average ({rvol:.2f}x).")
        volume_score = round(score, 1)
    elif volume is not None and volume.band == "Early session":
        volume_score = 50.0
        cautionary.append(EARLY_SESSION_CAVEAT)

    # Weighted composite across available pillars
    pillar_weights = {
        "trend": (trend_score, 0.35),
        "breadth": (breadth_score, 0.30),
        "volatility_rates": (vol_rates_score, 0.25),
        "volume": (volume_score, 0.10),
    }
    weighted_sum = 0.0
    total_weight = 0.0
    for score_val, w in pillar_weights.values():
        if score_val is not None:
            weighted_sum += score_val * w
            total_weight += w

    composite = (weighted_sum / total_weight) if total_weight > 0.0 else 50.0

    # Determine regime code with VIX stress & primary-trend guardrails
    if (vix_val is not None and vix_val >= 28.0) or (base_regime == "risk_off" and composite < 55.0):
        regime_code = "risk_off"
    elif composite >= 60.0 and base_regime != "risk_off":
        regime_code = "risk_on"
    elif composite <= 40.0:
        regime_code = "risk_off"
    else:
        regime_code = "cautious"

    label_map = {
        "risk_on": ("Constructive / Risk-On", "Risk-On"),
        "cautious": ("Mixed / Cautious", "Cautious"),
        "risk_off": ("Defensive / Risk-Off", "Risk-Off"),
    }
    regime_label, pill_label = label_map[regime_code]

    # Always guarantee non-empty supporting & cautionary signals for balanced framing
    if not supporting:
        supporting.append(
            "Sharp selloffs or stressed readings can still produce abrupt short-covering bounces; "
            "long-term investors generally weigh multi-year goals over single-day swings."
        )
    if not cautionary:
        cautionary.append(
            "Constructive intraday conditions can still reverse on macro headlines or near-term "
            "extension — manage risk rather than chasing strength."
        )

    summary_map = {
        "risk_on": "Trend, breadth, and volatility conditions lean constructive, though near-term reversals remain possible.",
        "cautious": "Cross-market signals are mixed across trend, breadth, volatility, and participation — favoring selectivity over aggressive bets.",
        "risk_off": "Elevated stress or weak trend/breadth conditions point to a defensive posture with heightened whipsaw risk.",
    }

    return MarketRegimePosture(
        regime_code=regime_code,
        regime_label=regime_label,
        pill_label=pill_label,
        pillar_scores={
            "trend": trend_score,
            "breadth": breadth_score,
            "volatility_rates": vol_rates_score,
            "volume": volume_score,
        },
        supporting_signals=supporting[:4],
        cautionary_signals=cautionary[:4],
        summary=summary_map[regime_code],
    )


# ---------------------------------------------------------------------------
# Pure Report Assembler
# ---------------------------------------------------------------------------


def _extract_quote_from_candles(
    candles: Optional[Sequence[BarInput]],
    live: Optional[Mapping[str, Optional[float]]],
    session: MarketSessionInfo,
    today_et: date,
    *,
    allow_volume: bool = True,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]:
    """Combine live fast_info overlay with daily candles safely (never reading ^ volume)."""
    bars = clean_candles(candles)
    live = live or {}

    price = _finite(live.get("price"))
    prev_close = _finite(live.get("prev_close"))
    day_high = _finite(live.get("day_high"))
    day_low = _finite(live.get("day_low"))
    volume = _finite(live.get("volume")) if allow_volume else None

    if bars:
        latest = bars[-1]
        if price is None:
            price = latest.close
        if day_high is None:
            day_high = latest.high
        if day_low is None:
            day_low = latest.low
        if prev_close is None:
            if session.state == "regular" and latest.day == today_et and len(bars) >= 2:
                prev_close = bars[-2].close
            elif len(bars) >= 2:
                prev_close = bars[-2].close
        if allow_volume and volume is None and latest.volume is not None and latest.volume > 0.0:
            volume = latest.volume

    return price, prev_close, day_high, day_low, volume


def assemble_market_pulse_report(
    *,
    candles_by_symbol: Mapping[str, Sequence[BarInput]],
    live_quotes: Mapping[str, Mapping[str, Optional[float]]] = (),  # type: ignore[assignment]
    movers: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    headlines: Optional[Sequence[Any]] = None,
    now: Optional[datetime] = None,
) -> MarketPulseReport:
    """Assemble a full ``MarketPulseReport`` from fetched raw market data (pure, deterministic)."""
    utc_now = (
        now.astimezone(timezone.utc)
        if (now is not None and now.tzinfo is not None)
        else (now.replace(tzinfo=timezone.utc) if now is not None else datetime.now(timezone.utc))
    )
    et_now = utc_now.astimezone(ET)
    today_et = et_now.date()
    session = classify_us_market_session(utc_now)
    quotes_map = dict(live_quotes) if isinstance(live_quotes, Mapping) else {}
    unavailable_sections: List[str] = []

    # 1. Major US Indices (NEVER read volume for ^ symbols)
    indices: List[IndexQuoteSnapshot] = []
    for sym, display_name in INDEX_DISPLAY_NAMES.items():
        px, prev, hi, lo, _ = _extract_quote_from_candles(
            candles_by_symbol.get(sym),
            quotes_map.get(sym),
            session,
            today_et,
            allow_volume=False,
        )
        snap = build_index_quote_snapshot(
            sym, display_name, price=px, prev_close=prev, day_high=hi, day_low=lo
        )
        if snap is not None:
            indices.append(snap)
    if not indices:
        unavailable_sections.append("indices")

    # 2. Benchmark ETF Volume & Trend (SPY, QQQ, IWM)
    etf_components: List[BenchmarkVolumeSnapshot] = []
    for sym in BENCHMARK_ETF_SYMBOLS:
        cands = candles_by_symbol.get(sym)
        live = quotes_map.get(sym) or {}
        if not cands and _finite(live.get("price")) is None:
            continue
        etf_components.append(
            compute_benchmark_volume_snapshot(
                sym,
                cands,
                session,
                utc_now,
                live_price=_finite(live.get("price")),
                live_prev_close=_finite(live.get("prev_close")),
                live_volume=_finite(live.get("volume")),
            )
        )
    volume_summary = (
        build_composite_volume_summary(etf_components, session) if etf_components else None
    )
    if volume_summary is None or (
        volume_summary.composite_paced_rvol is None
        and volume_summary.composite_raw_rvol is None
        and volume_summary.band == "Unavailable"
    ):
        unavailable_sections.append("volume")

    # Check total feed availability: if BOTH indices and benchmark ETFs failed, unavailable
    if not indices and not etf_components:
        return MarketPulseReport(
            available=False,
            unavailable_reason=(
                "Live US market index and benchmark ETF feeds are temporarily unavailable."
            ),
            session=session,
            posture=None,
            indices=[],
            volume=None,
            volatility_rates=None,
            sector_breadth=None,
            movers={},
            headlines=[],
            unavailable_sections=[
                "indices",
                "volume",
                "volatility_rates",
                "sector_breadth",
                "movers",
                "headlines",
            ],
            as_of_utc=utc_now.isoformat(),
        )

    # 3. Volatility & Rates (^VIX and ^TNX — NEVER read volume for ^ symbols)
    vix_px, vix_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("^VIX"),
        quotes_map.get("^VIX"),
        session,
        today_et,
        allow_volume=False,
    )
    tnx_px, tnx_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("^TNX"),
        quotes_map.get("^TNX"),
        session,
        today_et,
        allow_volume=False,
    )
    volatility_rates = build_volatility_rates_snapshot(
        vix_level=vix_px,
        vix_prev_close=vix_prev,
        tnx_yield_pct=tnx_px,
        tnx_prev_close=tnx_prev,
    )
    if volatility_rates.vix_level is None and volatility_rates.tnx_yield_pct is None:
        unavailable_sections.append("volatility_rates")

    # 4. Sector Breadth (11 SPDR ETFs + RSP vs SPY spread)
    sector_items: List[SectorPerformance] = []
    for sector_name, etf_sym in SECTOR_ETF_MAP.items():
        px, prev, _, _, _ = _extract_quote_from_candles(
            candles_by_symbol.get(etf_sym),
            quotes_map.get(etf_sym),
            session,
            today_et,
            allow_volume=False,
        )
        if px is not None and px > 0.0:
            chg = (
                round(((px - prev) / prev) * 100.0, 2)
                if (prev is not None and prev > 0.0)
                else None
            )
            sector_items.append(
                SectorPerformance(
                    symbol=etf_sym,
                    sector=sector_name,
                    price=round(px, 2),
                    change_pct=chg,
                )
            )

    rsp_px, rsp_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("RSP"),
        quotes_map.get("RSP"),
        session,
        today_et,
        allow_volume=False,
    )
    rsp_chg = (
        round(((rsp_px - rsp_prev) / rsp_prev) * 100.0, 2)
        if (rsp_px is not None and rsp_prev is not None and rsp_prev > 0.0)
        else None
    )
    spy_comp = next((c for c in etf_components if c.symbol == "SPY"), None)
    spy_chg = spy_comp.change_pct if spy_comp else None

    sector_breadth = build_sector_breadth_snapshot(
        sector_items,
        rsp_change_pct=rsp_chg,
        spy_change_pct=spy_chg,
    )
    if sector_breadth.total_count == 0:
        unavailable_sections.append("sector_breadth")

    # 5. 4-Pillar Regime Posture
    posture = synthesize_market_regime_posture(
        spy_candles=candles_by_symbol.get("SPY"),
        vix_candles=candles_by_symbol.get("^VIX"),
        indices=indices,
        volume=volume_summary,
        volatility_rates=volatility_rates,
        sector_breadth=sector_breadth if sector_breadth.total_count > 0 else None,
    )

    # 6. Movers (fail-open)
    clean_movers = dict(movers) if isinstance(movers, dict) else {}
    if not any(clean_movers.get(k) for k in ("gainers", "losers", "most_active")):
        unavailable_sections.append("movers")

    # 7. Market Headlines (fail-open)
    parsed_headlines: List[MarketHeadline] = []
    for item in headlines or ():
        if isinstance(item, MarketHeadline):
            if item.headline and item.url:
                parsed_headlines.append(item)
        elif isinstance(item, Mapping):
            hl = str(item.get("headline") or item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            src = str(item.get("source") or "").strip()
            pub = item.get("published_at") or item.get("datetime")
            pub_str = str(pub).strip() if pub else None
            if hl and url:
                parsed_headlines.append(
                    MarketHeadline(headline=hl, url=url, source=src, published_at=pub_str)
                )
    if not parsed_headlines:
        unavailable_sections.append("headlines")

    return MarketPulseReport(
        available=True,
        unavailable_reason=None,
        session=session,
        posture=posture,
        indices=indices,
        volume=volume_summary,
        volatility_rates=volatility_rates,
        sector_breadth=sector_breadth if sector_breadth.total_count > 0 else None,
        movers=clean_movers,
        headlines=parsed_headlines[:3],
        unavailable_sections=unavailable_sections,
        as_of_utc=utc_now.isoformat(),
    )
