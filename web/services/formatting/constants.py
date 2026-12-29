"""Tooltip dictionaries, disclaimers, and text-parsing constants for FormattingService."""

from __future__ import annotations

# Tooltip definitions
FUNDAMENTAL_TOOLTIPS = {
    "market_cap": "Company size measured as share price × shares outstanding; context for stability/risk.",
    "pe_ratio": "Price divided by last 12 months' earnings; lower often means cheaper relative to earnings.",
    "forward_pe": "Price divided by projected earnings; shows valuation based on expected profit.",
    "peg_ratio": "PE divided by earnings growth rate; adjusts valuation for growth (≈1 ≈ fair).",
    "price_to_book": "Price relative to book value per share; useful for asset-heavy businesses.",
    "revenue_growth": "Year-over-year top-line growth; indicates demand and expansion speed.",
    "earnings_growth": "Growth in net income; shows profit trend and scalability.",
    "profit_margins": "Net profit ÷ revenue; higher = more profit retained per sale.",
    "return_on_equity": "Net income ÷ shareholder equity; how well equity generates profit.",
    "debt_to_equity": "Total debt ÷ shareholders' equity; higher means more leverage risk.",
    "current_ratio": "Current assets ÷ current liabilities; measures short-term liquidity.",
    "dividend_yield": "Annual dividends ÷ share price; income return from holding the stock.",
}

TECHNICAL_TOOLTIPS = {
    "current_price": "The most recent closing price; immediate market value reference.",
    "price_change": "Percent change from previous close; shows short-term movement.",
    "rsi": "Relative Strength Index (0–100); <30 often oversold (buy), >70 overbought (sell).",
    "macd": "MACD line (short EMA − long EMA); shows trend direction and momentum.",
    "macd_signal": "Smoothed MACD used for crossovers (trade signal line).",
    "macd_hist": "MACD − signal; rising positive histogram shows strengthening bullish momentum.",
    "adx": "Average Directional Index; measures trend strength (values > ~25 indicate a strong trend).",
    "bb_width": "Width of Bollinger Bands relative to MA; narrow = low volatility, wide = high volatility.",
    "atr": "Average True Range; average size of daily price moves (volatility measure).",
    "mfi": "Money Flow Index; volume-weighted momentum oscillator, extremes suggest overbought/oversold.",
    "sma_20": "20-period Simple Moving Average; price above suggests short-term uptrend.",
    "sma_50": "50-period Simple Moving Average; price above suggests medium-term uptrend.",
    "sma_20_cross_50": "True when SMA20 crossed above SMA50 on the latest bar.",
}

RULES_DISCLAIMER = "Rule-based signals, not backtested and not personalized investment advice."
TECHNICAL_LEVELS_DISCLAIMER = (
    "Technical levels are historical price references for educational analysis, "
    "not personalized trade advice."
)
MARKET_PULSE_DISCLAIMER = "Educational market regime overview — not personalized investment advice."

# Corporate and geographic abbreviations whose trailing period should not end a sentence
_NON_BREAKING_ABBREVS = {
    "inc.", "corp.", "co.", "ltd.", "llc.", "l.l.c.", "lp.", "l.p.",
    "plc.", "p.l.c.", "u.s.", "u.s.a.", "u.k.", "s.a.", "n.v.", "b.v.",
    "a.g.", "s.e.", "s.r.l.", "s.p.a.", "st.", "mt.", "dr.", "mr.",
    "mrs.", "ms.", "jr.", "sr.", "no.", "vs.", "etc.", "e.g.", "i.e.",
    "dept.", "est.", "fig.", "prof.", "gov.", "gen.", "sen.", "rep.",
}
