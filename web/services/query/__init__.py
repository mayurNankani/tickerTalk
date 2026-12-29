"""Query service helper subpackage (article matching & comparison/search)."""

from __future__ import annotations

from .article_matcher import (
    extract_ticker_from_context,
    find_matching_article,
    summarize_news_article,
)
from .comparison_helper import (
    _COMPARISON_SIGNALS,
    _COMPARISON_SKIP_WORDS,
    check_contradictions,
    detect_horizon_from_message,
    extract_comparison_tickers,
    extract_label_for_horizon,
    fetch_comparison_cards_parallel,
    fetch_comparison_stock_card,
    format_web_links,
    get_web_search_response,
    llm_extract_comparison_tickers,
)

__all__ = [
    "_COMPARISON_SIGNALS",
    "_COMPARISON_SKIP_WORDS",
    "check_contradictions",
    "detect_horizon_from_message",
    "extract_comparison_tickers",
    "extract_label_for_horizon",
    "extract_ticker_from_context",
    "fetch_comparison_cards_parallel",
    "fetch_comparison_stock_card",
    "find_matching_article",
    "format_web_links",
    "get_web_search_response",
    "llm_extract_comparison_tickers",
    "summarize_news_article",
]
