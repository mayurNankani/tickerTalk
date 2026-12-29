"""Query Service
Business logic for handling different types of user queries.

Modification: Web search now anchors to the primary company (first
analysis in session) to maintain consistent linkage, even when other
companies are mentioned in follow-ups.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
from typing import Any, Dict, List, Optional

from flask import session

try:
    from repositories.stock_repository import IStockRepository
except ImportError:
    from web.repositories.stock_repository import IStockRepository

from .formatting_service import FormattingService
from .llm_service import LLMService
from .query.article_matcher import (
    extract_ticker_from_context,
    find_matching_article,
    summarize_news_article,
)
from .query.comparison_helper import (
    _COMPARISON_SIGNALS,
    _COMPARISON_SKIP_WORDS,
    check_contradictions,
    detect_horizon_from_message,
    extract_comparison_tickers,
    extract_label_for_horizon,
    fetch_comparison_cards_parallel,
    format_web_links,
    get_web_search_response,
    llm_extract_comparison_tickers,
)

__all__ = [
    "QueryService",
    "_COMPARISON_SIGNALS",
    "_COMPARISON_SKIP_WORDS",
    "extract_ticker_from_context",
    "find_matching_article",
]


class QueryService:
    """
    Handles various query types: followups, earnings, news, comparisons
    Implements query parsing and LLM interaction logic
    """

    _COMPARISON_SIGNALS = _COMPARISON_SIGNALS

    def __init__(
        self,
        repository: IStockRepository,
        llm_service: LLMService,
        formatting_service: FormattingService,
    ):
        self.repository = repository
        self.llm = llm_service
        self.formatter = formatting_service

    def handle_followup(
        self,
        user_message: str,
        context: str,
        model_key: str,
        current_ticker: str = '',
    ) -> str:
        """
        Handle follow-up questions about previous analysis
        Uses parallel LLM + web search with confidence-based selection
        """
        # Check for contradictions in buy/sell questions
        contradiction_response = self._check_contradictions(user_message, context)
        if contradiction_response:
            return contradiction_response

        # Check for additional stock comparisons
        additional_data = self._detect_and_fetch_additional_stocks(
            user_message, context, model_key, current_ticker
        )

        # Build enhanced context
        enhanced_context = context
        instruction_suffix = ""

        if additional_data:
            enhanced_context += "\n\n<b>Additional Stock Data (for comparison):</b><br>" + additional_data
            instruction_suffix = (
                "\n\nIMPORTANT: I have fetched REAL DATA for the additional stock mentioned in the question. "
                "This data is shown in the 'Additional Stock Data' section above. "
                "USE THIS DATA DIRECTLY in your answer - do NOT suggest the user look it up elsewhere. "
                "Extract the specific metrics requested (PE ratio, price, market cap, etc.) from the data provided "
                "and present them clearly in your response."
            )

        # Run LLM and web search in parallel
        # Capture primary identifier from session BEFORE threads (avoid request context use inside worker)
        primary_ticker = session.get('primary_ticker')
        primary_company_name = session.get('primary_company_name')

        with ThreadPoolExecutor(max_workers=2) as executor:
            llm_future = executor.submit(
                self._get_llm_response,
                user_message,
                enhanced_context,
                instruction_suffix,
                model_key,
                primary_ticker or '',
                primary_company_name or '',
            )
            web_future = executor.submit(
                self._get_web_search_response,
                user_message,
                context,
                primary_ticker,
                primary_company_name,
            )

            try:
                llm_response = llm_future.result(timeout=45)
            except Exception as exc:
                print(f"[WARN] LLM future failed: {exc}")
                llm_response = {
                    'response': 'The analysis model timed out or encountered an error. Please try again.',
                    'confidence': 'LOW',
                }

            try:
                web_results = web_future.result(timeout=15)
            except Exception as exc:
                print(f"[WARN] Web search future failed: {exc}")
                web_results = {'results': [], 'query': user_message}

        # Determine confidence and choose response
        return self._select_best_response(llm_response, web_results, model_key)

    def _get_llm_response(
        self,
        user_message: str,
        context: str,
        instruction_suffix: str,
        model_key: str,
        primary_ticker: str = '',
        primary_company_name: str = '',
    ) -> Dict[str, Any]:
        """Get LLM response with confidence assessment"""
        stock_identity = ''
        if primary_ticker or primary_company_name:
            name = primary_company_name or primary_ticker
            ticker = primary_ticker or ''
            stock_identity = (
                f"The primary stock being discussed is {name} (ticker: {ticker}). "
                f"Always refer to it by name, never as 'the discussed stock' or 'the company'.\n\n"
            )
        prompt = (
            f"{stock_identity}"
            f"Here is the stock analysis context for reference (from yfinance and internal agents):\n{context}\n\n"
            f"Now answer the user's question: {user_message}\n\n"
            f"FORMATTING INSTRUCTIONS - Use HTML for proper display:\n"
            f"- Use <b>text</b> for bold important terms\n"
            f"- Use <br> for line breaks between paragraphs\n"
            f"- When listing multiple points, use proper HTML lists:\n"
            f"  * For bullet points: <ul><li>First point</li><li>Second point</li></ul>\n"
            f"  * For numbered lists: <ol><li>First</li><li>Second</li></ol>\n"
            f"- DO NOT use plain text bullets like '•', '-', or '*' - always use HTML <ul><li> tags\n"
            f"- For paragraphs, just use regular text with <br> between them\n"
            f"- Keep your response natural - use lists when appropriate, paragraphs when better\n"
            f"\nIMPORTANT: At the end of your response, add a confidence score on a new line:\n"
            f"CONFIDENCE: [HIGH/MEDIUM/LOW]\n"
            f"- HIGH: You have specific data from the context to answer completely\n"
            f"- MEDIUM: You can partially answer but some info might be missing\n"
            f"- LOW: The context doesn't contain enough information to answer well\n"
            f"{instruction_suffix}"
        )

        response = self.llm.generate(prompt, model_key)

        # Extract confidence level
        confidence_match = re.search(r'CONFIDENCE:\s*(HIGH|MEDIUM|LOW)', response, re.IGNORECASE)
        confidence = confidence_match.group(1).upper() if confidence_match else 'MEDIUM'

        # Remove confidence marker from response
        clean_response = re.sub(
            r'\n?CONFIDENCE:\s*(HIGH|MEDIUM|LOW)\n?', '', response, flags=re.IGNORECASE
        )

        return {
            'response': clean_response.strip(),
            'confidence': confidence,
        }

    def _get_web_search_response(
        self,
        user_message: str,
        context: str,
        primary_ticker: Optional[str],
        primary_company_name: Optional[str],
    ) -> Dict[str, Any]:
        """Get web search results for the question."""
        return get_web_search_response(user_message, context, primary_ticker, primary_company_name)

    def _select_best_response(
        self,
        llm_result: Dict[str, Any],
        web_result: Dict[str, Any],
        model_key: str,
    ) -> str:
        """Select best response based on LLM confidence."""
        confidence = llm_result.get('confidence', 'MEDIUM')
        llm_response = llm_result.get('response', '')
        web_results = web_result.get('results', [])

        if confidence == 'HIGH':
            return llm_response
        if confidence == 'MEDIUM' and not web_results:
            return llm_response
        if confidence == 'LOW' and web_results:
            links_html = self._format_web_links(web_results)
            return (
                f"I don't have enough information in the current analysis to answer this confidently. "
                f"Here are some relevant sources you can check:<br><br>{links_html}"
            )
        if confidence == 'MEDIUM' and web_results:
            links_html = self._format_web_links(web_results)
            return (
                f"{llm_response}<br><br>"
                f"<b>Related sources for more information:</b><br>{links_html}"
            )
        return llm_response

    def _format_web_links(self, results: List[Dict]) -> str:
        """Format web search results as clickable links without summarization."""
        return format_web_links(results)

    def _check_contradictions(self, user_message: str, context: str) -> Optional[str]:
        """Check if user is asking about a contradictory recommendation."""
        return check_contradictions(user_message, context)

    def _extract_label_for_horizon(self, ctx: str, horizon: str) -> Optional[str]:
        """Extract recommendation label for given time horizon."""
        return extract_label_for_horizon(ctx, horizon)

    def _detect_horizon_from_message(self, msg: str) -> str:
        """Detect time horizon from message."""
        return detect_horizon_from_message(msg)

    def _detect_and_fetch_additional_stocks(
        self,
        user_message: str,
        context: str,
        model_key: str = 'gemma3',
        current_ticker: str = '',
    ) -> str:
        """Detect and fetch data for additional stocks mentioned in comparison queries."""
        if not self._COMPARISON_SIGNALS.search(user_message):
            return ''

        if not current_ticker:
            all_matches = re.findall(r'data-ticker="([^\"]+)"', context)
            current_ticker = all_matches[0] if all_matches else ''
        print(f"[DEBUG] _detect_and_fetch_additional_stocks: current_ticker={current_ticker!r}")
        additional_tickers = self._extract_comparison_tickers(user_message, current_ticker, context)
        if not additional_tickers:
            additional_tickers = self._llm_extract_comparison_tickers(user_message, current_ticker, model_key)
        if not additional_tickers:
            return ''

        return fetch_comparison_cards_parallel(self.repository, additional_tickers)

    def _extract_comparison_tickers(
        self, user_message: str, current_ticker: str, context: str
    ) -> List[str]:
        """Deterministically extract comparison tickers from the query and context."""
        return extract_comparison_tickers(self.repository, user_message, current_ticker, context)

    def _llm_extract_comparison_tickers(
        self, user_message: str, current_ticker: str, model_key: str
    ) -> List[str]:
        """Ask the LLM whether the follow-up question requests a stock comparison."""
        return llm_extract_comparison_tickers(self.llm, user_message, current_ticker, model_key)

    def handle_earnings_query(self, ticker: str) -> str:
        """Handle earnings-specific queries."""
        earnings_result = self.repository.get_earnings(ticker)

        if earnings_result.get('status') != 'ok':
            return f"Could not fetch earnings for {ticker}."

        return self.formatter.format_earnings_html(ticker, earnings_result['data'])

    def handle_news_article(self, article: Dict[str, Any], model_key: str) -> str:
        """Handle news article summarization."""
        return summarize_news_article(self.llm, article, model_key)

    @staticmethod
    def extract_ticker_from_context(context: str, history: List) -> Optional[str]:
        """Extract ticker symbol from analysis context or history."""
        return extract_ticker_from_context(context, history)

    @staticmethod
    def find_matching_article(user_message: str, news_articles: List[Dict]) -> Optional[Dict]:
        """Find a matching news article for user's query."""
        return find_matching_article(user_message, news_articles)
