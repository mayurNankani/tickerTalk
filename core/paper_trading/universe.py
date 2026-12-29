"""Dated, fixed S&P-derived starter universe; this is not an official index file."""

UNIVERSE_AS_OF = "2026-12-28"
UNIVERSE_SOURCE = "S&P 500-derived starter list; selected high-volume mega/large-cap symbols"

# A capped, high-volume liquid starter cohort with sector labels for portfolio constraints.
SEED_UNIVERSE = {
    "AAPL": "Information Technology",
    "MSFT": "Information Technology",
    "NVDA": "Information Technology",
    "AVGO": "Information Technology",
    "ORCL": "Information Technology",
    "CRM": "Information Technology",
    "CSCO": "Information Technology",
    "AMD": "Information Technology",
    "AMZN": "Consumer Discretionary",
    "TSLA": "Consumer Discretionary",
    "NKE": "Consumer Discretionary",
    "WMT": "Consumer Staples",
    "KO": "Consumer Staples",
    "PEP": "Consumer Staples",
    "PG": "Consumer Staples",
    "LLY": "Health Care",
    "UNH": "Health Care",
    "JNJ": "Health Care",
    "PFE": "Health Care",
    "JPM": "Financials",
    "V": "Financials",
    "BAC": "Financials",
    "WFC": "Financials",
    "XOM": "Energy",
    "CVX": "Energy",
    "COP": "Energy",
    "CAT": "Industrials",
    "NEE": "Utilities",
    "DIS": "Communication Services",
    "META": "Communication Services",
}

MAX_SYMBOLS = 30
