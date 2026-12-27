"""Exit rules, checked every minute and independent of whether automation is enabled.

Priority: stop, end-of-day flatten, loss guardrail, user removal, ordinary VWAP exit.
An exit decision is an instruction to sell at the next observed trade; no price is implied.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    floor_minute,
    is_covered,
    last_completed_minute,
    session_for,
    to_market_time,
)
from core.paper_trading.features import session_bars, vwap_at
from core.paper_trading.models import Position

# Used only if a position exists on an uncovered date: the earliest scheduled flatten time.
_UNCOVERED_FLATTEN = time(12, 45)

_MESSAGES = {
    "stop": "Exit: stop loss reached",
    "flatten": "Exit: end-of-day close-out",
    "loss_guardrail": "Exit: loss limit reached",
    "user_removal": "Exit: removed from watchlist",
    "below_average": "Exit: price stayed below today's average price",
}


@dataclass(frozen=True)
class ExitDecision:
    symbol: str
    code: str  # stop | flatten | loss_guardrail | user_removal | below_average
    message: str
    bar_at: str  # label of the last completed minute when decided


def evaluate_exit(
    position: Position,
    bars: Iterable[Mapping],
    *,
    as_of: str | datetime,
    daily_loss_halted: bool = False,
    weekly_loss_halted: bool = False,
    removal_requested: bool = False,
    use_vwap: bool = True,
) -> ExitDecision | None:
    now = to_market_time(as_of)
    last = last_completed_minute(now)
    opened = to_market_time(position.opened_at)
    session = session_for(now.date())
    observed = session_bars(bars, session, last) if session else {}

    def decide(code: str) -> ExitDecision:
        return ExitDecision(position.symbol, code, _MESSAGES[code], last.isoformat())

    # Any touch since entry latches the stop, so a late bar or a missed check cannot lose it.
    entered = floor_minute(opened)
    if any(
        bar.low <= position.stop_price + c.EPSILON
        for label, bar in observed.items()
        if label > entered or (label == entered and opened == entered)
    ):
        return decide("stop")
    if (
        now.date() > opened.date()
        or (session is not None and now >= session.flatten_at)
        or (not is_covered(now.date()) and now.time() >= _UNCOVERED_FLATTEN)
    ):
        return decide("flatten")
    if daily_loss_halted or weekly_loss_halted:
        return decide("loss_guardrail")
    if removal_requested:
        return decide("user_removal")
    if not use_vwap:
        return None
    if now - opened < timedelta(minutes=c.MIN_HOLD_MINUTES):
        return None
    for offset in range(c.EXIT_CONFIRMATION_MINUTES):
        minute = last - timedelta(minutes=offset)
        bar = observed.get(minute)
        average = vwap_at(observed, minute) if bar else None
        if average is None or bar.close > average * (1 - c.EXIT_VWAP_DISCOUNT) + c.EPSILON:
            return None
    return decide("below_average")


def evaluate_exits(
    positions: Iterable[Position],
    bars_by_symbol: Mapping[str, Iterable[Mapping]],
    *,
    as_of: str | datetime,
    daily_loss_halted: bool = False,
    weekly_loss_halted: bool = False,
    removal_requested: Collection[str] = (),
    use_vwap: bool = True,
) -> tuple[ExitDecision, ...]:
    decisions = (
        evaluate_exit(
            position,
            bars_by_symbol.get(position.symbol, ()),
            as_of=as_of,
            daily_loss_halted=daily_loss_halted,
            weekly_loss_halted=weekly_loss_halted,
            removal_requested=position.symbol in removal_requested,
            use_vwap=use_vwap,
        )
        for position in sorted(positions, key=lambda item: item.symbol)
    )
    return tuple(item for item in decisions if item is not None)
