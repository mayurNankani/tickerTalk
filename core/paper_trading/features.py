"""Per-symbol intraday features from completed, regular-session, same-day 1-minute bars.

A bar is a mapping with ``timestamp`` (bar start, aware ISO string or datetime),
``close``, ``volume`` and optionally ``trade_value`` and ``low``. Missing minutes are
never filled. Input order does not matter.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    Session,
    is_covered,
    last_completed_minute,
    session_for,
    to_market_time,
)

FEATURE_SCHEMA_VERSION = "intraday-30m-vwap-v1"
MOMENTUM_ONLY_FEATURE_SCHEMA_VERSION = "intraday-30m-no-vwap-v1"

PROBLEM_CALENDAR = "calendar_unavailable"
PROBLEM_CLOSED = "market_closed"
PROBLEM_STALE = "stale_data"
PROBLEM_INSUFFICIENT = "insufficient_data"


@dataclass(frozen=True)
class MinuteBar:
    minute: datetime  # New York bar start
    close: float
    low: float
    volume: float
    trade_value: float
    open: float | None = None
    high: float | None = None

    def __post_init__(self) -> None:
        if self.open is None:
            object.__setattr__(self, "open", self.close)
        if self.high is None:
            object.__setattr__(self, "high", self.close)


@dataclass(frozen=True)
class Features:
    """JSON-serializable model-ready row. Uses nothing after ``last_bar_at``."""

    schema_version: str
    symbol: str
    session_date: str
    last_bar_at: str
    close: float
    return_30m: float
    vwap: float | None
    vwap_distance: float | None  # close / vwap - 1
    volatility: float  # per-minute root mean square return in the window
    vwap_coverage: float  # observed / expected session minutes since the open
    window_missing_minutes: int
    window_max_consecutive_missing: int
    anchor_offset_minutes: int  # minutes the return anchor is later than 30 minutes ago
    minutes_since_open: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class FeatureResult:
    symbol: str
    features: Features | None
    problem: str | None = None
    has_gaps: bool = False


def session_bars(
    bars: Iterable[Mapping], session: Session, up_to: datetime
) -> dict[datetime, MinuteBar]:
    """Valid regular-session bars of one session, labelled ``<= up_to``, keyed by minute.

    Invalid rows are treated as missing. Conflicting rows for one minute are all
    discarded, so the result never depends on arrival order.
    """
    found: dict[datetime, MinuteBar] = {}
    conflicted: set[datetime] = set()
    for row in bars:
        try:
            minute = to_market_time(row["timestamp"])
            close = float(row["close"])
            volume = float(row["volume"])
            low = float(row["low"] if row.get("low") is not None else close)
            open_price = float(row["open"] if row.get("open") is not None else close)
            high = float(row["high"] if row.get("high") is not None else close)
            trade_value = float(row.get("trade_value") or close * volume)
        except (KeyError, TypeError, ValueError):
            continue
        if minute.second or minute.microsecond:
            continue
        if not (session.open_at <= minute < session.close_at and minute <= up_to):
            continue
        if not all(
            math.isfinite(value) for value in (close, volume, low, open_price, high, trade_value)
        ):
            continue
        if close <= 0 or low <= 0 or open_price <= 0 or high <= 0 or volume < 0 or trade_value < 0:
            continue
        bar = MinuteBar(minute, close, low, volume, trade_value, open=open_price, high=high)
        if minute in found and found[minute] != bar:
            conflicted.add(minute)
        found[minute] = bar
    return {minute: found[minute] for minute in sorted(found) if minute not in conflicted}


def vwap_at(bars: Mapping[datetime, MinuteBar], minute: datetime) -> float | None:
    """Session VWAP over observed bars up to and including ``minute``."""
    included = [bar for label, bar in bars.items() if label <= minute]
    volume = sum(bar.volume for bar in included)
    if volume <= 0:
        return None
    value = sum(bar.trade_value for bar in included) / volume
    return value if value > 0 else None


def compute_features(
    symbol: str, bars: Iterable[Mapping], as_of: str | datetime, *, use_vwap: bool = True
) -> FeatureResult:
    """Features as of the last minute completed before ``as_of``."""
    last = last_completed_minute(as_of)
    if not is_covered(last.date()):
        return FeatureResult(symbol, None, PROBLEM_CALENDAR)
    session = session_for(last.date())
    if session is None or not session.open_at <= last < session.close_at:
        return FeatureResult(symbol, None, PROBLEM_CLOSED)

    observed = session_bars(bars, session, last)
    if last not in observed:
        return FeatureResult(symbol, None, PROBLEM_STALE, has_gaps=bool(observed))

    start = last - timedelta(minutes=c.MOMENTUM_WINDOW_MINUTES)
    if start < session.open_at:
        return FeatureResult(symbol, None, PROBLEM_INSUFFICIENT)

    missing = longest = run = 0
    present: list[MinuteBar] = []
    for offset in range(c.MOMENTUM_WINDOW_MINUTES + 1):
        bar = observed.get(start + timedelta(minutes=offset))
        if bar is None:
            missing += 1
            run += 1
            longest = max(longest, run)
        else:
            run = 0
            present.append(bar)
    if missing > c.MAX_MISSING_MINUTES or longest > c.MAX_CONSECUTIVE_MISSING_MINUTES:
        return FeatureResult(symbol, None, PROBLEM_INSUFFICIENT, has_gaps=True)

    vwap = vwap_at(observed, last)
    if vwap is None and use_vwap:
        return FeatureResult(symbol, None, PROBLEM_INSUFFICIENT, has_gaps=missing > 0)

    squared = 0.0
    spanned = 0.0
    for left, right in zip(present, present[1:], strict=False):
        squared += (right.close / left.close - 1) ** 2
        spanned += (right.minute - left.minute).total_seconds() / 60
    close = observed[last].close
    since_open = int((last - session.open_at).total_seconds() // 60)
    features = Features(
        schema_version=FEATURE_SCHEMA_VERSION if use_vwap else MOMENTUM_ONLY_FEATURE_SCHEMA_VERSION,
        symbol=symbol,
        session_date=session.day.isoformat(),
        last_bar_at=last.isoformat(),
        close=close,
        return_30m=close / present[0].close - 1,
        vwap=vwap,
        vwap_distance=close / vwap - 1 if vwap is not None else None,
        volatility=math.sqrt(squared / spanned),
        vwap_coverage=len(observed) / (since_open + 1),
        window_missing_minutes=missing,
        window_max_consecutive_missing=longest,
        anchor_offset_minutes=int((present[0].minute - start).total_seconds() // 60),
        minutes_since_open=since_open,
    )
    return FeatureResult(symbol, features, has_gaps=missing > 0)
