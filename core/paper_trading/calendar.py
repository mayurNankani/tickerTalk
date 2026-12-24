"""NYSE regular-session calendar for the covered years. Pure: all times are injected.

Source (checked 2026-12-23): NYSE "Holidays & Trading Hours",
https://www.nyse.com/trade/hours-calendars

Years not listed in ``COVERED_YEARS`` have no session, so no entries are possible.
Unscheduled closures announced after the source date are not represented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from core.paper_trading import constants as c

MARKET_TZ = ZoneInfo("America/New_York")
CALENDAR_SOURCE = "https://www.nyse.com/trade/hours-calendars"
COVERED_YEARS = frozenset({2026, 2027})

REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)

HOLIDAYS = frozenset(
    {
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
        date(2027, 1, 1),
        date(2027, 1, 18),
        date(2027, 2, 15),
        date(2027, 3, 26),
        date(2027, 5, 31),
        date(2027, 6, 18),
        date(2027, 7, 5),
        date(2027, 9, 6),
        date(2027, 11, 25),
        date(2027, 12, 24),
    }
)
EARLY_CLOSES = frozenset({date(2026, 11, 27), date(2026, 12, 24), date(2027, 11, 26)})


@dataclass(frozen=True)
class Session:
    """One trading session. All datetimes are America/New_York aware.

    ``first_entry_minute`` and ``last_entry_minute`` are bar labels (bar start times).
    ``flatten_at`` is a clock instant.
    """

    day: date
    open_at: datetime
    close_at: datetime
    first_entry_minute: datetime
    last_entry_minute: datetime
    flatten_at: datetime
    early_close: bool


def to_market_time(value: str | datetime) -> datetime:
    """Parse an aware ISO string or datetime into New York time. Naive values are rejected."""
    parsed = (
        datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    )
    if parsed.tzinfo is None:
        raise ValueError("Timestamps must include a timezone.")
    return parsed.astimezone(MARKET_TZ)


def floor_minute(value: str | datetime) -> datetime:
    return to_market_time(value).replace(second=0, microsecond=0)


def last_completed_minute(as_of: str | datetime) -> datetime:
    """Label of the newest bar that can be complete at ``as_of``."""
    return floor_minute(as_of) - timedelta(minutes=1)


def is_covered(day: date) -> bool:
    return day.year in COVERED_YEARS


def session_for(value: date | str | datetime) -> Session | None:
    """Session for a New York date (or the NY date of an instant); None if there is none."""
    if isinstance(value, (str, datetime)):
        day = to_market_time(value).date()
    else:
        day = value
    if not is_covered(day) or day.weekday() >= 5 or day in HOLIDAYS:
        return None
    early = day in EARLY_CLOSES
    open_at = datetime.combine(day, REGULAR_OPEN, MARKET_TZ)
    close_at = datetime.combine(day, EARLY_CLOSE if early else REGULAR_CLOSE, MARKET_TZ)
    return Session(
        day=day,
        open_at=open_at,
        close_at=close_at,
        first_entry_minute=datetime.combine(
            day, time(c.FIRST_ENTRY_HOUR, c.FIRST_ENTRY_MINUTE), MARKET_TZ
        ),
        last_entry_minute=close_at - timedelta(minutes=c.LAST_ENTRY_BEFORE_CLOSE_MINUTES),
        flatten_at=close_at - timedelta(minutes=c.FLATTEN_BEFORE_CLOSE_MINUTES),
        early_close=early,
    )


def is_regular_session_bar(bar_start: str | datetime) -> bool:
    local = to_market_time(bar_start)
    session = session_for(local.date())
    return session is not None and session.open_at <= local < session.close_at


def is_entry_check_minute(bar_start: str | datetime) -> bool:
    """True if the bar with this label triggers a 15-minute entry evaluation."""
    local = floor_minute(bar_start)
    session = session_for(local.date())
    return (
        session is not None
        and session.first_entry_minute <= local <= session.last_entry_minute
        and local.minute % c.ENTRY_INTERVAL_MINUTES == 0
    )


def risk_period_keys(timestamp: str | datetime) -> tuple[str, str]:
    """New York daily key and Monday-start weekly key."""
    local = to_market_time(timestamp)
    week_start = local.date() - timedelta(days=local.weekday())
    return local.date().isoformat(), week_start.isoformat()
