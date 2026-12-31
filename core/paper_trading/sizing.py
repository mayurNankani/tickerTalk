"""Stop distance, fractional position sizing and portfolio exposure arithmetic."""

from __future__ import annotations

import math
from dataclasses import dataclass

from core.paper_trading import constants as c
from core.paper_trading.models import EntryOrder, Position


@dataclass(frozen=True)
class SizingResult:
    """``block_code`` is None when the order is allowed; otherwise quantity is zero."""

    quantity: float
    notional: float  # quantity * fill_price, i.e. including entry slippage
    fill_price: float
    stop_fraction: float
    risk_amount: float  # expected loss at the stop, including exit cost
    block_code: str | None = None


def stop_fraction(
    volatility: float,
    *,
    multiple: float = c.STOP_VOLATILITY_MULTIPLE,
    horizon_minutes: int = c.STOP_HORIZON_MINUTES,
    min_fraction: float = c.STOP_MIN_FRACTION,
    max_fraction: float = c.STOP_MAX_FRACTION,
) -> float:
    """Volatility-scaled stop distance below the entry price.

    ``multiple * sigma_1m * sqrt(horizon_minutes)`` clamped to [min_fraction, max_fraction].
    Default is ``2 * sigma_1m * sqrt(60)`` clamped to [1%, 2.5%]. Unusable volatility gets
    the widest stop, which gives the smallest position.
    """
    if not math.isfinite(volatility) or volatility < 0:
        return max_fraction
    raw = multiple * volatility * math.sqrt(horizon_minutes)
    return min(max_fraction, max(min_fraction, raw))


def floor_quantity(quantity: float) -> float:
    scale = 10**c.QUANTITY_DECIMALS
    return math.floor(quantity * scale + 1e-7) / scale


def stop_risk(position: Position) -> float:
    return position.quantity * position.entry_price * (position.stop_fraction + c.EXIT_COST_RATE)


def open_risk(positions: tuple[Position, ...], pending: tuple[EntryOrder, ...] = ()) -> float:
    return sum(stop_risk(item) for item in positions) + sum(item.risk_amount for item in pending)


def sector_exposure(
    sector: str, positions: tuple[Position, ...], pending: tuple[EntryOrder, ...] = ()
) -> float:
    """Exposure marked at the higher of cost and last price, so losses free no room."""
    held = sum(
        item.quantity * max(item.entry_price, item.mark_price or item.entry_price)
        for item in positions
        if item.sector == sector
    )
    return held + sum(item.notional for item in pending if item.sector == sector)


def size_position(
    *,
    price: float,
    equity: float,
    cash: float,
    stop_fraction: float,
    current_open_risk: float = 0.0,
    current_sector_exposure: float | None = None,
    min_stop_fraction: float = c.STOP_MIN_FRACTION,
    max_stop_fraction: float = c.STOP_MAX_FRACTION,
    max_position_stop_risk_fraction: float = c.MAX_POSITION_STOP_RISK_FRACTION,
    max_sector_equity_fraction: float = c.MAX_SECTOR_EQUITY_FRACTION,
) -> SizingResult:
    """Size a buy at raw observed ``price``.

    notional = risk budget / (stop + exit cost), capped by 20% of equity, available cash,
    portfolio risk room and sector room. ``current_sector_exposure=None`` means the
    sector is unknown and no sector cap applies.
    """
    if not min_stop_fraction <= stop_fraction <= max_stop_fraction:
        raise ValueError("stop_fraction is outside the allowed range.")
    if not all(math.isfinite(value) for value in (price, equity, cash)) or price <= 0:
        return SizingResult(0.0, 0.0, 0.0, stop_fraction, 0.0, "below_minimum_order")

    fill_price = price * (1 + c.SLIPPAGE_RATE)
    loss_per_notional = stop_fraction + c.EXIT_COST_RATE
    equity = max(0.0, equity)
    risk_room = equity * c.MAX_PORTFOLIO_STOP_RISK_FRACTION - current_open_risk
    limits = {
        "risk_budget": equity * max_position_stop_risk_fraction / loss_per_notional,
        "position_cap": equity * c.MAX_POSITION_EQUITY_FRACTION,
        "cash": max(0.0, cash) / (1 + c.COMMISSION_RATE),
        "open_risk_limit": max(0.0, risk_room) / loss_per_notional,
    }
    if current_sector_exposure is not None:
        limits["sector_limit"] = max(
            0.0, equity * max_sector_equity_fraction - current_sector_exposure
        )
    binding = min(limits, key=limits.__getitem__)
    quantity = floor_quantity(limits[binding] / fill_price)
    notional = quantity * fill_price
    if notional < c.MIN_ORDER_NOTIONAL:
        code = binding if binding in {"open_risk_limit", "sector_limit"} else "below_minimum_order"
        return SizingResult(0.0, 0.0, fill_price, stop_fraction, 0.0, code)
    return SizingResult(
        quantity, notional, fill_price, stop_fraction, notional * loss_per_notional
    )


def loss_limit_reached(baseline_equity: float, equity: float, limit: float) -> bool:
    """True when equity is down ``limit`` or more from the baseline. Fails closed."""
    if not (math.isfinite(baseline_equity) and math.isfinite(equity)) or baseline_equity <= 0:
        return True
    return (baseline_equity - equity) / baseline_equity >= limit - c.EPSILON
