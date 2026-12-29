"""Ticker resolution mixin for StockAnalysisService."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from models import CompanyMatch

# Common English words that happen to be valid tickers — never treat these as tickers
# when they appear inside a sentence (multi-word query).
_ENGLISH_STOPWORDS = {
    "A", "I", "IS", "IT", "IN", "ON", "AT", "TO", "DO", "GO",
    "BE", "BY", "MY", "AN", "OR", "OF", "AS", "SO", "IF", "NO",
    "UP", "US", "WE", "HE", "ME", "AM", "PM", "VS", "RE",
    "THE", "FOR", "AND", "NOT", "ARE", "ALL", "CAN", "HAS",
    "ITS", "WAS", "HAD", "DID", "GET", "GOT", "BUY", "NOW",
    "NEW", "TOP", "LOW", "HOW", "WHY", "WHO", "THIS", "THAT",
    "GOOD", "BEST", "SELL", "HOLD", "TIME", "WILL", "BEEN",
}


class TickerResolverMixin:
    """Resolve user queries to validated ticker symbols via quote checks and company lookup."""

    def find_ticker(self, query: str) -> Optional[CompanyMatch]:
        """Find ticker from query — tries ticker validation first, then company search."""
        print(f"[DEBUG] find_ticker called with: '{query}'")

        ticker_match = self._try_ticker_tokens(query)
        if ticker_match:
            print(f"[DEBUG] Ticker match found: {ticker_match}")
            return ticker_match

        print("[DEBUG] No ticker match, falling back to company search")
        company_match = self._search_company(query)
        print(f"[DEBUG] Company search result: {company_match}")
        return company_match

    def _try_ticker_tokens(self, query: str) -> Optional[CompanyMatch]:
        """Try to find valid ticker in query string."""
        try:
            def _is_valid_quote(raw_quote: Dict[str, Any]) -> bool:
                if not isinstance(raw_quote, dict):
                    return False
                data = raw_quote.get("data")
                if not isinstance(data, dict):
                    return False
                if data.get("error"):
                    return False
                price = data.get("price")
                if price is None:
                    return False
                symbol = data.get("symbol") or ""
                if symbol.startswith("^"):
                    return True
                if 1 <= len(symbol) <= 5 and symbol.upper() == symbol:
                    return True
                return False

            original_query = query.strip()
            normalized_query = original_query.upper()

            is_ticker_like = (
                normalized_query.startswith("^")
                or (len(normalized_query) <= 5 and original_query.isupper())
                or (len(normalized_query) <= 5 and any(c in original_query for c in ".0123456789-"))
            )

            if is_ticker_like:
                quote_result = self.repository.get_quote(normalized_query)
                if _is_valid_quote(quote_result):
                    data = quote_result["data"]
                    longname = (
                        data.get("name")
                        or data.get("shortName")
                        or data.get("longName")
                        or data.get("symbol")
                        or normalized_query
                    )
                    return CompanyMatch(
                        symbol=data.get("symbol", normalized_query),
                        long_name=longname,
                        short_name=data.get("shortName"),
                    )

            candidates = re.findall(r"\b[\^A-Za-z0-9\.\-]{1,6}\b", query)

            for token in candidates:
                token = token.strip()
                if not token:
                    continue

                if token.startswith("^"):
                    cand = token
                else:
                    if token.isalpha() or token.isalnum():
                        cand = token.upper()
                    else:
                        continue

                if cand in _ENGLISH_STOPWORDS:
                    continue

                quote_result = self.repository.get_quote(cand)
                if _is_valid_quote(quote_result):
                    data = quote_result["data"]
                    longname = (
                        data.get("name")
                        or data.get("shortName")
                        or data.get("longName")
                        or data.get("symbol")
                        or cand
                    )
                    return CompanyMatch(
                        symbol=data.get("symbol", cand),
                        long_name=longname,
                        short_name=data.get("shortName"),
                    )
        except Exception as e:
            print(f"Error in ticker validation: {e}")

        return None

    def _search_company(self, query: str) -> Optional[CompanyMatch]:
        """Search for company by name."""
        print(f"[DEBUG] Searching company for query: {query}")
        match = self.repository.search_company(query)
        print(f"[DEBUG] Company search returned: {match}")
        if not match:
            return None

        return CompanyMatch(
            symbol=match["symbol"],
            long_name=match.get("long_name"),
            short_name=match.get("short_name"),
        )
