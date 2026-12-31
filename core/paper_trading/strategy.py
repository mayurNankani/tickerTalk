"""Entry signals and selection for the local paper simulation, and the public API.

Pure functions: no I/O and no clock reads. ``as_of`` is always an injected, timezone-aware
instant. A minute bar is labelled by its start time; at ``as_of`` the newest usable bar is
the one labelled ``floor_minute(as_of) - 1 minute``.

Entries are checked when that label is on a quarter hour, from 10:00 to close minus 120
minutes. So the "10:00 check" runs once the 10:00 bar is complete (``as_of`` 10:01) and
uses the 31 regular-session bars 09:30-10:00.

Caller responsibilities: persist positions (with ``stop_fraction`` and ``opened_at``),
orders, loss latches and daily entry counts; call ``size_at_fill`` with the observed trade
price before filling a buy; and call ``evaluate_exits`` every minute.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    MARKET_TZ,
    floor_minute,
    is_covered,
    is_entry_check_minute,
    is_regular_session_bar,
    last_completed_minute,
    risk_period_keys,
    session_for,
    to_market_time,
)
from core.paper_trading.constants import (
    COMMISSION_RATE,
    DAILY_EQUITY_LOSS_LIMIT,
    MAX_NEW_ENTRIES_PER_DAY,
    MAX_PORTFOLIO_STOP_RISK_FRACTION,
    MAX_POSITION_EQUITY_FRACTION,
    MAX_POSITION_STOP_RISK_FRACTION,
    MAX_POSITIONS,
    MAX_SECTOR_EQUITY_FRACTION,
    MIN_ORDER_NOTIONAL,
    SLIPPAGE_RATE,
    STRATEGY_LABEL,
    STRATEGY_VERSION,
    WEEKLY_EQUITY_LOSS_LIMIT,
)
from core.paper_trading.exits import ExitDecision, evaluate_exit, evaluate_exits
from core.paper_trading.features import (
    FEATURE_SCHEMA_VERSION,
    PROBLEM_CALENDAR,
    PROBLEM_CLOSED,
    Features,
    compute_features,
)
from core.paper_trading.flags import Flag, flag, ordered_flags

from core.paper_trading.models import EntryOrder, PortfolioState, Position
from core.paper_trading.profiles import TradingProfile
from core.paper_trading.ranking import Ranked, Ranker, RuleRanker, rank
from core.paper_trading.sizing import (
    SizingResult,
    loss_limit_reached,
    open_risk,
    sector_exposure,
    size_position,
    stop_fraction,
)

QUALIFIES = "Qualifies"
DOES_NOT_QUALIFY = "Does not qualify"

STATUS_ENTRIES_SELECTED = "entries_selected"
STATUS_NO_ENTRIES = "no_entries"

_PROBLEM_TEXT = {
    "stale_data": "Price data is out of date",
    "insufficient_data": "Not enough price data yet",
    "market_closed": "Market is closed",
    "calendar_unavailable": "No market calendar for this date",
}


@dataclass(frozen=True)
class Signal:
    symbol: str
    rank: int | None  # None when the symbol has no usable features
    score: float | None
    qualifies: bool  # momentum and average-price filter only; see flags for blocks
    label: str
    why: str
    bar_at: str
    flags: tuple[Flag, ...]
    features: Features | None

    @property
    def blocked(self) -> bool:
        return any(item.severity == "blocking" for item in self.flags)


@dataclass(frozen=True)
class EntryDecision:
    status: str
    bar_at: str
    signals: tuple[Signal, ...]  # every watchlist symbol: ranked first, then the rest
    orders: tuple[EntryOrder, ...]  # in selection order; empty unless entries_selected
    coverage: float  # share of the watchlist with usable features
    breadth_above_vwap: float  # share of covered symbols with close above VWAP
    ranker_id: str
    shadow_scores: Mapping[str, Mapping[str, float]]  # ranker_id -> symbol -> score


def passes_entry_filter(
    features: Features, *, use_vwap: bool = True, min_return_30m: float = c.MIN_RETURN_30M
) -> bool:
    return (
        features.return_30m >= min_return_30m - c.EPSILON
        and (
            not use_vwap
            or (
                features.vwap is not None
                and features.close >= features.vwap * (1 + c.MIN_VWAP_PREMIUM) - c.EPSILON
            )
        )
    )


def _why(
    features: Features | None,
    problem: str | None,
    *,
    use_vwap: bool = True,
    min_return_30m: float = c.MIN_RETURN_30M,
) -> str:
    if features is None:
        return _PROBLEM_TEXT.get(problem or "", "Not enough price data yet")
    change = f"30-minute change: {features.return_30m:+.2%}"
    if features.return_30m < min_return_30m - c.EPSILON:
        change += f" (needs +{min_return_30m:.2%})"
    if not use_vwap:
        return f"{change} · VWAP rules disabled today"
    if features.vwap is None:
        return f"{change} · VWAP unavailable"
    if features.close >= features.vwap * (1 + c.MIN_VWAP_PREMIUM) - c.EPSILON:
        position = "above"
    elif features.close > features.vwap:
        position = "barely above"
    else:
        position = "not above"
    return f"{change} · Price {position} today's volume-weighted average (${features.vwap:,.2f})"


def _size(
    price: float,
    stop: float,
    sector: str | None,
    portfolio: PortfolioState,
    pending: Sequence[EntryOrder],
    *,
    profile: TradingProfile | None = None,
) -> SizingResult:
    pending = tuple(pending)
    reserved = sum(item.notional for item in pending) * (1 + c.COMMISSION_RATE)
    return size_position(
        price=price,
        equity=portfolio.equity,
        cash=portfolio.cash - reserved,
        stop_fraction=stop,
        current_open_risk=open_risk(portfolio.positions, pending),
        current_sector_exposure=(
            sector_exposure(sector, portfolio.positions, pending) if _known(sector) else None
        ),
        min_stop_fraction=profile.stop_min_fraction if profile else c.STOP_MIN_FRACTION,
        max_stop_fraction=profile.stop_max_fraction if profile else c.STOP_MAX_FRACTION,
        max_position_stop_risk_fraction=(
            profile.max_position_stop_risk_fraction
            if profile
            else c.MAX_POSITION_STOP_RISK_FRACTION
        ),
        max_sector_equity_fraction=(
            profile.max_sector_equity_fraction if profile else c.MAX_SECTOR_EQUITY_FRACTION
        ),
    )


def _known(sector: str | None) -> bool:
    return bool(sector) and sector.strip().lower() != "unknown"


def _limit_codes(
    portfolio: PortfolioState,
    pending: Sequence[EntryOrder],
    *,
    max_entries: int = c.MAX_NEW_ENTRIES_PER_DAY,
    max_positions: int = c.MAX_POSITIONS,
) -> list[str]:
    codes = []
    if portfolio.entries_today + len(pending) >= max_entries:
        codes.append("daily_entry_limit")
    if len(portfolio.positions) + len(pending) >= max_positions:
        codes.append("position_limit")
    return codes


def _loss_codes(portfolio: PortfolioState) -> list[str]:
    codes = []
    if portfolio.daily_loss_halted:
        codes.append("daily_loss_limit")
    if portfolio.weekly_loss_halted:
        codes.append("weekly_loss_limit")
    return codes


def evaluate_entries(
    *,
    as_of: str | datetime,
    watchlist: Mapping[str, str | None],
    bars_by_symbol: Mapping[str, Sequence[Mapping]],
    portfolio: PortfolioState,
    shadow_rankers: Sequence[Ranker] = (),
    use_vwap: bool = True,
    min_return_30m: float = c.MIN_RETURN_30M,
) -> EntryDecision:
    """Signals for every active watchlist symbol and, at a check minute, the entries to place.

    ``watchlist`` maps each user-active symbol to its sector (or None). Safe to call every
    minute. Calling again for one check does not duplicate entries, provided the first
    call's orders are reported back in ``portfolio``.
    """
    now = to_market_time(as_of)
    last = last_completed_minute(now)
    session = session_for(last.date())
    results = {
        symbol: compute_features(symbol, bars_by_symbol.get(symbol, ()), now, use_vwap=use_vwap)
        for symbol in sorted(watchlist)
    }
    rows = tuple(item.features for item in results.values() if item.features is not None)
    coverage = len(rows) / len(watchlist) if watchlist else 0.0
    breadth = sum(row.vwap is not None and row.close > row.vwap for row in rows) / len(rows) if rows else 0.0
    covered_enough = coverage >= c.MIN_WATCHLIST_COVERAGE - c.EPSILON
    broad_enough = bool(rows) and breadth >= c.MIN_BREADTH_ABOVE_VWAP - c.EPSILON
    median_volatility = statistics.median(row.volatility for row in rows) if rows else 0.0

    ranker = RuleRanker()
    ranking = rank(rows, ranker)
    shadow_scores: dict[str, dict[str, float]] = {}
    for shadow in shadow_rankers if use_vwap else ():
        try:
            shadow_scores[shadow.ranker_id] = {
                item.symbol: item.score for item in rank(rows, shadow)
            }
        except Exception:  # a shadow ranker must never stop or change trading
            shadow_scores[getattr(shadow, "ranker_id", "unknown")] = {}

    market_open = session is not None and session.open_at <= last < session.close_at
    global_codes = _loss_codes(portfolio) + _limit_codes(portfolio, portfolio.pending_entries)
    time_status = None
    if not is_covered(last.date()):
        time_status = "calendar_unavailable"
    elif not market_open:
        time_status = "market_closed"
    elif last < session.first_entry_minute:
        time_status = "too_early"
        global_codes.append("too_early")
    elif last > session.last_entry_minute:
        time_status = "too_close_to_close"
        global_codes.append("near_close")

    if market_open and last >= session.first_entry_minute:
        if not covered_enough:
            global_codes.append("low_coverage")
        if use_vwap and rows and not broad_enough:
            global_codes.append("weak_breadth")

    held = {item.symbol for item in portfolio.positions} | {
        item.symbol for item in portfolio.pending_entries
    }
    codes: dict[str, list[str]] = {}
    qualifies: dict[str, bool] = {}
    for symbol, result in results.items():
        features = result.features
        sector = watchlist[symbol]
        symbol_codes = list(global_codes)
        if not use_vwap:
            symbol_codes.append("vwap_disabled")
        if result.problem:
            symbol_codes.append(result.problem)
        if result.has_gaps and result.problem not in {PROBLEM_CALENDAR, PROBLEM_CLOSED}:
            symbol_codes.append("data_gaps")
        if not _known(sector):
            symbol_codes.append("sector_unknown")
        if symbol in held:
            symbol_codes.append("already_held")
        if symbol in portfolio.symbols_entered_today:
            symbol_codes.append("already_traded_today")
        qualifies[symbol] = features is not None and passes_entry_filter(
            features, use_vwap=use_vwap, min_return_30m=min_return_30m
        )
        if features is not None:
            if use_vwap and features.vwap_coverage < c.PARTIAL_VWAP_COVERAGE:
                symbol_codes.append("partial_day_average")
            if use_vwap and features.vwap_distance is not None and features.vwap_distance >= c.EXTENDED_ABOVE_VWAP:
                symbol_codes.append("far_above_average")
            if (
                len(rows) >= c.CHOPPY_MIN_COVERED
                and median_volatility > 0
                and features.volatility >= c.CHOPPY_VOLATILITY_MULTIPLE * median_volatility
            ):
                symbol_codes.append("choppy")
        if qualifies[symbol] and symbol not in held:
            preview = _size(
                features.close,
                stop_fraction(features.volatility),
                sector,
                portfolio,
                portfolio.pending_entries,
            )
            if preview.block_code:
                symbol_codes.append(preview.block_code)
        codes[symbol] = symbol_codes

    orders: list[EntryOrder] = []
    if time_status:
        status = time_status
    elif not is_entry_check_minute(last):
        status = "waiting_for_check"
    elif not portfolio.automation_enabled:
        status = "automation_off"
    elif portfolio.daily_loss_halted or portfolio.weekly_loss_halted:
        status = "loss_limit"
    elif not covered_enough:
        status = "low_coverage"
    elif use_vwap and not broad_enough:
        status = "weak_breadth"
    else:
        pending = list(portfolio.pending_entries)
        for item in ranking:
            symbol = item.symbol
            if (
                not qualifies[symbol]
                or symbol in held
                or symbol in portfolio.symbols_entered_today
                # A late start leaves today's average price unreliable: never buy on it.
                or (
                    use_vwap and results[symbol].features.vwap_coverage
                    < c.PARTIAL_VWAP_COVERAGE - c.EPSILON
                )
            ):
                continue
            # Budgets are simulated so a name that cannot be bought never takes a slot.
            limits = _limit_codes(portfolio, pending)
            if limits:
                codes[symbol].extend(limits)
                continue
            features = results[symbol].features
            sector = watchlist[symbol]
            sized = _size(
                features.close, stop_fraction(features.volatility), sector, portfolio, pending
            )
            if sized.block_code:
                codes[symbol].append(sized.block_code)
                continue
            order = EntryOrder(
                symbol=symbol,
                rank=item.rank,
                score=item.score,
                bar_at=last.isoformat(),
                reference_price=features.close,
                quantity=sized.quantity,
                notional=sized.notional,
                stop_fraction=sized.stop_fraction,
                risk_amount=sized.risk_amount,
                sector=sector,
            )
            pending.append(order)
            orders.append(order)
        status = STATUS_ENTRIES_SELECTED if orders else STATUS_NO_ENTRIES

    ranks = {item.symbol: item for item in ranking}
    unranked = len(results) + 1
    ordered_symbols = sorted(
        results, key=lambda name: (ranks[name].rank if name in ranks else unranked, name)
    )
    signals = tuple(
        Signal(
            symbol=symbol,
            rank=ranks[symbol].rank if symbol in ranks else None,
            score=ranks[symbol].score if symbol in ranks else None,
            qualifies=qualifies[symbol],
            label=QUALIFIES if qualifies[symbol] else DOES_NOT_QUALIFY,
            why=_why(
                results[symbol].features,
                results[symbol].problem,
                use_vwap=use_vwap,
                min_return_30m=min_return_30m,
            ),
            bar_at=last.isoformat(),
            flags=ordered_flags(codes[symbol]),
            features=results[symbol].features,
        )
        for symbol in ordered_symbols
    )
    return EntryDecision(
        status=status,
        bar_at=last.isoformat(),
        signals=signals,
        orders=tuple(orders),
        coverage=coverage,
        breadth_above_vwap=breadth,
        ranker_id=ranker.ranker_id,
        shadow_scores=shadow_scores,
    )


def size_at_fill(
    order: EntryOrder,
    *,
    price: float,
    as_of: str | datetime,
    portfolio: PortfolioState,
    profile: TradingProfile | None = None,
) -> SizingResult:
    """Re-check guardrails and re-size a pending buy at the observed trade price.

    ``as_of`` is the trade time. The order's own entry in ``pending_entries`` is ignored.
    A non-None ``block_code`` means cancel the order. ``stop_fraction`` stays as decided.
    """
    now = to_market_time(as_of)
    decided = floor_minute(order.bar_at) + timedelta(minutes=1)
    others = tuple(item for item in portfolio.pending_entries if item.symbol != order.symbol)
    max_entries = profile.max_new_entries_per_day if profile else c.MAX_NEW_ENTRIES_PER_DAY
    max_positions = profile.max_positions if profile else c.MAX_POSITIONS

    blocks: list[str] = []
    if not portfolio.automation_enabled:
        blocks.append("automation_off")
    blocks += _loss_codes(portfolio)
    if not is_entry_check_minute(order.bar_at):
        blocks.append("near_close")
    if not decided <= now <= decided + timedelta(minutes=c.ENTRY_FILL_GRACE_MINUTES):
        blocks.append("stale_data")
    if order.symbol in {item.symbol for item in portfolio.positions}:
        blocks.append("already_held")
    if order.symbol in portfolio.symbols_entered_today:
        blocks.append("already_traded_today")
    blocks += _limit_codes(portfolio, others, max_entries=max_entries, max_positions=max_positions)
    if blocks:
        return SizingResult(0.0, 0.0, 0.0, order.stop_fraction, 0.0, blocks[0])
    return _size(price, order.stop_fraction, order.sector, portfolio, others, profile=profile)


__all__ = [
    "COMMISSION_RATE",
    "DAILY_EQUITY_LOSS_LIMIT",
    "DOES_NOT_QUALIFY",
    "FEATURE_SCHEMA_VERSION",
    "MARKET_TZ",
    "MAX_NEW_ENTRIES_PER_DAY",
    "MAX_PORTFOLIO_STOP_RISK_FRACTION",
    "MAX_POSITIONS",
    "MAX_POSITION_EQUITY_FRACTION",
    "MAX_POSITION_STOP_RISK_FRACTION",
    "MAX_SECTOR_EQUITY_FRACTION",
    "MIN_ORDER_NOTIONAL",
    "QUALIFIES",
    "SLIPPAGE_RATE",
    "STATUS_ENTRIES_SELECTED",
    "STATUS_NO_ENTRIES",
    "STRATEGY_LABEL",
    "STRATEGY_VERSION",
    "WEEKLY_EQUITY_LOSS_LIMIT",
    "EntryDecision",
    "EntryOrder",
    "ExitDecision",
    "Features",
    "Flag",
    "PortfolioState",
    "Position",
    "Ranked",
    "Ranker",
    "RuleRanker",
    "Signal",
    "SizingResult",
    "compute_features",
    "evaluate_entries",
    "evaluate_exit",
    "evaluate_exits",
    "flag",
    "is_entry_check_minute",
    "is_regular_session_bar",
    "last_completed_minute",
    "loss_limit_reached",
    "passes_entry_filter",
    "rank",
    "risk_period_keys",
    "session_for",
    "size_at_fill",
    "size_position",
    "stop_fraction",
]
