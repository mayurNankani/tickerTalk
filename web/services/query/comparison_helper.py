"""Comparison ticker extraction, parallel stock card fetching, and web search helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
from typing import Any, Dict, List, Optional

from src.tools.web_search import ddg_search, normalize_result_url

_COMPARISON_SKIP_WORDS = {
    'a', 'an', 'and', 'or', 'the', 'to', 'vs', 'vs.', 'versus', 'compare', 'comparison',
    'better', 'worse', 'than', 'with', 'between', 'against', 'for', 'of', 'in', 'on',
    'is', 'are', 'was', 'were', 'do', 'does', 'did', 'should', 'would', 'could', 'may',
    'i', 'me', 'my', 'you', 'your', 'we', 'our', 'they', 'their', 'it', 'this', 'that',
    'please', 'show', 'tell', 'ask', 'full', 'analysis', 'report', 'stock', 'stocks',
}

# Keywords that signal a comparison intent — only run Gemma if one of these is present
_COMPARISON_SIGNALS = re.compile(
    r'\b(compare|vs\.?|versus|against|better than|worse than|compared to|'
    r'like|similar to|over|instead of|or)\b',
    re.IGNORECASE,
)


def get_web_search_response(
    user_message: str,
    context: str,
    primary_ticker: Optional[str],
    primary_company_name: Optional[str],
) -> Dict[str, Any]:
    """Get web search results anchored to the primary company."""
    # Fallback to first analysis block if primary missing
    if not primary_ticker:
        tickers = re.findall(r'data-ticker="([^\"]+)"', context)
        primary_ticker = tickers[0] if tickers else ''
    base_term = (primary_company_name or '').strip() or primary_ticker or ''

    # Build search anchored to primary company only (do NOT override with other mentioned tickers)
    search_query = f"{base_term} {user_message}".strip() if base_term else user_message

    try:
        results = ddg_search(search_query, max_results=3)
        return {
            'results': results,
            'query': search_query,
        }
    except Exception as e:
        print(f"Web search failed: {e}")
        return {'results': [], 'query': search_query}


def format_web_links(results: List[Dict]) -> str:
    """Format web search results as clickable links without summarization."""
    if not results:
        return "No additional sources found."

    links = []
    for i, result in enumerate(results[:5], 1):
        title = result.get('title', 'Source')
        url = normalize_result_url(result.get('url', '#'))
        snippet = result.get('snippet', '')

        # Show snippet as preview without LLM summarization
        link_html = (
            f'{i}. <a href="{url}" target="_blank" style="color:#3b82f6;text-decoration:underline;">'
            f'<b>{title}</b></a><br>'
            f'<span style="color:#5a6c7d;font-size:0.9em;">{snippet[:150]}...</span>'
        )
        links.append(link_html)

    return '<br><br>'.join(links)


def extract_comparison_tickers(
    repository: Any,
    user_message: str,
    current_ticker: str,
    context: str,
) -> List[str]:
    """Deterministically extract comparison tickers from the query and context.

    Prefers explicit ticker-like tokens, then company-name lookups, and
    excludes the current ticker so follow-up comparisons only fetch the other
    stock(s) being compared.
    """
    candidates: List[str] = []
    seen = set()

    def _add_candidate(value: str):
        ticker = (value or '').upper().strip()
        if not ticker or ticker in seen or ticker in {'N/A', current_ticker}:
            return
        if re.fullmatch(r'[A-Z0-9\.^]{1,10}', ticker):
            candidates.append(ticker)
            seen.add(ticker)

    # 1) Explicit ticker-like tokens from the user message
    for token in re.findall(r'\b[A-Z0-9\.\^]{1,10}\b', user_message):
        token_u = token.upper().strip()
        if token_u.lower() in _COMPARISON_SKIP_WORDS:
            continue
        if re.fullmatch(r'[A-Z0-9]{1,6}(?:\.[A-Z]{1,2})?|\^[A-Z0-9]+', token_u):
            _add_candidate(token_u)

    # 2) Title-case company names / multi-word names from the message
    title_tokens = re.findall(r'\b(?:[A-Z][a-z0-9&]+(?:\s+[A-Z][a-z0-9&]+){0,2})\b', user_message)
    for phrase in title_tokens:
        phrase_l = phrase.lower().strip()
        if phrase_l in _COMPARISON_SKIP_WORDS:
            continue
        match = repository.search_company(phrase)
        if match and match.get('symbol'):
            _add_candidate(match['symbol'])

    # 3) If the message is a follow-up, allow context to contribute a second ticker
    context_tickers = re.findall(r'data-ticker="([^"]+)"', context)
    for ticker in context_tickers:
        _add_candidate(ticker)

    return candidates[:5]


def llm_extract_comparison_tickers(
    llm: Any,
    user_message: str,
    current_ticker: str,
    model_key: str,
) -> List[str]:
    """Ask the LLM whether the follow-up question requests a stock comparison
    and, if so, which tickers to fetch.

    Returns a list of uppercase ticker symbols (excluding current_ticker),
    or an empty list if no comparison is intended.
    """
    prompt = (
        f"The user is currently viewing a stock analysis for ticker: {current_ticker}\n\n"
        f"User follow-up question: \"{user_message}\"\n\n"
        f"Task: Does the user explicitly ask to compare {current_ticker} with one or more OTHER specific companies or stocks?\n\n"
        f"Rules:\n"
        f"- Only return tickers for companies the user is clearly asking to compare against.\n"
        f"- Do NOT treat common English words or abbreviations (IT, AI, VS, US, PE, EPS, CEO, etc.) as ticker symbols.\n"
        f"- Do NOT return {current_ticker} itself.\n"
        f"- If the user is NOT asking for a comparison, respond with exactly: NONE\n"
        f"- If the user mentions a company by name (e.g. Apple, Google), convert it to its ticker symbol.\n\n"
        f"Respond with ONLY a comma-separated list of ticker symbols (e.g. AAPL,GOOGL) or the single word NONE. "
        f"No explanation, no punctuation, no markdown."
    )

    print(f"[LLM ticker extract] PROMPT:\n{prompt}")
    try:
        raw = llm.generate_raw(prompt, model_key).strip()
        print(f"[LLM ticker extract] RAW RESPONSE from {model_key}: '{raw}'")
        cleaned = re.sub(r'[`\n\r]', '', raw).strip()
        print(f"[LLM ticker extract] AFTER CLEAN: '{cleaned}'")
        if not cleaned or cleaned.upper() == 'NONE':
            print("[LLM ticker extract] → No comparison detected, returning []")
            return []
        tokens = [t.strip().upper() for t in cleaned.split(',')]
        valid = [
            t for t in tokens
            if re.match(r'^[A-Z]{1,5}$|^\^[A-Z0-9]+$', t) and t != current_ticker
        ]
        print(f"[LLM ticker extract] → Tokens={tokens} Valid={valid}")
        return valid[:5]
    except Exception as exc:
        print(f"[WARN] LLM ticker extraction failed: {exc}")
        return []


def fetch_comparison_stock_card(repository: Any, ticker: str) -> str:
    """Fetch quote/info/ownership for one comparison ticker and render an HTML summary card."""
    try:
        quote_result = repository.get_quote(ticker)
        if quote_result.get('status') != 'ok':
            return ''
        quote_data = quote_result.get('data', {})
        info = repository.get_stock_info(ticker)

        pe_ratio = info.get('trailingPE', info.get('forwardPE', 'N/A'))
        market_cap = info.get('marketCap', 'N/A')
        if market_cap != 'N/A':
            market_cap = f"${market_cap / 1e9:.2f}B" if market_cap >= 1e9 else f"${market_cap / 1e6:.2f}M"

        dividend_yield = info.get('dividendYield', 'N/A')
        if dividend_yield != 'N/A':
            dividend_yield = f"{dividend_yield * 100:.2f}%"

        eps = info.get('trailingEps', 'N/A')
        revenue = info.get('totalRevenue', 'N/A')
        if revenue != 'N/A':
            revenue = f"${revenue / 1e9:.2f}B" if revenue >= 1e9 else f"${revenue / 1e6:.2f}M"

        profit_margin = info.get('profitMargins', 'N/A')
        if profit_margin != 'N/A':
            profit_margin = f"{profit_margin * 100:.2f}%"

        pe_display = (
            f"<b style='font-size:1.1em;color:#2563eb;'>{pe_ratio:.2f}</b>"
            if isinstance(pe_ratio, (int, float)) else pe_ratio
        )

        try:
            ownership = repository.get_ownership_breakdown(ticker)
            if ownership and 'institutional' in ownership:
                inst = ownership.get('institutional', 'N/A')
                retail = ownership.get('retail', 'N/A')
                insider = ownership.get('insider', 'N/A')
                ownership_str = f"Institutional: {inst} | Retail: {retail} | Insider: {insider}"
            else:
                ownership_str = "N/A"
        except Exception:
            ownership_str = "N/A"

        return f"""
