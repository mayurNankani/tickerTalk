"""Named strategy and risk constants for the local paper simulation.

Every value here is an untested starting point, not a fitted or validated parameter.
Risk limits are deterministic guardrails; no ranker or model can change them.
Changing any value that affects decisions should bump ``STRATEGY_VERSION``.
"""

from __future__ import annotations

STRATEGY_VERSION = "momentum-vwap-15m-v3"
STRATEGY_LABEL = "30-minute momentum / session VWAP, 15-minute entry checks"

# Costs (adverse, per side).
SLIPPAGE_RATE = 0.0025
COMMISSION_RATE = 0.0
EXIT_COST_RATE = SLIPPAGE_RATE + COMMISSION_RATE

# Session timing, in minutes.
FIRST_ENTRY_HOUR = 10
FIRST_ENTRY_MINUTE = 0
LAST_ENTRY_BEFORE_CLOSE_MINUTES = 120
FLATTEN_BEFORE_CLOSE_MINUTES = 15
ENTRY_INTERVAL_MINUTES = 15
ENTRY_FILL_GRACE_MINUTES = 3

# Feature window and data quality.
MOMENTUM_WINDOW_MINUTES = 30
MAX_MISSING_MINUTES = 3
MAX_CONSECUTIVE_MISSING_MINUTES = 2
MIN_WATCHLIST_COVERAGE = 0.80
PARTIAL_VWAP_COVERAGE = 0.90

# Entry filter.
MIN_RETURN_30M = 0.0075
MIN_VWAP_PREMIUM = 0.001
MIN_BREADTH_ABOVE_VWAP = 0.50

# Ordinary exit.
MIN_HOLD_MINUTES = 60
EXIT_VWAP_DISCOUNT = 0.002
EXIT_CONFIRMATION_MINUTES = 3

# Position and portfolio limits.
MAX_NEW_ENTRIES_PER_DAY = 2
MAX_POSITIONS = 3
MAX_POSITION_EQUITY_FRACTION = 0.20
MAX_SECTOR_EQUITY_FRACTION = 0.40
MAX_POSITION_STOP_RISK_FRACTION = 0.002
MAX_PORTFOLIO_STOP_RISK_FRACTION = 0.01
DAILY_EQUITY_LOSS_LIMIT = 0.01
WEEKLY_EQUITY_LOSS_LIMIT = 0.02
MIN_ORDER_NOTIONAL = 25.0
QUANTITY_DECIMALS = 4

# Volatility-scaled stop:
#   clamp(STOP_VOLATILITY_MULTIPLE * sigma_1m * sqrt(STOP_HORIZON_MINUTES), MIN, MAX)
STOP_VOLATILITY_MULTIPLE = 2.0
STOP_HORIZON_MINUTES = MIN_HOLD_MINUTES
STOP_MIN_FRACTION = 0.01
STOP_MAX_FRACTION = 0.025

# Ranking and caution flags.
RANK_VOLATILITY_FLOOR = 0.0001
EXTENDED_ABOVE_VWAP = 0.02
CHOPPY_VOLATILITY_MULTIPLE = 1.5
CHOPPY_MIN_COVERED = 5

# Tolerance so that exact threshold values are not lost to binary rounding.
EPSILON = 1e-12
