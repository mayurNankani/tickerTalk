"""The single-threaded decision engine for the local paper simulation.

Trades go in, finalized minute bars are stored, and once per completed minute a cycle
checks exits and loss limits. Entries are checked only on quarter-hour boundaries, for all
watched symbols together. Orders fill only on a trade timestamped after the decision.

Not thread-safe: exactly one thread may call an instance.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta

from adapters.paper_trading.finnhub_feed import DEFAULT_GRACE_SECONDS, MinuteTradeAggregator
from adapters.paper_trading.sqlite_repository import (
    FillContext,
    PaperTradingError,
    PaperTradingRepository,
    bar_key,
    iso_time,
    market_day,
)
from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    floor_minute,
    is_entry_check_minute,
    is_regular_session_bar,
    last_completed_minute,
    session_for,
    to_market_time,
)
from core.paper_trading.alt_strategies import evaluate_profile_entries
from core.paper_trading.flags import flag
from core.paper_trading.features import MOMENTUM_ONLY_FEATURE_SCHEMA_VERSION
from core.paper_trading.profiles import DEFAULT_PROFILE_ID, TradingProfile, get_profile
from core.paper_trading.ranking import Ranker
from core.paper_trading.strategy import (
    FEATURE_SCHEMA_VERSION,
    STATUS_ENTRIES_SELECTED,
    STATUS_NO_ENTRIES,
    EntryDecision,
    EntryOrder,
    PortfolioState,
    Position,
    SizingResult,
    evaluate_entries,
    evaluate_exits,
    size_at_fill,
)

logger = logging.getLogger("paper_trading")

OUTCOME_MINUTES = (15, 30, 60)
_EXIT_PRIORITY = (
    "stop",
    "flatten",
    "loss_guardrail",
    "user_removal",
    "profit_target",
    "time_stop",
    "below_average",
)
_ONE_MINUTE = timedelta(minutes=1)
_ENTRY_GRACE = timedelta(minutes=c.ENTRY_FILL_GRACE_MINUTES)
_MOMENTUM_ONLY_VERSION = "momentum-only-15m-one-day-v1"

_STATUS_TEXT = {
    "entries_selected": ("Entries selected", ""),
    "no_entries": ("No new entries", ""),
    "data_lost": (
        "Price updates lost",
        "Some price updates were lost today, so no new entries will be made until tomorrow.",
    ),
    "low_coverage": ("Not enough current prices", ""),
    "weak_breadth": (
        "Market too weak",
        "Fewer than half of the watched stocks are above today's average price.",
    ),
    "loss_limit": ("Loss limit reached", "New entries are stopped because of a loss limit."),
    "automation_off": (
        "Automatic entries off",
        "Automatic entries are turned off. Exits still run.",
    ),
    "market_closed": ("Market closed", "The market was closed."),
    "too_early": ("Too early", "Entry checks start at 10:00 New York time."),
    "too_close_to_close": ("Too close to the close", "No entries this close to the close."),
    "calendar_unavailable": ("No market calendar", "There is no market calendar for this date."),
    "waiting_for_check": ("Waiting for the next check", "No entry check was due."),
}


def required_coverage(watched: int) -> int:
    return math.ceil(watched * c.MIN_WATCHLIST_COVERAGE - 1e-9)


def _portfolio_from(context: FillContext) -> PortfolioState:
    """Sizing inputs frozen at decision time, plus the live switches and loss latches.

    Using the decision-time snapshot makes fills independent of which symbol's trade
    arrives first; sibling orders stay reserved as pending entries.
    """
    frozen = context.details["portfolio"]
    return PortfolioState(
        equity=frozen["equity"],
        cash=frozen["cash"],
        positions=tuple(Position(**item) for item in frozen["positions"]),
        pending_entries=tuple(EntryOrder(**item) for item in frozen["pending"]),
        entries_today=frozen["entries_today"],
        symbols_entered_today=frozenset(frozen["symbols_entered_today"]),
        daily_loss_halted=context.daily_loss_halted,
        weekly_loss_halted=context.weekly_loss_halted,
        automation_enabled=context.automation_enabled,
    )


def size_entry(
    context: FillContext,
    price: float,
    trade_at: datetime,
    *,
    profile: TradingProfile | None = None,
) -> tuple[SizingResult | None, str | None]:
    """Size a pending buy at the observed price, or explain why it is canceled."""
    order = EntryOrder(**context.details["order"])
    result = size_at_fill(
        order, price=price, as_of=trade_at, portfolio=_portfolio_from(context), profile=profile
    )
    if result.block_code:
        return None, flag(result.block_code).message
    max_positions = profile.max_positions if profile else c.MAX_POSITIONS
    max_entries = profile.max_new_entries_per_day if profile else c.MAX_NEW_ENTRIES_PER_DAY
    # Live checks against the current account, on top of the decision-time snapshot.
    blocked = None
    if not context.symbol_active:
        blocked = "Canceled: removed from watchlist"
    elif context.data_lost:
        blocked = flag("data_lost").message
    elif context.symbol in context.held_symbols:
        blocked = flag("already_held").message
    elif len(context.held_symbols) >= max_positions:
        blocked = flag("position_limit").message
    elif context.entries_today >= max_entries:
        blocked = flag("daily_entry_limit").message
    elif not context.marks_fresh:
        blocked = "Blocked: a held stock's price is out of date"
    elif result.notional * (1 + c.COMMISSION_RATE) > context.cash + 1e-9:
        blocked = "Blocked: not enough cash"
    return (None, blocked) if blocked else (result, None)


def describe_check(decision: EntryDecision, data_lost: bool, watched: int) -> tuple[str, str, str]:
    """(status, status label, reason) in plain English."""
    status = "data_lost" if data_lost else decision.status
    label, reason = _STATUS_TEXT.get(status, ("Check completed", ""))
    covered = sum(signal.features is not None for signal in decision.signals)
    if status == STATUS_ENTRIES_SELECTED:
        names = ", ".join(order.symbol for order in decision.orders)
        reason = f"Selected {names} to buy at the next observed trade."
    elif status == STATUS_NO_ENTRIES:
        qualified = [signal for signal in decision.signals if signal.qualifies]
        if not qualified:
            reason = "No watched stock met the entry rules."
        else:
            first = qualified[0]
            blocks = [item.message for item in first.flags if item.severity == "blocking"]
            reason = f"{first.symbol} qualified but was not bought."
            if blocks:
                reason += f" {blocks[0]}."
    elif status == "low_coverage":
        reason = (
            f"Only {covered} of {watched} watched stocks had current prices; "
            f"{required_coverage(watched)} are needed."
        )
    return status, label, reason


class PaperTradingEngine:
    def __init__(
        self,
        repository: PaperTradingRepository,
        *,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        shadow_rankers: Sequence[Ranker] = (),
        min_return_30m: float | None = None,
        strategy_version: str | None = None,
        momentum_only_version: str | None = None,
        profile: TradingProfile | None = None,
    ):
        self.repository = repository
        self.grace = timedelta(seconds=grace_seconds)
        self.shadow_rankers = tuple(shadow_rankers)
        self.profile = profile or get_profile(DEFAULT_PROFILE_ID)
        self.min_return_30m = float(
            self.profile.min_return_30m if min_return_30m is None else min_return_30m
        )
        self.strategy_version = (
            self.profile.strategy_version if strategy_version is None else strategy_version
        )
        self.momentum_only_version = (
            self.profile.momentum_only_version
            if momentum_only_version is None
            else momentum_only_version
        )
        self.aggregator = MinuteTradeAggregator(
            on_bar=self._on_bar,
            on_trade=self.on_trade,
            on_gap=self._on_gap,
            grace_seconds=grace_seconds,
            clock=repository.now,
        )
        self._pending: dict[str, dict] = {}
        self._positions: dict[str, Position] = {}
        self._last_cycle: datetime | None = None

    def start(self) -> None:
        """Begin from now: no unfilled buy is carried over and no past check is re-run."""
        self.repository.cancel_pending_buys("Canceled: the collector restarted")
        self._last_cycle = last_completed_minute(self.repository.now())
        self._reload_pending()
        self._reload_position_stops()

    def _reload_pending(self) -> None:
        self._pending = {row["symbol"]: row for row in self.repository.pending_orders()}

    def _reload_position_stops(self) -> None:
        self._positions = {
            position.symbol: position
            for position in self.repository.load_positions()
        }

    # Inputs

    def handle_trade(self, symbol: str, price: float, volume: float, timestamp_ms: int) -> None:
        try:
            accepted = self.aggregator.push(symbol, price, volume, timestamp_ms)
            event_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=self.repository.now().tzinfo)
            if not accepted and is_regular_session_bar(event_at):
                self.repository.record_gap(
                    "A late price update arrived after its minute was finalized.",
                    symbol, iso_time(event_at), iso_time(self.repository.now()),
                )
                self.repository.mark_data_lost(self.repository.now())
                self._reload_pending()
        except (OverflowError, OSError, ValueError) as exc:
            logger.warning("Rejected trade for %s: %s", symbol, exc)
            self.repository.update_collector_status(error=f"Rejected an invalid trade: {exc}")

    def _on_bar(self, symbol: str, bar: dict) -> None:
        try:
            self.repository.store_bar(symbol, bar)
        except PaperTradingError as exc:
            logger.error("Could not store bar for %s: %s", symbol, exc)
            self.repository.record_gap(str(exc), symbol, bar.get("timestamp"))

    def _on_gap(self, symbol: str, start: str, end: str, reason: str) -> None:
        self.repository.record_gap(reason, symbol, start, end)

    def disconnected(self) -> None:
        discarded = self.aggregator.discard_open()
        now = self.repository.now()
        session = session_for(to_market_time(now).date())
        if session and session.open_at <= to_market_time(now) < session.close_at:
            self.repository.record_gap(
                "The price feed disconnected."
                + (" Unfinished minutes were discarded." if discarded else "")
            )
            self.repository.mark_data_lost(now)
            self._reload_pending()

    def handle_pause(self, *, wall_delta_s: float, expired_by_s: float) -> None:
        """Handle an uncontested collector pause/lease expiry on the decision thread."""
        discarded = self.aggregator.discard_open()
        now = self.repository.now()
        session = session_for(to_market_time(now).date())
        if session and session.open_at <= to_market_time(now) < session.close_at:
            self.repository.record_gap(
                f"Collector pause or sleep detected (wall gap {wall_delta_s:.1f}s; "
                f"SQLite lease expired by {expired_by_s:.1f}s and was reclaimed uncontested)."
                + (" Unfinished minutes were discarded." if discarded else "")
            )
            self.repository.mark_data_lost(now)
            self._reload_pending()

    def data_lost(self) -> None:
        self.repository.record_gap(
            "Price updates arrived faster than they could be processed; some were lost."
        )
        self.repository.mark_data_lost(self.repository.now())
        self._reload_pending()

    def on_trade(self, symbol: str, trade: dict) -> None:
        """Fill a pending order, only with a trade made after the decision."""
        trade_at = to_market_time(trade["timestamp"])
        if abs((to_market_time(self.repository.now()) - trade_at).total_seconds()) > 60:
            if symbol in self._pending:
                self.repository.record_gap(
                    "A delayed trade was not used to fill a paper order.", symbol,
                    trade["timestamp"], iso_time(self.repository.now()),
                )
            return
        if not is_regular_session_bar(floor_minute(trade_at)):
            return
        price = trade["price"]
        order = self._pending.get(symbol)
        if not order:
            position = self._positions.get(symbol)
            if position and trade_at > to_market_time(position.opened_at) and price <= position.stop_price:
                self.repository.create_exit_order(
                    symbol, "stop", "Exit: stop loss reached", trade_at, bar_key(trade_at)
                )
                self._reload_pending()
            return
        if trade_at <= to_market_time(order["created_at"]):
            return
        if order["side"] == "SELL":
            if self.repository.fill_exit(order["id"], price, trade_at):
                # A realized loss can breach a limit between two minute cycles.
                if self.repository.update_risk_guardrails(iso_time(trade_at))["entry_halted"]:
                    self.repository.cancel_pending_buys("Canceled: loss limit reached")
        else:
            self.repository.fill_entry(
                order["id"],
                trade_at,
                lambda context: size_entry(context, price, trade_at, profile=self.profile),
            )
        self._reload_pending()
        self._reload_position_stops()

    # The per-minute cycle

    def tick(self) -> None:
        """Close due minute bars, then run the cycle if a new minute has completed."""
        now = self.repository.now()
        self.aggregator.finalize(now)
        self.run_cycle(now)

    def run_cycle(self, now: datetime) -> bool:
        if self._last_cycle is None:
            self.start()
        last = last_completed_minute(now - self.grace)
        if last <= self._last_cycle:
            return False
        self._report_missed_checks(self._last_cycle, last)
        self._last_cycle = last
        self._reload_pending()  # the web process may have canceled or removed something
        self._expire_entries(now)
        session = session_for(last.date())
        if session and session.open_at <= last < session.close_at:
            guardrails = self.repository.update_risk_guardrails(iso_time(now))
            data_lost = self.repository.data_lost(now)
            use_vwap = not self.repository.vwap_disabled(now)
            if guardrails["entry_halted"]:
                self.repository.cancel_pending_buys("Canceled: loss limit reached")
            self._reload_pending()
            self._check_exits(session, last, now, guardrails, use_vwap)
            checked = is_entry_check_minute(last) and self._run_check(
                session, last, now, guardrails, data_lost, use_vwap
            )
            self.repository.record_equity(iso_time(now))
            if checked or last == session.close_at - _ONE_MINUTE:
                self.repository.record_evaluation(iso_time(now))
        self.repository.resolve_outcomes(last, now)
        self._reload_pending()
        return True

    def _report_missed_checks(self, previous: datetime, current: datetime) -> None:
        """A stall never triggers late entries, but it is recorded."""
        minute = max(previous, current - timedelta(days=7)) + _ONE_MINUTE
        missed = []
        while minute < current:
            if is_entry_check_minute(minute):
                missed.append(minute)
            minute += _ONE_MINUTE
        if missed:
            self.repository.record_gap(
                f"{len(missed)} scheduled entry check(s) were missed and were not run late.",
                None, bar_key(missed[0]), bar_key(missed[-1]),
            )

    def _expire_entries(self, now: datetime) -> None:
        for order in self._pending.values():
            if order["side"] != "BUY":
                continue
            if to_market_time(now) > to_market_time(order["bar_at"]) + _ONE_MINUTE + _ENTRY_GRACE:
                self.repository.cancel_order(
                    order["id"],
                    f"Canceled: no trade within {c.ENTRY_FILL_GRACE_MINUTES} minutes of the check",
                )

    def _check_exits(
        self, session, last: datetime, now: datetime, guardrails: dict, use_vwap: bool
    ) -> None:
        positions = self.repository.load_positions()
        if not positions:
            return
        bars = self.repository.session_bars(
            [item.symbol for item in positions], session.open_at, last
        )
        decisions = evaluate_exits(
            positions,
            bars,
            as_of=last + _ONE_MINUTE,
            daily_loss_halted=guardrails["daily"]["entry_halted"],
            weekly_loss_halted=guardrails["weekly"]["entry_halted"],
            removal_requested=self.repository.exit_requests(),
            use_vwap=use_vwap,
            min_hold_minutes=self.profile.min_hold_minutes,
            exit_vwap_discount=self.profile.exit_vwap_discount,
            exit_confirmation_minutes=self.profile.exit_confirmation_minutes,
            enable_vwap_breakdown=self.profile.enable_vwap_breakdown,
            profit_target_vwap_ratio=self.profile.profit_target_vwap_ratio,
            max_hold_minutes=self.profile.max_hold_minutes,
        )
        # An exit order stays pending until it fills; it is never canceled or re-timed.
        for decision in decisions:
            order = self._pending.get(decision.symbol)
            if order is None:
                self.repository.create_exit_order(
                    decision.symbol, decision.code, decision.message, now, decision.bar_at
                )
            elif _EXIT_PRIORITY.index(decision.code) < _EXIT_PRIORITY.index(order["code"]):
                self.repository.update_exit_reason(order["id"], decision.code, decision.message)
        self._reload_pending()

    def _run_check(
        self, session, last: datetime, now: datetime, guardrails: dict, data_lost: bool,
        use_vwap: bool,
    ) -> bool:
        """Evaluate and persist one quarter-hour entry check, at most once."""
        if self.repository.check_exists(last):
            return False
        watchlist = self.repository.watchlist_sectors()
        bars = self.repository.session_bars(list(watchlist), session.open_at, last)
        entries_today, entered = self.repository.entry_history(now)
        portfolio = PortfolioState(
            equity=self.repository.liquidation_equity(),
            cash=self.repository.cash(),
            positions=tuple(self.repository.load_positions()),
            entries_today=entries_today,
            symbols_entered_today=entered,
            daily_loss_halted=guardrails["daily"]["entry_halted"],
            weekly_loss_halted=guardrails["weekly"]["entry_halted"],
            automation_enabled=self.repository.automation_enabled(),
        )
        if self.profile.strategy_kind == "momentum":
            decision = evaluate_entries(
                as_of=last + _ONE_MINUTE,
                watchlist=watchlist,
                bars_by_symbol=bars,
                portfolio=portfolio,
                shadow_rankers=self.shadow_rankers,
                use_vwap=use_vwap,
                min_return_30m=self.min_return_30m,
            )
        else:
            decision = evaluate_profile_entries(
                profile=self.profile,
                as_of=last + _ONE_MINUTE,
                watchlist=watchlist,
                bars_by_symbol=bars,
                portfolio=portfolio,
                shadow_rankers=self.shadow_rankers,
                use_vwap=use_vwap,
            )
        orders = () if data_lost else decision.orders
        status, label, reason = describe_check(decision, data_lost, len(watchlist))
        bar_at = bar_key(last)
        selected = {order.symbol for order in orders}
        signals, outcomes = [], []
        for signal in decision.signals:
            flags = signal.flags
            if data_lost:
                flags = (flag("data_lost"), *flags)
            observed = next(
                (row for row in reversed(bars[signal.symbol]) if row["timestamp"] == bar_at), None
            )
            reference = observed["close"] if observed else None
            features = signal.features.to_dict() if signal.features else None
            signals.append({
                "symbol": signal.symbol,
                "rank": signal.rank,
                "score": signal.score,
                "qualifies": int(signal.qualifies),
                "selected": int(signal.symbol in selected),
                "sector": watchlist[signal.symbol],
                "label": signal.label,
                "why": signal.why,
                "flags_json": _json([item.to_dict() for item in flags]),
                "features_json": _json(features) if features else None,
                "feature_schema_version": (
                    FEATURE_SCHEMA_VERSION if use_vwap else MOMENTUM_ONLY_FEATURE_SCHEMA_VERSION
                ),
                "reference_price": reference,
            })
            outcomes.extend(_pending_outcomes(signal.symbol, last, session.close_at, reference))
        frozen = {
            "equity": portfolio.equity,
            "cash": portfolio.cash,
            "positions": [asdict(item) for item in portfolio.positions],
            "pending": [asdict(item) for item in orders],
            "entries_today": entries_today,
            "symbols_entered_today": sorted(entered),
            "vwap_rules_enabled": use_vwap,
        }
        return self.repository.record_check(
            cycle={
                "bar_at": bar_at,
                "session_date": market_day(last),
                "checked_at": iso_time(now),
                "status": status,
                "status_label": label,
                "reason": reason,
                "covered": sum(item.features is not None for item in decision.signals),
                "required": required_coverage(len(watchlist)),
                "watched": len(watchlist),
                "breadth_above_vwap": decision.breadth_above_vwap,
                "ranker_id": decision.ranker_id,
                "strategy_version": (
                    self.strategy_version if use_vwap else self.momentum_only_version
                ),
            },
            signals=signals,
            outcomes=outcomes,
            shadow_scores=decision.shadow_scores,
            orders=[
                {
                    "symbol": order.symbol,
                    "reason": f"Ranked {order.rank} at the entry check",
                    "decided_at": iso_time(now),
                    "details": {"order": asdict(order), "portfolio": frozen},
                }
                for order in orders
            ],
        )


def _json(value) -> str:
    return json.dumps(value, allow_nan=False, default=str)


def _pending_outcomes(
    symbol: str, last: datetime, close_at: datetime, reference: float | None
) -> list[dict]:
    """Outcome rows awaiting later bars. Kept apart from the point-in-time features."""
    final = close_at - _ONE_MINUTE
    targets = {f"{minutes}m": last + timedelta(minutes=minutes) for minutes in OUTCOME_MINUTES}
    targets["close"] = final
    rows = []
    for horizon, target in targets.items():
        usable = reference is not None and last < target <= final
        rows.append({
            "symbol": symbol,
            "horizon": horizon,
            "target_at": bar_key(target) if usable else None,
            "reference_price": reference,
            "status": "pending" if usable else "missing",
        })
    return rows