<div style="margin:15px 0;padding:15px;background:#f0f9ff;border-left:4px solid #3b82f6;border-radius:6px;box-shadow:0 2px 4px rgba(0,0,0,0.1);">
    <div style="font-size:1.1em;margin-bottom:10px;"><b>{info.get('longName', ticker)} ({ticker})</b></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div><b>Current Price:</b> ${quote_data.get('price', 'N/A')} {quote_data.get('currency', '')}</div>
        <div><b>P/E Ratio:</b> {pe_display}</div>
        <div><b>Market Cap:</b> {market_cap}</div>
        <div><b>EPS:</b> {eps if eps != 'N/A' else 'N/A'}</div>
        <div><b>Revenue:</b> {revenue}</div>
        <div><b>Profit Margin:</b> {profit_margin}</div>
        <div><b>Dividend Yield:</b> {dividend_yield}</div>
        <div style="grid-column: span 2;"><b>Ownership Breakdown:</b> {ownership_str}</div>
    </div>
</div>
"""
    except Exception as exc:
        print(f"Error fetching comparison data for {ticker}: {exc}")
        return ''


def detect_horizon_from_message(msg: str) -> str:
    """Detect time horizon from message."""
    msg = msg.lower()
    if 'short' in msg or '1 week' in msg or 'week' in msg:
        return 'short'
    if 'medium' in msg or '3 month' in msg or '3 months' in msg:
        return 'medium'
    if 'long' in msg or '6 month' in msg or '12 month' in msg:
        return 'long'
    return 'short'


def extract_label_for_horizon(ctx: str, horizon: str) -> Optional[str]:
    """Extract recommendation label for given time horizon."""
    patterns = {
        'short': r"<b>Short-term.*?:\s*([^<]+)</b>",
        'medium': r"<b>Medium-term.*?:\s*([^<]+)</b>",
        'long': r"<b>Long-term.*?:\s*([^<]+)</b>",
    }
    pat = patterns.get(horizon)
    if not pat:
        return None
    m = re.search(pat, ctx, re.IGNORECASE)
    return m.group(1).strip().upper() if m else None


def check_contradictions(user_message: str, context: str) -> Optional[str]:
    """Check if user is asking about a contradictory recommendation."""
    try:
        requested_horizon = detect_horizon_from_message(user_message)
        stored_label = extract_label_for_horizon(context, requested_horizon)

        if stored_label:
            wants_sell = bool(re.search(
                r"\bwhy\b.*\bsell\b|\bwhy is it a sell\b|\bwhy\s+sell\b|\bwhy.*\b(so )?sell\b",
                user_message,
                re.IGNORECASE,
            ))
            wants_buy = bool(re.search(
                r"\bwhy\b.*\bbuy\b|\bwhy is it a buy\b|\bwhy\s+buy\b|\bwhy.*\b(so )?buy\b",
                user_message,
                re.IGNORECASE,
            ))

            if wants_sell and 'SELL' not in stored_label:
                return (
                    f"The previous analysis rated the {requested_horizon} horizon as '<b>{stored_label}</b>'. "
                    f"I can't explain it as a 'sell' because the stored recommendation is {stored_label}. "
                    f"Would you like me to re-evaluate the stock for the {requested_horizon} horizon?"
                )

            if wants_buy and ('BUY' not in stored_label and 'STRONG BUY' not in stored_label):
                return (
                    f"The previous analysis rated the {requested_horizon} horizon as '<b>{stored_label}</b>'. "
                    f"I can't explain it as a 'buy' because the stored recommendation is {stored_label}. "
                    f"Would you like me to re-evaluate the stock for the {requested_horizon} horizon?"
                )
    except Exception:
        pass

    return None


def fetch_comparison_cards_parallel(repository: Any, tickers: List[str]) -> str:
    """Fetch comparison stock cards in parallel and concatenate HTML snippets."""
    if not tickers:
        return ''
    with ThreadPoolExecutor(max_workers=min(len(tickers), 4)) as pool:
        futures = {pool.submit(fetch_comparison_stock_card, repository, t): t for t in tickers}
        parts = []
        for future in futures:
            try:
                html = future.result(timeout=15)
                if html:
                    parts.append(html)
            except Exception as exc:
                print(f"Comparison fetch timed out for {futures[future]}: {exc}")
    return ''.join(parts)
