"""Plain-English per-symbol risk flags. There is deliberately no combined risk score."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from core.paper_trading import constants as c

BLOCKING = "blocking"
CAUTION = "caution"

_SECTOR_PERCENT = f"{c.MAX_SECTOR_EQUITY_FRACTION:.0%}"

_FLAGS = {
    "daily_loss_limit": (BLOCKING, "Blocked: daily loss limit reached"),
    "weekly_loss_limit": (BLOCKING, "Blocked: weekly loss limit reached"),
    "position_limit": (BLOCKING, f"Blocked: position limit reached ({c.MAX_POSITIONS})"),
    "sector_limit": (BLOCKING, f"Blocked: sector limit reached ({_SECTOR_PERCENT})"),
    "open_risk_limit": (BLOCKING, "Blocked: open risk limit reached"),
    "near_close": (BLOCKING, "Blocked: too close to market close"),
    "too_early": (BLOCKING, "Blocked: too early in the trading day"),
    "market_closed": (BLOCKING, "Blocked: market is closed"),
    "calendar_unavailable": (BLOCKING, "Blocked: no market calendar for this date"),
    "stale_data": (BLOCKING, "Blocked: price data is out of date"),
    "insufficient_data": (BLOCKING, "Blocked: not enough price data yet"),
    "low_coverage": (BLOCKING, "Blocked: too few watched stocks have current prices"),
    "weak_breadth": (BLOCKING, "Blocked: most watched stocks are below today's average price"),
    "daily_entry_limit": (
        BLOCKING,
        f"Blocked: daily entry limit reached ({c.MAX_NEW_ENTRIES_PER_DAY})",
    ),
    "already_traded_today": (BLOCKING, "Blocked: already traded today"),
    "already_held": (BLOCKING, "Blocked: already holding or buying this stock"),
    "automation_off": (BLOCKING, "Blocked: automatic entries are turned off"),
    "below_minimum_order": (
        BLOCKING,
        f"Blocked: below the minimum order size (${c.MIN_ORDER_NOTIONAL:.0f})",
    ),
    "partial_day_average": (BLOCKING, "Blocked: average price covers only part of today"),
    "data_lost": (BLOCKING, "Blocked: some price updates were lost today"),
    "data_gaps": (CAUTION, "Caution: gaps in today's price data"),
    "vwap_disabled": (CAUTION, "Caution: VWAP entry and exit rules are disabled today"),
    "sector_unknown": (CAUTION, "Caution: sector unknown, sector limit not applied"),
    "far_above_average": (CAUTION, "Caution: price is far above today's average price"),
    "choppy": (CAUTION, "Caution: choppier than most"),
}


@dataclass(frozen=True)
class Flag:
    code: str
    severity: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def flag(code: str) -> Flag:
    severity, message = _FLAGS[code]
    return Flag(code, severity, message)


def ordered_flags(codes) -> tuple[Flag, ...]:
    """Unique flags, blocking first, in a stable order."""
    wanted = set(codes)
    found = [flag(code) for code in _FLAGS if code in wanted]
    return tuple(sorted(found, key=lambda item: item.severity != BLOCKING))
