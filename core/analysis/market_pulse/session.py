"""US NYSE holiday calendar and market session classifier.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import math
from typing import Any, Optional, Set
from zoneinfo import ZoneInfo

from core.models.market_pulse import MarketSessionInfo

ET = ZoneInfo("America/New_York")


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
