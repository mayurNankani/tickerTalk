"""Application service for the local paper-trading API: the read model and user controls."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from adapters.paper_trading.finnhub_feed import DEFAULT_GRACE_SECONDS
from adapters.paper_trading.sqlite_repository import PaperTradingError, PaperTradingRepository
from core.paper_trading import constants as c
from core.paper_trading.calendar import session_for, to_market_time

NOT_CHECKED = (
    "Not checked: news, earnings dates, company financials, live bid-ask spread, "
    "trading halts, stock splits, unscheduled market closures."
)
_SEARCH_DAYS = 15


def _text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _check_time(label: datetime, grace: timedelta) -> datetime:
    """When the check for a bar labelled ``label`` runs."""
    return label + timedelta(minutes=1) + grace


def next_check_at(now: datetime, grace: timedelta) -> datetime | None:
    today = to_market_time(now).date()
    for offset in range(_SEARCH_DAYS):
        session = session_for(today + timedelta(days=offset))
        if session is None:
            continue
        label = session.first_entry_minute
        while label <= session.last_entry_minute:
            if _check_time(label, grace) > now:
                return _check_time(label, grace)
            label += timedelta(minutes=c.ENTRY_INTERVAL_MINUTES)
    return None


def market_session(now: datetime, grace: timedelta) -> dict:
    session = session_for(to_market_time(now).date())
    if session is None:
        return {
            "is_trading_day": False, "open_at": None, "close_at": None,
            "last_entry_at": None, "flatten_at": None,
        }
    return {
        "is_trading_day": True,
        "open_at": _text(session.open_at),
        "close_at": _text(session.close_at),
        "last_entry_at": _text(_check_time(session.last_entry_minute, grace)),
        "flatten_at": _text(session.flatten_at),
    }


class PaperTradingService:
    def __init__(
        self, repository: PaperTradingRepository, grace_seconds: float = DEFAULT_GRACE_SECONDS
    ):
        self.repository = repository
        self.grace = timedelta(seconds=grace_seconds)

    def snapshot(self) -> dict:
        snapshot = self.repository.get_snapshot()
        now = self.repository.now()
        check = snapshot.pop("latest_check")
        snapshot["cycle"] = {
            "last_at": _text(to_market_time(check["checked_at"])) if check else None,
            "next_at": _text(next_check_at(now, self.grace)),
            "status": check["status"] if check else "no_check_yet",
            "status_label": check["status_label"] if check else "Waiting for the first check",
            "covered": check["covered"] if check else None,
            "required": check["required"] if check else None,
            "reason": check["reason"] if check else "No entry check has run yet.",
        }
        snapshot["market_session"] = market_session(now, self.grace)
        snapshot["not_checked"] = NOT_CHECKED
        self._flag_positions(snapshot, now)
        return snapshot

    def _flag_positions(self, snapshot: dict, now: datetime) -> None:
        exits = {
            row["symbol"]: row["reason"]
            for row in self.repository.pending_orders()
            if row["side"] == "SELL"
        }
        today = to_market_time(now).date()
        stale = set(snapshot["data"]["stale_symbols"])
        for position in snapshot["positions"]:
            symbol = position["symbol"]
            messages = []
            if symbol in exits:
                messages.append(f"Caution: waiting for a trade to sell. {exits[symbol]}")
            elif position["exit_requested"]:
                messages.append("Caution: removed from watchlist, will be sold")
            if position["market_price"] <= position["stop_price"]:
                messages.append("Caution: price is at or below the stop")
            if to_market_time(position["opened_at"]).date() < today:
                messages.append("Caution: held overnight, will be sold at the next trade")
            if symbol in stale:
                messages.append("Caution: price data is out of date")
            if not position["sector"]:
                messages.append("Caution: sector unknown, sector limit not applied")
            position["flags"] = [
                {"severity": "caution", "message": message} for message in messages
            ]

    def toggle_automation(self, enabled) -> dict:
        if not isinstance(enabled, bool):
            raise PaperTradingError("'enabled' must be a boolean.")
        self.repository.set_automation(enabled)
        return self.snapshot()

    def toggle_data_loss_halt(self, enabled) -> dict:
        self.repository.set_data_loss_halt(enabled)
        return self.snapshot()

    def update_watchlist(self, symbol, action) -> dict:
        if action == "add":
            self.repository.add_symbol(symbol)
        elif action == "remove":
            self.repository.remove_symbol(symbol)
        else:
            raise PaperTradingError("Action must be 'add' or 'remove'.")
        return self.snapshot()

    def collection_symbols(self) -> list[str]:
        return self.repository.list_collection_symbols()
