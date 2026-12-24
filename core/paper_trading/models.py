"""Portfolio inputs and order outputs shared by entries, exits and sizing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from core.paper_trading import constants as c


@dataclass(frozen=True)
class Position:
    """An open paper position.

    ``entry_price`` is the per-share cost including entry slippage and fees.
    ``stop_fraction`` is fixed at entry and must be persisted with the position.
    """

    symbol: str
    quantity: float
    entry_price: float
    opened_at: str | datetime
    stop_fraction: float = c.STOP_MIN_FRACTION
    sector: str | None = None
    mark_price: float | None = None

    @property
    def stop_price(self) -> float:
        return self.entry_price * (1 - self.stop_fraction)


@dataclass(frozen=True)
class EntryOrder:
    """A selected entry awaiting a fill. Quantity is an estimate at ``reference_price``."""

    symbol: str
    rank: int
    score: float
    bar_at: str
    reference_price: float
    quantity: float
    notional: float
    stop_fraction: float
    risk_amount: float
    sector: str | None = None


@dataclass(frozen=True)
class PortfolioState:
    """Snapshot supplied by the caller.

    ``entries_today`` and ``symbols_entered_today`` count filled entries only.
    Unfilled buys go in ``pending_entries``; they reserve slots, cash, sector and risk.
    """

    equity: float
    cash: float
    positions: tuple[Position, ...] = ()
    pending_entries: tuple[EntryOrder, ...] = ()
    entries_today: int = 0
    symbols_entered_today: frozenset[str] = frozenset()
    daily_loss_halted: bool = False
    weekly_loss_halted: bool = False
    automation_enabled: bool = True
