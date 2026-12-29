"""Scoring constants, tooltips, and shared formatting helpers."""

from __future__ import annotations

from typing import Any, Dict

# Sector-specific weight adjustments for fundamental metrics
SECTOR_WEIGHTS: Dict[str, Dict[str, float]] = {
    "Technology": {"growth": 1.5, "valuation": 0.7, "profitability": 1.3, "health": 0.8},
    "Financial": {"growth": 0.8, "valuation": 1.2, "profitability": 1.1, "health": 1.5},
    "Healthcare": {"growth": 1.3, "valuation": 0.9, "profitability": 1.0, "health": 1.2},
    "Consumer": {"growth": 1.0, "valuation": 1.0, "profitability": 1.2, "health": 1.0},
    "Energy": {"growth": 0.9, "valuation": 1.3, "profitability": 1.4, "health": 1.1},
    "Utilities": {"growth": 0.6, "valuation": 1.1, "profitability": 1.0, "health": 1.3},
    "default": {"growth": 1.0, "valuation": 1.0, "profitability": 1.0, "health": 1.0},
}

# One-line human-friendly tooltips used to build the summary returned with analysis
FUNDAMENTAL_TOOLTIPS: Dict[str, str] = {
    "market_cap": "Company size measured as share price × shares outstanding; context for stability/risk.",
    "pe_ratio": "Price divided by last 12 months' earnings; lower often means cheaper relative to earnings.",
    "forward_pe": "Price divided by projected earnings; shows valuation based on expected profit.",
    "peg_ratio": "PE divided by earnings growth rate; adjusts valuation for growth (≈1 ≈ fair).",
    "price_to_book": "Price relative to book value per share; useful for asset-heavy businesses.",
    "price_to_sales": "Market value divided by revenue; handy for low-margin firms.",
    "enterprise_value": "Company value including debt and cash; used for capital-structure-neutral comparisons.",
    "enterprise_to_revenue": "EV divided by revenue; valuation vs sales.",
    "enterprise_to_ebitda": "EV divided by operating earnings; common cross-company valuation.",
    "revenue_growth": "Year-over-year top-line growth; indicates demand and expansion speed.",
    "earnings_growth": "Growth in net income; shows profit trend and scalability.",
    "earnings_quarterly_growth": "Recent quarterly earnings momentum versus prior periods.",
    "debt_to_equity": "Total debt ÷ shareholders' equity; higher means more leverage risk.",
    "current_ratio": "Current assets ÷ current liabilities; measures short-term liquidity.",
    "quick_ratio": "(Current assets − inventory) ÷ current liabilities; stricter liquidity check.",
    "total_cash": "Cash on the balance sheet; available liquidity and cushion.",
    "total_debt": "Sum of borrowings; indicates leverage exposure.",
    "profit_margins": "Net profit ÷ revenue; higher = more profit retained per sale.",
    "operating_margins": "Operating income ÷ revenue; shows operational efficiency.",
    "gross_margins": "Gross profit ÷ revenue; basic product/service margin.",
    "return_on_equity": "Net income ÷ shareholder equity; how well equity generates profit.",
    "return_on_assets": "Net income ÷ total assets; efficiency of asset use.",
    "dividend_yield": "Annual dividends ÷ share price; income return from holding the stock.",
    "payout_ratio": "Share of earnings paid as dividends; indicates dividend sustainability.",
    "dividend_rate": "Dollar dividend paid per share annually.",
    "inventory_turnover": "How often inventory is sold per period; higher usually means efficiency.",
    "asset_turnover": "Revenue ÷ total assets; measures how effectively assets generate sales.",
}

TECHNICAL_TOOLTIPS: Dict[str, str] = {
    "current_price": "The most recent closing price; immediate market value reference.",
    "price_change": "Percent change from previous close; shows short-term movement.",
    "rsi": "Relative Strength Index (0–100); <30 often oversold (buy), >70 overbought (sell).",
    "stoch_k": "Stochastic %K; compares close to recent high-low range (used with %D).",
    "stoch_d": "Stochastic %D; smoothed %K used for crossovers.",
    "ultimate_oscillator": "Momentum indicator using multiple timeframes to reduce false signals.",
    "macd": "MACD line (short EMA − long EMA); shows trend direction and momentum.",
    "macd_signal": "Smoothed MACD used for crossovers (trade signal line).",
    "macd_hist": "MACD − signal; rising positive histogram shows strengthening bullish momentum.",
    "adx": "Average Directional Index; measures trend strength (values > ~25 indicate a strong trend).",
    "adx_positive": "+DI (directional indicator); when > -DI indicates upward bias.",
    "adx_negative": "-DI (directional indicator); when > +DI indicates downward bias.",
    "bb_upper": "Bollinger upper band; price near bands signals extremes.",
    "bb_middle": "Bollinger middle (MA); center of the bands.",
    "bb_lower": "Bollinger lower band; price near bands signals extremes.",
    "bb_width": "Width of Bollinger Bands relative to MA; narrow = low volatility, wide = high volatility.",
    "atr": "Average True Range; average size of daily price moves (volatility measure).",
    "obv": "On-Balance Volume; cumulative volume trend used to confirm price moves.",
    "mfi": "Money Flow Index; volume-weighted momentum oscillator, extremes suggest overbought/oversold.",
    "sma_20": "20-period Simple Moving Average; price above suggests short-term uptrend.",
    "sma_50": "50-period Simple Moving Average; price above suggests medium-term uptrend.",
    "sma_200": "200-period Simple Moving Average; price above suggests long-term uptrend.",
    "ema_20": "20-period Exponential Moving Average; gives more weight to recent prices.",
    "above_sma_20": "Boolean: whether price is above the 20-period SMA (quick trend check).",
    "above_sma_50": "Boolean: whether price is above the 50-period SMA (quick trend check).",
    "above_sma_200": "Boolean: whether price is above the 200-period SMA (long-term trend check).",
    "sma_20_cross_50": "True when SMA20 crossed above SMA50 on the latest bar.",
    "sma_50_cross_200": "True when SMA50 crosses above SMA200 indicating a major bullish trend change (golden cross).",
}

NOT_ENOUGH_DATA = "Not enough data to rate this horizon"
FUNDAMENTALS_MISSING = "Company financials not available (scored as neutral)"
TECHNICALS_MISSING = "Technical data unavailable — scored as neutral"
SHORT_HISTORY_NOTE = "Not enough price history for a 200-day average (not counted)"


def _format_value(val: Any) -> str:
    try:
        if isinstance(val, float):
            return str(round(val, 4))
        return str(val)
    except Exception:
        return str(val)


def missing_component(summary: str) -> Dict[str, Any]:
    """Neutral score for the composite, clearly marked so it never reads as a HOLD."""
    return {"label": "N/A", "summary": summary, "score": 50, "confidence": 0, "has_data": False}
