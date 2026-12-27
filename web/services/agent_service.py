"""Agent Service
Prompt-based agentic loop — compatible with models that don't support native
Ollama function-calling (gemma3, llama3, etc.).

The LLM is instructed to emit a special JSON block when it wants a tool:

    <tool_call>{"name": "resolve_ticker", "args": {"company_name": "apple"}}</tool_call>

The loop parses this, executes the tool, injects the result, and repeats.
A plain-text response (no <tool_call>) terminates the loop.

Response shape returned to the route:
  {
    "tool_updates": ["🔍 Resolving ticker...", "📊 Running analysis..."],
    "reply": "Final answer text",
    "analysis_html": "<div ...>...</div>"   # only set after run_full_analysis
  }
"""
from __future__ import annotations
import ast
import html
import json
import logging
import re
from typing import Any, Dict, List

from services.llm_service import LLMService
from services.agent_prompts import build_chat_prompt, is_transient_error_reply, load_system_prompt
from services.agent_tools import ToolExecutor
from services.tool_schemas import TOOL_SCHEMAS
from services.formatting_service import FormattingService
from src.tools.web_search import normalize_result_url

MAX_TOOL_ITERATIONS = 5
_SYSTEM_PROMPT = load_system_prompt(TOOL_SCHEMAS)
logger = logging.getLogger(__name__)
_TOOL_CALL_RE = re.compile(r"<tool_call>(.*?)</tool_call>", re.DOTALL)
_THOUGHT_BLOCK_PATTERNS = (
    re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL),
    re.compile(r"<\|thought\|>.*?<\|/thought\|>", re.IGNORECASE | re.DOTALL),
    re.compile(r"<\|thought>.*?<thought\|>", re.IGNORECASE | re.DOTALL),
)
_JSON_STRING_OR_UNQUOTED_KEY_RE = re.compile(
    r'("(?:\\.|[^"\\])*")|(?<=[{,\s])([A-Za-z_][A-Za-z0-9_]*)\s*:'
)
_JSON_STRING_OR_TRAILING_COMMA_RE = re.compile(
    r'("(?:\\.|[^"\\])*")|,\s*([}\]])'
)


def _strip_thought_blocks(text: str) -> str:
    """Remove model reasoning/thought tags so they never leak or break tool parsing."""
    cleaned = text or ""
    for pattern in _THOUGHT_BLOCK_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return cleaned.strip()


def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas before } or ] without altering double-quoted string contents."""
    return _JSON_STRING_OR_TRAILING_COMMA_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else m.group(2),
        text,
    )


def _quote_unquoted_keys(text: str) -> str:
    """Quote unquoted object keys without altering double-quoted string contents."""
    return _JSON_STRING_OR_UNQUOTED_KEY_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else f'"{m.group(2)}":',
        text,
    )


def _normalize_tool_call_dict(data: Any) -> Dict[str, Any] | None:
    """Validate and normalize a parsed tool-call mapping (supporting 'arguments' alias)."""
    if not isinstance(data, dict):
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    if "args" in data:
        raw_args = data.get("args")
    elif "arguments" in data:
        raw_args = data.get("arguments")
    else:
        raw_args = {}
    if raw_args is None:
        args: Any = {}
    elif isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except Exception:
            return None
    else:
        args = raw_args
    if not isinstance(args, dict):
        return None
    return {"name": name.strip(), "args": args}
_COMPARISON_SIGNAL_RE = re.compile(
    r'\b(compare|vs\.?|versus|against|better than|worse than|compared to|between|'
    r'should i buy|which is better|which one|or)\b',
    re.IGNORECASE,
)

# Words that are never ticker symbols
_SKIP_WORDS = {
    'a', 'an', 'the', 'is', 'it', 'to', 'do', 'me', 'my', 'of', 'in', 'at', 'i',
    'be', 'or', 'and', 'for', 'on', 'if', 'as', 'by', 'up', 'so', 'us', 'we',
    'buy', 'sell', 'hold', 'good', 'bad', 'what', 'how', 'why', 'when', 'who',
    'this', 'that', 'are', 'was', 'has', 'had', 'not', 'can', 'now', 'its',
    'any', 'all', 'out', 'get', 'use', 'run', 'new', 'old', 'long', 'term',
    'stock', 'share', 'price', 'about', 'with', 'from', 'into', 'than', 'more',
    'yes', 'y', 'yeah', 'yep', 'sure', 'ok', 'okay', 'please', 'full', 'analysis',
    # Common question/sentence words that could be mistaken for tickers
    'next', 'last', 'first', 'show', 'will', 'tell', 'give', 'does', 'then',
    'even', 'just', 'also', 'date', 'time', 'soon', 'they', 'them', 'their',
    'have', 'been', 'were', 'said', 'each', 'much', 'very', 'over', 'some',
    'down', 'only', 'most', 'after', 'where', 'there', 'going', 'would', 'could',
    'should', 'might', 'which', 'while', 'since', 'until', 'below', 'above',
    'between', 'before', 'during', 'recent', 'latest', 'current',
    'quarter', 'report', 'look', 'like', 'mean', 'know', 'think', 'want',
    'earn', 'earnings', 'revenue', 'profit', 'loss', 'market', 'trade', 'day',
    'high', 'low', 'open', 'close', 'volume', 'news', 'update', 'trend', 'analysis',
    'index', 'month', 'months', 'week', 'weeks', 'year', 'years', 'today', 'chart',
    'inc', 'corp', 'llc', 'ltd', 'plc', 'right', 'worth',
}
_TICKER_NOISE = {
    'P', 'E', 'PE', 'EPS', 'RSI', 'MACD', 'ADX', 'MFI', 'SMA', 'EMA', 'BB',
    'ATR', 'OBV', 'ROI', 'ROE', 'ROA', 'PCT', 'USD', 'N/A', 'PEG', 'IPO',
}
_TICKER_TOKEN_RE = re.compile(
    r'(?<![A-Za-z0-9_^])(\^[A-Za-z0-9]{1,8}(?:\.[A-Za-z0-9]{1,2})?|[A-Za-z]{2,6})(?![A-Za-z0-9_])'
)

_OUT_OF_SCOPE_REPLY = (
    "I’m focused on stocks, companies, and market topics, so I can’t help with that request."
    "<br><br>"
    'Try asking about a stock or company instead — for example: '
    '<strong>"What does MXL do?"</strong> or <strong>"Analyze NVDA"</strong>.'
)


def _format_empty_result_reply(subject: str = "") -> str:
    clean = (subject or "").strip()
    if clean:
        safe_subject = html.escape(clean)
        return (
            f"I couldn’t find reliable market or company information for <strong>{safe_subject}</strong>, "
            "even after checking market data and the web.<br><br>"
            "Double-check the ticker symbol or try the full company name, and I’ll look it up right away."
        )
    return (
        "I couldn’t find enough reliable market or company information to answer that right now, "
        "even after checking market data and the web.<br><br>"
        "Try including the exact ticker symbol or full company name and ask again."
    )


_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|yo|sup|greetings|good\s+(?:morning|afternoon|evening)|"
    r"thanks?(?:\s+you)?|thank\s+you(?:\s+(?:so|very)\s+much)?|thx|bye|goodbye|see\s+ya|cheers)"
    r"(?:\s+tickertalk|\s+there|\s+again)?\s*[!?.]*\s*$",
    re.IGNORECASE,
)
_MARKET_SCOPE_RE = re.compile(
    r"\b(stock|stocks|ticker|tickers|share|shares|equity|equities|company|companies|corp|corporation|"
    r"etf|etfs|index|indices|nasdaq|nyse|s&p|sp500|dow|russell|ftse|nikkei|vix|"
    r"invest|investing|investment|portfolio|trade|trading|trader|market|markets|"
    r"earnings|revenue|profit|profits|margin|margins|eps|pe|p/e|peg|ebitda|valuation|"
    r"dividend|dividends|yield|market cap|cash flow|balance sheet|sec|10-k|10-q|ipo|"
    r"buy|sell|hold|bullish|bearish|short interest|options|calls|puts|hedge|"
    r"rsi|macd|vwap|sma|ema|adx|atr|mfi|obv|bollinger|moving average|price target|"
    r"analyst|analysts|rating|ratings|guidance|merger|acquisition|m&a|split|buyback|"
    r"fed|federal reserve|inflation|cpi|interest rate|interest rates|treasury|bond|bonds|"
    r"sector|semiconductor|biotech|fintech|reit|crypto|bitcoin|quarter|q[1-4]|fy\d{2,4})\b",
    re.IGNORECASE,
)
_OUT_OF_SCOPE_TOPIC_RE = re.compile(
    r"\b("
    r"recipe|recipes|cook|cooking|bake|baking|ingredient|ingredients|pasta|lasagna|"
    r"pancake|pancakes|omelette|smoothie|dinner ideas|meal prep|"
    r"weather|forecast|temperature|rain tomorrow|raining|snowing|humidity|uv index|"
    r"nba|nfl|mlb|nhl|fifa|world cup|super bowl|premier league|champions league|"
    r"football game|basketball game|baseball game|soccer match|cricket match|"
    r"who won the game|game score|box score|playoff standings|"
    r"python|javascript|typescript|c\+\+|golang|sql query|regex|"
    r"html|css|react component|quicksort|mergesort|bubble sort|binary search|"
    r"sort function|sorting algorithm|debug this|fix this code|write a script|"
    r"write code|coding problem|leetcode|kubernetes|git rebase|"
    r"itinerary|flight to|flights to|cheap flights|hotel in|hotels in|"
    r"vacation|packing list|things to do in|best restaurants in|"
    r"tell me a joke|tell a joke|write a poem|write a story|haiku|limerick|riddle|"
    r"bedtime story|rap song|lyrics|crossword|sudoku|horoscope|astrology|"
    r"capital of|who invented|tallest mountain|how many planets|solve for x|"
    r"homework|essay about|translate to|translate into|"
    r"medical advice|symptoms of|dosage|prescription|workout routine|lose weight|"
    r"legal advice|sue someone|dating advice|pickup line|relationship advice"
    r")\b",
    re.IGNORECASE,
)
_LOOKUP_PATTERNS = (
    re.compile(r"^\s*what\s+does\s+(.+?)\s+do\s*[?.!]*\s*$", re.IGNORECASE),
    re.compile(r"^\s*what(?:'s|’s|\s+is)\s+(.+?)\s*[?.!]*\s*$", re.IGNORECASE),
    re.compile(r"^\s*who(?:'s|’s|\s+is)\s+(.+?)\s*[?.!]*\s*$", re.IGNORECASE),
    re.compile(r"^\s*(?:please\s+)?tell\s+me\s+(?:more\s+)?about\s+(.+?)\s*[?.!]*\s*$", re.IGNORECASE),
)
_GENERIC_LOOKUP_REFS = {
    "it", "this", "that", "they", "them", "this stock", "this company",
    "the stock", "the company", "this ticker", "the ticker", "the business",
    "its", "their",
}
_FINANCIAL_CONCEPT_SUBJECTS = {
    "rsi", "macd", "pe", "p/e", "pe ratio", "p/e ratio", "eps", "vwap",
    "sma", "ema", "adx", "atr", "mfi", "obv", "peg", "peg ratio", "ipo",
    "etf", "etfs", "bollinger", "bollinger bands", "market cap", "dividend",
    "dividends", "dividend yield", "short interest", "moving average",
    "price to earnings", "price-to-earnings", "free cash flow", "ebitda",
    "beta", "alpha", "volatility", "volume", "yield", "options", "calls",
    "puts", "stock", "stocks", "share", "shares", "bond", "bonds",
    "earnings", "revenue", "profit", "margin", "margins", "valuation",
    "price", "news", "ceo", "cfo", "outlook", "thesis", "trend",
    "short term", "medium term", "long term", "short-term", "medium-term",
    "long-term", "support", "resistance", "stochastic", "histogram",
    "crossover", "golden cross", "death cross", "bear market", "bull market",
    "inflation", "interest rate", "interest rates", "fed", "gdp",
}
_FINANCIAL_CONCEPT_QUESTION_RE = re.compile(
    r"^\s*(?:what(?:'s|’s|\s+is)|explain)\s+(?:a\s+|an\s+)?(.+?)\s*[?.!]*$",
    re.IGNORECASE,
)
_SEARCH_PUNT_PATTERNS = (
    re.compile(
        r"\b(?:would\s+you\s+like|do\s+you\s+want|want)\s+me\s+to\s+"
        r"(?:do\s+that|perform\s+a\s+web\s+search|run\s+a\s+web\s+search|"
        r"do\s+a\s+web\s+search|search\s+the\s+web|search\s+online|"
        r"check\s+the\s+web|look\s+(?:it|that|this|them)\s+up)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bi\s+can\s+(?:perform|run|do|try)\s+a\s+web\s+search\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bshall\s+i\s+(?:perform\s+a\s+|run\s+a\s+|do\s+a\s+)?(?:web\s+search|search\s+the\s+web)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:couldn['’]?t|could\s+not|don['’]?t|do\s+not|unable\s+to)\s+"
        r"(?:find|have|retrieve|get)\s+(?:enough\s+|sufficient\s+|any\s+)?"
        r"(?:information|details|data).{0,160}\b(?:web\s+search|search\s+the\s+web|search)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\blet\s+me\s+know\s+if\s+you(?:'d|’d|\s+would)?\s+like\s+me\s+to\s+"
        r"(?:search|perform\s+a\s+web\s+search|look\s+(?:it|that)\s+up)\b",
        re.IGNORECASE,
    ),
)
_BUSINESS_EVIDENCE_RE = re.compile(
    r"\b(inc\.?|corp\.?|corporation|company|limited|ltd\.?|llc|plc|holdings|group|"
    r"stock|ticker|nasdaq|nyse|shares|semiconductor|software|technology|financial|"
    r"fintech|healthcare|biotech|energy|retail|manufacturer|provider|platform|"
    r"revenue|market cap|headquartered|founded|products|services|solutions|ceo|"
    r"etf|index|exchange|publicly traded|investor|investors|earnings)\b",
    re.IGNORECASE,
)

# Indicators whose names in a question should trigger live tech-data injection
_INDICATOR_RE = re.compile(
    r'\b(macd|rsi|adx|peg|bollinger|stochastic|stoch|sma|ema|obv|mfi|atr|moving average|'
    r'golden cross|death cross|crossover|histogram|divergence|overbought|oversold|'
    r'momentum|trend strength|signal line|support|resistance|relative strength|'
    r'invalidation|technical setup|pullback)\b',
    re.IGNORECASE,
)
_HORIZON_DETAIL_RE = re.compile(
    r'\b((short|medium|long)[-\s]?term|next few months|next quarter|6[-\s]?12 months|'
    r'long[-\s]?run|outlook|thesis|deeper|more details|expand|walk me through|go over|explain more)\b',
    re.IGNORECASE,
)
_DIRECT_ANALYSIS_RE = re.compile(
    r"\s*(?:please\s+)?(?:run\s+(?:a\s+|an\s+)?)?(?:full\s+)?"
    r"(?:analy[sz]e|analysis\s+(?:of|for)|"
    r"give\s+me\s+(?:a\s+|an\s+)?(?:full\s+)?(?:analysis|report)\s+(?:of|for|on))"
    r"\s+(.+?)\s*[?.!]*\s*",
    re.IGNORECASE,
)
_DIRECT_ANALYSIS_PREFIXED_RE = re.compile(
    r"\s*(?:please\s+)?give\s+me\s+(?:a|an)\s+(?:full\s+)?"
    r"(.+?)\s+(?:full\s+)?(?:analysis|report)\s*[?.!]*\s*",
    re.IGNORECASE,
)
_DIRECT_ANALYSIS_PRONOUNS = {
    "it", "this", "that", "this stock", "the stock", "this company", "the company",
}
_DIRECT_ANALYSIS_NON_TARGETS = {
    "a", "an", "the", "stock", "shares", "company", "quick", "detailed", "full", "brief",
}


class AgentService:
    """Orchestrates the prompt-based agentic loop."""

    def __init__(
        self,
        llm_service: LLMService,
        tool_executor: ToolExecutor,
        formatting_service: FormattingService,
    ):
        self.llm = llm_service
        self.executor = tool_executor
        self.formatter = formatting_service

    def run(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        model_key: str = "gemma3",
        last_analyzed_ticker: str = "",
    ) -> Dict[str, Any]:
        initial_context_ticker = (last_analyzed_ticker or "").upper().strip()
        current_context_ticker = initial_context_ticker
        turn_active_ticker: str = ""

        if self._is_clearly_out_of_scope(user_message, current_context_ticker):
            return {
                "tool_updates": [],
                "reply": _OUT_OF_SCOPE_REPLY,
                "analysis_html": "",
                "last_analyzed_ticker": current_context_ticker,
            }

        doing_match = re.fullmatch(
            r"\s*how\s+is\s+(.+?)\s+doing\s*[?.!]*\s*", user_message, re.IGNORECASE
        )
        if doing_match and doing_match.group(1).lower() not in {"it", "this", "that"}:
            return self._run_named_analysis(doing_match.group(1), current_context_ticker)

        # Explicit comparison requests are easier to answer deterministically than
        # through the single-stock tool loop, so handle them up front.
        if self._looks_like_comparison_request(user_message):
            forced = self._force_stock_comparison(
                user_message,
                conversation_history,
                preferred_ticker=current_context_ticker,
            )
            if forced:
                return forced

        direct_target = self._extract_direct_analysis_target(user_message)
        if direct_target:
            return self._run_named_analysis(direct_target, current_context_ticker)

        # Inject a hint listing the exact tokens the user typed so the LLM
        # can't mangle ticker symbols like CMCSA → CMSA.
        # Also pins the context ticker when the message has no explicit ticker.
        ticker_hint = self._build_ticker_hint(user_message, context_ticker=current_context_ticker)
        prompt = build_chat_prompt(
            system_prompt=_SYSTEM_PROMPT,
            user_message=user_message,
            conversation_history=conversation_history,
            ticker_hint=ticker_hint,
        )
        tool_updates: List[str] = []
        analysis_html: str = ""
        tool_context: List[str] = []
        citations: List[Dict[str, str]] = []
        turn_state: Dict[str, Any] = {
            "resolved_attempted": False,
            "resolved_ticker": "",
            "resolved_company_name": "",
            "resolved_result_str": "",
            "snapshot_attempted": False,
            "snapshot_data": None,
            "snapshot_result_str": "",
            "web_search_attempted": False,
            "web_search_results": [],
            "web_search_result_str": "",
            "lookup_prefetched": False,
            "lookup_subject": "",
        }

        # Pre-fetch company lookup data in Python so lookups finish in 1 LLM call
        # (or 0 LLM calls for empty/out-of-scope results) instead of 3-4 round-trips.
        prefetch_lookup_subject = self._extract_lookup_subject(user_message)
        if (
            prefetch_lookup_subject
            and not self._looks_like_full_analysis_request(user_message)
            and not self._looks_like_comparison_request(user_message)
            and not self._looks_like_horizon_detail_question(user_message)
            and not self._looks_like_indicator_question(user_message)
        ):
            early_response, current_context_ticker = self._prefetch_company_lookup(
                user_message=user_message,
                lookup_subject=prefetch_lookup_subject,
                initial_context_ticker=initial_context_ticker,
                current_context_ticker=current_context_ticker,
                tool_updates=tool_updates,
                tool_context=tool_context,
                citations=citations,
                turn_state=turn_state,
            )
            if early_response is not None:
                return early_response
            if turn_state.get("resolved_ticker"):
                turn_active_ticker = turn_state["resolved_ticker"]

        # Pre-seed with live indicator data when the question targets a specific
        # technical concept so the LLM answers with real numbers, not a textbook recap.
        is_general_concept = self._is_general_financial_concept_question(user_message)
        if current_context_ticker and self._looks_like_horizon_detail_question(user_message):
            horizon_ctx = self._build_horizon_detail_context(user_message, current_context_ticker)
            if horizon_ctx:
                tool_context.append(horizon_ctx)
                if not is_general_concept:
                    turn_active_ticker = current_context_ticker

        if current_context_ticker and self._looks_like_indicator_question(user_message):
            indicator_ctx = self._build_indicator_context(user_message, current_context_ticker)
            if indicator_ctx:
                tool_context.append(indicator_ctx)
                if not is_general_concept:
                    turn_active_ticker = current_context_ticker

        for iteration in range(MAX_TOOL_ITERATIONS):
            full_prompt = prompt
            if tool_context:
                full_prompt += "\n" + "\n".join(tool_context) + "\n[Assistant]"

            raw = self.llm.generate_raw(full_prompt, model_key)
            raw = _strip_thought_blocks(raw)
            # Normalise markdown code-fence tool calls (```tool_call ... ```)
            # and native Gemma 4 tool call tags (<|call>call:...<call|>) into <tool_call>.
            raw = re.sub(r"```tool_call\s*(.*?)\s*```", r"<tool_call>\1</tool_call>", raw, flags=re.DOTALL)
            raw = re.sub(r"<\|call>\s*(.*?)\s*<call\|>", r"<tool_call>\1</tool_call>", raw, flags=re.DOTALL)
            print(f"[Agent iter={iteration}] response: {raw[:300]!r}")

            match = _TOOL_CALL_RE.search(raw)
            plain_call = self._parse_plain_tool_call(raw) if not match else None

            if not match and not plain_call:
                reply = _TOOL_CALL_RE.sub("", raw).strip()
                # Guardrail: if the model skipped tools for an analysis request,
                # force the rich analysis flow so UI cards (chart + heatmap) render.
                if not analysis_html and (
                    self._looks_like_full_analysis_request(user_message)
                    or self._looks_like_symbol_only_request(user_message)
                ):
                    forced = self._force_full_analysis(
                        user_message,
                        conversation_history,
                        preferred_ticker=current_context_ticker,
                    )
                    if forced:
                        tool_updates.extend(forced.get("tool_updates", []))
                        analysis_html = forced.get("analysis_html", "")
                        current_context_ticker = (
                            forced.get("last_analyzed_ticker", "") or current_context_ticker
                        )
                        if forced.get("reply"):
                            reply = forced["reply"]
                if not analysis_html:
                    parsed = self._parse_json_analysis_reply(reply)
                    if parsed:
                        rendered = self.formatter.ensure_analysis_markup(
                            parsed,
                            parsed.get("ticker", ""),
                            parsed.get("analysis_html", ""),
                        )
                        if rendered:
                            tool_updates.append("📊 Rendering analysis card...")
                            analysis_html = rendered
                            parsed_ticker = (parsed.get("ticker") or "").upper().strip()
                            if parsed_ticker:
                                current_context_ticker = parsed_ticker
                            reply = (
                                f"I ran a full analysis for {parsed.get('ticker', '')}. "
                                "See the detailed recommendation card below."
                            )
                canned_reply = False
                if not analysis_html and self._looks_like_search_punt(reply):
                    reply, current_context_ticker, canned_reply = self._recover_from_search_punt(
                        user_message=user_message,
                        initial_context_ticker=initial_context_ticker,
                        current_context_ticker=current_context_ticker,
                        model_key=model_key,
                        tool_updates=tool_updates,
                        citations=citations,
                        turn_state=turn_state,
                    )
                    if turn_state.get("resolved_ticker"):
                        turn_active_ticker = turn_state["resolved_ticker"]
                if not analysis_html and not canned_reply:
                    reply = self._rewrite_generic_followup(
                        reply,
                        user_message,
                        conversation_history,
                        preferred_ticker=current_context_ticker,
                    )
                if not canned_reply and self._looks_like_deal_news_query(user_message) and not citations:
                    fallback_citations = self._fetch_fallback_web_citations(
                        user_message,
                        conversation_history,
                        preferred_ticker=current_context_ticker,
                    )
                    if fallback_citations:
                        citations.extend(fallback_citations)
                        tool_updates.append("🌐 Added source links...")
                if not canned_reply:
                    reply = self._compact_reply_text(reply, has_analysis_html=bool(analysis_html))
                reply = self.formatter.append_citations_html(reply, citations)
                analyze_ticker = self._select_analyze_ticker(
                    user_message=user_message,
                    reply=reply,
                    analysis_html=analysis_html,
                    canned_reply=canned_reply,
                    active_ticker=turn_active_ticker,
                )
                response_dict: Dict[str, Any] = {
                    "tool_updates": tool_updates,
                    "reply": reply,
                    "analysis_html": analysis_html,
                    "last_analyzed_ticker": current_context_ticker,
                }
                if analyze_ticker:
                    response_dict["analyze_ticker"] = analyze_ticker
                return response_dict

            if match:
                json_str = match.group(1).strip()
                call = self._parse_tool_call_payload(json_str)
                if call is None:
                    print(f"[Agent] Bad tool call JSON: {json_str!r}")
                    reply = _TOOL_CALL_RE.sub("", raw).strip() or "I ran into an issue. Please rephrase."
                    reply = self._compact_reply_text(reply, has_analysis_html=bool(analysis_html))
                    return {
                        "tool_updates": tool_updates,
                        "reply": reply,
                        "analysis_html": analysis_html,
                        "last_analyzed_ticker": current_context_ticker,
                    }
            else:
                call = plain_call

            tool_name = call.get("name", "")
            args = call.get("args", {})
            lookup_subject = self._extract_lookup_subject(user_message)
            has_explicit_ticker_tokens = self._has_explicit_ticker_tokens(user_message)

            is_horizon_followup = bool(
                current_context_ticker and self._looks_like_horizon_detail_question(user_message)
            )

            if (
                tool_name == "resolve_ticker"
                and current_context_ticker
                and not has_explicit_ticker_tokens
                and not lookup_subject
            ):
                turn_active_ticker = current_context_ticker
                tool_updates.append(f"🔎 Using previous ticker {current_context_ticker}...")
                tool_context.append(
                    f"[Tool result for resolve_ticker]\n"
                    f"{{\"ticker\": \"{current_context_ticker}\", \"company_name\": \"{current_context_ticker}\"}}\n"
                )
                continue

            if is_horizon_followup and tool_name == "resolve_ticker":
                turn_active_ticker = current_context_ticker
                tool_updates.append(f"🔎 Using previous ticker {current_context_ticker}...")
                tool_context.append(
                    f"[Tool result for resolve_ticker]\n"
                    f"{{\"ticker\": \"{current_context_ticker}\", \"company_name\": \"{current_context_ticker}\"}}\n"
                )
                continue

            if is_horizon_followup and tool_name == "run_full_analysis":
                tool_updates.append("🧭 Reusing prior full-analysis context...")
                tool_context.append(
                    "[Tool result for run_full_analysis]\n"
                    "{\"info\": \"Skipped because the user asked for a deeper explanation of the existing horizon outlook. Reuse the prior analysis context instead of rerunning the full card.\"}\n"
                )
                continue

            explicit_ticker = self._extract_explicit_ticker(user_message)
            if explicit_ticker:
                if tool_name == "resolve_ticker":
                    args = {**args, "company_name": explicit_ticker}
                elif tool_name == "run_full_analysis":
                    args = {**args, "ticker": explicit_ticker}
                elif (
                    explicit_ticker.startswith("^")
                    and tool_name in (
                        "get_stock_snapshot",
                        "get_technical_setup",
                        "get_price_history",
                        "get_news",
                        "get_earnings",
                    )
                ):
                    args = {**args, "ticker": explicit_ticker}
            if current_context_ticker.startswith("^") and tool_name in (
                "get_stock_snapshot",
                "get_technical_setup",
                "get_price_history",
                "get_news",
                "get_earnings",
                "run_full_analysis",
            ):
                if (args.get("ticker") or "").upper().strip() == current_context_ticker[1:]:
                    args = {**args, "ticker": current_context_ticker}

            # Safety net: if the LLM mangled the ticker in resolve_ticker,
            # replace it with the best matching token from the original message.
            if tool_name == "resolve_ticker":
                args = self._correct_ticker_arg(args, user_message)

            # Cached tool-call guards: avoid re-executing tools already pre-fetched
            # or completed for the same subject/ticker earlier in this turn.
            if (
                tool_name == "resolve_ticker"
                and turn_state.get("resolved_attempted")
                and turn_state.get("resolved_result_str")
            ):
                req_name = (args.get("company_name") or "").strip().lower()
                known_names = {
                    val.strip().lower()
                    for val in (
                        lookup_subject,
                        turn_state.get("lookup_subject") or "",
                        turn_state.get("resolved_ticker") or "",
                        turn_state.get("resolved_company_name") or "",
                    )
                    if isinstance(val, str) and val.strip()
                }
                if not req_name or req_name in known_names:
                    tool_context.append(
                        f"[Tool result for resolve_ticker]\n{turn_state['resolved_result_str']}\n"
                    )
                    continue

            if (
                tool_name == "get_stock_snapshot"
                and turn_state.get("snapshot_attempted")
                and turn_state.get("snapshot_result_str")
            ):
                req_ticker = (args.get("ticker") or "").upper().strip()
                resolved_ticker = (turn_state.get("resolved_ticker") or "").upper().strip()
                if resolved_ticker and (not req_ticker or req_ticker == resolved_ticker):
                    tool_context.append(
                        f"[Tool result for get_stock_snapshot]\n{turn_state['snapshot_result_str']}\n"
                    )
                    continue

            if (
                tool_name == "web_search"
                and turn_state.get("lookup_prefetched")
                and turn_state.get("web_search_attempted")
                and turn_state.get("web_search_result_str")
            ):
                tool_context.append(
                    f"[Tool result for web_search]\n{turn_state['web_search_result_str']}\n"
                )
                continue

            print(f"[Agent] Calling tool: {tool_name}({args})")
            if tool_name == "run_full_analysis" and not self._looks_like_full_analysis_request(user_message):
                result_str = json.dumps({
                    "error": (
                        "run_full_analysis is reserved for explicit recommendation requests. "
                        "Use get_stock_snapshot, get_news, or web_search for general questions."
                    )
                })
                label = "⚠️ Skipping full analysis for general question..."
            else:
                result_str, label = self.executor.execute(tool_name, args)
            tool_updates.append(label)
            citations.extend(self._extract_citations(tool_name, result_str))

            if tool_name in (
                "resolve_ticker",
                "get_stock_snapshot",
                "get_technical_setup",
                "web_search",
                "get_news",
                "get_price_history",
                "get_earnings",
            ):
                try:
                    tool_data = json.loads(result_str)
                except Exception:
                    tool_data = None
                if tool_name == "resolve_ticker":
                    turn_state["resolved_attempted"] = True
                    turn_state["resolved_result_str"] = result_str
                    if (
                        isinstance(tool_data, dict)
                        and not tool_data.get("error")
                        and isinstance(tool_data.get("ticker"), str)
                        and tool_data["ticker"].strip()
                    ):
                        resolved = tool_data["ticker"].upper().strip()
                        current_context_ticker = resolved
                        turn_active_ticker = resolved
                        turn_state["resolved_ticker"] = resolved
                        turn_state["resolved_company_name"] = (
                            tool_data.get("company_name") or ""
                        ).strip()
                        if (
                            self._looks_like_full_analysis_request(user_message)
                            and not is_horizon_followup
                            and not analysis_html
                        ):
                            chain_str, chain_label = self.executor.execute(
                                "run_full_analysis", {"ticker": resolved}
                            )
                            tool_updates.append(chain_label)
                            try:
                                chain_data = json.loads(chain_str)
                            except Exception:
                                chain_data = None
                            if (
                                isinstance(chain_data, dict)
                                and not chain_data.get("error")
                            ):
                                chain_ticker = (
                                    (chain_data.get("ticker") or resolved).upper().strip()
                                )
                                current_context_ticker = chain_ticker
                                analysis_html = self.formatter.ensure_analysis_markup(
                                    chain_data,
                                    chain_ticker,
                                    chain_data.get("analysis_html", ""),
                                )
                                if analysis_html:
                                    reply = (
                                        f"I ran a full analysis for {current_context_ticker}. "
                                        "See the detailed recommendation card below."
                                    )
                                    reply = self.formatter.append_citations_html(reply, citations)
                                    return {
                                        "tool_updates": tool_updates,
                                        "reply": reply,
                                        "analysis_html": analysis_html,
                                        "last_analyzed_ticker": current_context_ticker,
                                    }
                elif tool_name == "get_stock_snapshot":
                    turn_state["snapshot_attempted"] = True
                    turn_state["snapshot_result_str"] = result_str
                    if isinstance(tool_data, dict) and not tool_data.get("error"):
                        turn_state["snapshot_data"] = tool_data
                        if isinstance(tool_data.get("ticker"), str) and tool_data["ticker"].strip():
                            resolved = tool_data["ticker"].upper().strip()
                            current_context_ticker = resolved
                            turn_active_ticker = resolved
                            if not turn_state["resolved_ticker"]:
                                turn_state["resolved_ticker"] = resolved
                        if isinstance(tool_data.get("company_name"), str) and tool_data["company_name"].strip():
                            turn_state["resolved_company_name"] = tool_data["company_name"].strip()
                elif tool_name == "web_search":
                    turn_state["web_search_attempted"] = True
                    turn_state["web_search_result_str"] = result_str
                    if isinstance(tool_data, dict) and isinstance(tool_data.get("results"), list):
                        turn_state["web_search_results"] = [
                            item for item in tool_data["results"]
                            if isinstance(item, dict) and (item.get("title") or item.get("snippet"))
                        ]
                elif tool_name in ("get_news", "get_price_history", "get_earnings", "get_technical_setup"):
                    if isinstance(tool_data, dict) and not tool_data.get("error"):
                        raw_tool_ticker = tool_data.get("ticker") or tool_data.get("symbol") or args.get("ticker") or ""
                        if isinstance(raw_tool_ticker, str) and raw_tool_ticker.strip():
                            turn_active_ticker = raw_tool_ticker.upper().strip()

            if tool_name == "get_earnings":
                if self._should_short_circuit_earnings_reply(user_message):
                    earnings_reply = self._build_earnings_reply(args, result_str)
                    if earnings_reply:
                        reply = self._compact_reply_text(earnings_reply, has_analysis_html=bool(analysis_html))
                        reply = self.formatter.append_citations_html(reply, citations)
                        analyze_ticker = self._select_analyze_ticker(
                            user_message=user_message,
                            reply=reply,
                            analysis_html=analysis_html,
                            canned_reply=False,
                            active_ticker=turn_active_ticker,
                        )
                        response_dict = {
                            "tool_updates": tool_updates,
                            "reply": reply,
                            "analysis_html": analysis_html,
                            "last_analyzed_ticker": current_context_ticker,
                        }
                        if analyze_ticker:
                            response_dict["analyze_ticker"] = analyze_ticker
                        return response_dict
                elif self._looks_like_past_earnings_request(user_message):
                    tool_context.append(
                        "[SYSTEM NOTE: The user asked about a previous earnings call. "
                        "Use get_earnings output for date anchors only, then call web_search for recap/transcript sources.]"
                    )

            if tool_name == "run_full_analysis":
                try:
                    result_data = json.loads(result_str)
                    ticker = result_data.get("ticker", "")
                    if ticker and not result_data.get("error"):
                        current_context_ticker = ticker.upper()
                        analysis_html = self.formatter.ensure_analysis_markup(
                            result_data,
                            ticker,
                            result_data.get("analysis_html", ""),
                        )
                        if analysis_html:
                            reply = (
                                f"I ran a full analysis for {current_context_ticker}. "
                                "See the detailed recommendation card below."
                            )
                            reply = self.formatter.append_citations_html(reply, citations)
                            return {
                                "tool_updates": tool_updates,
                                "reply": reply,
                                "analysis_html": analysis_html,
                                "last_analyzed_ticker": current_context_ticker,
                            }
                        compact = {
                            k: v for k, v in result_data.items()
                            if k not in ("analysis_html", "recent_news_headlines")
                        }
                        result_str = json.dumps(compact)
                except Exception:
                    pass

            tool_context.append(f"[Tool result for {tool_name}]\n{result_str}\n")
            assistant_text = _TOOL_CALL_RE.sub("", raw).strip()
            if plain_call and not match:
                assistant_text = ""
            if assistant_text:
                prompt = prompt + "\n" + assistant_text

        final_prompt = (
            prompt + "\n" + "\n".join(tool_context)
            + "\n[Assistant]\nPlease summarize the above data in a helpful response."
        )
        reply = _strip_thought_blocks(self.llm.generate_raw(final_prompt, model_key))
        if not analysis_html and (
            self._looks_like_full_analysis_request(user_message)
            or self._looks_like_symbol_only_request(user_message)
        ):
            forced = self._force_full_analysis(
                user_message,
                conversation_history,
                preferred_ticker=current_context_ticker,
            )
            if forced:
                tool_updates.extend(forced.get("tool_updates", []))
                analysis_html = forced.get("analysis_html", "")
                current_context_ticker = (
                    forced.get("last_analyzed_ticker", "") or current_context_ticker
                )
                if forced.get("reply"):
                    reply = forced["reply"]
        if not analysis_html:
            parsed = self._parse_json_analysis_reply(reply)
            if parsed:
                rendered = self.formatter.ensure_analysis_markup(
                    parsed,
                    parsed.get("ticker", ""),
                    parsed.get("analysis_html", ""),
                )
                if rendered:
                    tool_updates.append("📊 Rendering analysis card...")
                    analysis_html = rendered
                    parsed_ticker = (parsed.get("ticker") or "").upper().strip()
                    if parsed_ticker:
                        current_context_ticker = parsed_ticker
                    reply = (
                        f"I ran a full analysis for {parsed.get('ticker', '')}. "
                        "See the detailed recommendation card below."
                    )
        canned_reply = False
        if not analysis_html and self._looks_like_search_punt(reply):
            reply, current_context_ticker, canned_reply = self._recover_from_search_punt(
                user_message=user_message,
                initial_context_ticker=initial_context_ticker,
                current_context_ticker=current_context_ticker,
                model_key=model_key,
                tool_updates=tool_updates,
                citations=citations,
                turn_state=turn_state,
            )
            if turn_state.get("resolved_ticker"):
                turn_active_ticker = turn_state["resolved_ticker"]
        if not analysis_html and not canned_reply:
            reply = self._rewrite_generic_followup(
                reply,
                user_message,
                conversation_history,
                preferred_ticker=current_context_ticker,
            )
        if not canned_reply and self._looks_like_deal_news_query(user_message) and not citations:
            fallback_citations = self._fetch_fallback_web_citations(
                user_message,
                conversation_history,
                preferred_ticker=current_context_ticker,
            )
            if fallback_citations:
                citations.extend(fallback_citations)
                tool_updates.append("🌐 Added source links...")
        if not canned_reply:
            reply = self._compact_reply_text(reply, has_analysis_html=bool(analysis_html))
        reply = self.formatter.append_citations_html(reply, citations)
        final_reply = _TOOL_CALL_RE.sub("", reply).strip()
        analyze_ticker = self._select_analyze_ticker(
            user_message=user_message,
            reply=final_reply,
            analysis_html=analysis_html,
            canned_reply=canned_reply,
            active_ticker=turn_active_ticker,
        )
        response_dict = {
            "tool_updates": tool_updates,
            "reply": final_reply,
            "analysis_html": analysis_html,
            "last_analyzed_ticker": current_context_ticker,
        }
        if analyze_ticker:
            response_dict["analyze_ticker"] = analyze_ticker
        return response_dict

    def _parse_gemma_call_args(self, args_blob: str) -> Dict[str, Any] | None:
        """Parse Gemma 4 native call arguments like {company_name:<|\"|>NVDA<|\"|>, limit:5}."""
        if not args_blob:
            return None
        normalized = re.sub(
            r'<\|"\|>(.*?)<\|"\|>',
            lambda m: json.dumps(m.group(1)),
            args_blob,
            flags=re.DOTALL,
        )
        normalized = _quote_unquoted_keys(normalized)
        normalized = _strip_trailing_commas(normalized)
        for parser in (json.loads, ast.literal_eval):
            try:
                parsed = parser(normalized)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
        return None

    def _parse_tool_call_payload(self, raw_inner: str) -> Dict[str, Any] | None:
        """Tolerantly parse a tool-call payload from JSON, relaxed JSON, Python dict, or Gemma 4 syntax."""
        text = _strip_thought_blocks(raw_inner or "").strip()
        if not text:
            return None

        # 1. Strip surrounding markdown code fences.
        text = re.sub(r"^```(?:json|tool_call)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
        if not text:
            return None

        # 2. Standard strict JSON.
        try:
            parsed = _normalize_tool_call_dict(json.loads(text))
            if parsed is not None:
                return parsed
        except Exception:
            pass

        # 3. Strip trailing commas before } or ] and retry JSON.
        cleaned_commas = _strip_trailing_commas(text)
        if cleaned_commas != text:
            try:
                parsed = _normalize_tool_call_dict(json.loads(cleaned_commas))
                if parsed is not None:
                    return parsed
            except Exception:
                pass

        # 4. Extract first balanced JSON object via JSONDecoder().raw_decode.
        decoder = json.JSONDecoder()
        for candidate_text in (text, cleaned_commas):
            idx = candidate_text.find("{")
            while idx != -1:
                try:
                    obj, _ = decoder.raw_decode(candidate_text[idx:])
                    parsed = _normalize_tool_call_dict(obj)
                    if parsed is not None:
                        return parsed
                except Exception:
                    pass
                idx = candidate_text.find("{", idx + 1)

        # 5. Safe ast.literal_eval fallback for single-quoted Python dicts.
        for candidate_text in (text, cleaned_commas):
            slice_candidates = [candidate_text]
            first_brace = candidate_text.find("{")
            last_brace = candidate_text.rfind("}")
            if first_brace != -1 and last_brace != -1 and first_brace < last_brace:
                sliced = candidate_text[first_brace : last_brace + 1]
                if sliced != candidate_text:
                    slice_candidates.append(sliced)
            for cand in slice_candidates:
                if not (cand.startswith("{") and cand.endswith("}")):
                    continue
                try:
                    obj = ast.literal_eval(cand)
                    parsed = _normalize_tool_call_dict(obj)
                    if parsed is not None:
                        return parsed
                except Exception:
                    continue

        # 6. Gemma 4 native call syntax: call:tool_name{key:"val"} or call:default_api:tool_name{...}
        gemma_match = re.fullmatch(
            r"call\s*:\s*(?:[A-Za-z_][A-Za-z0-9_]*[:.])?([A-Za-z_][A-Za-z0-9_]*)\s*(\{.*\})",
            text,
            flags=re.DOTALL,
        )
        if gemma_match:
            tool_name = gemma_match.group(1).strip()
            args_dict = self._parse_gemma_call_args(gemma_match.group(2).strip())
            if args_dict is not None:
                return {"name": tool_name, "args": args_dict}

        # 7. XML-like tool tags emitted by Gemma 4 (e.g.
        #    <validator_call name="resolve_ticker" args={"company_name": "MAAS"}</validator_call>
        #    or <call name="resolve_ticker" arguments='{"company_name": "MAAS"}' />).
        xml_name_match = re.search(
            r'<[A-Za-z_][\w:-]*\b[^>]*\bname\s*=\s*["\']([^"\']+)["\']',
            text,
        )
        if xml_name_match:
            tool_name = xml_name_match.group(1).strip()
            args_dict: Dict[str, Any] | None = None
            args_attr = re.search(r'\b(?:args|arguments)\s*=\s*', text)
            if args_attr:
                tail = text[args_attr.end():].lstrip()
                if tail[:1] in {'"', "'"}:
                    quote = tail[0]
                    end_q = tail.find(quote, 1)
                    if end_q != -1:
                        args_dict = self._parse_gemma_call_args(tail[1:end_q].strip())
                elif tail.startswith("{"):
                    try:
                        obj, _ = decoder.raw_decode(tail)
                        if isinstance(obj, dict):
                            args_dict = obj
                    except Exception:
                        pass
                    if args_dict is None:
                        depth = 0
                        in_str: str | None = None
                        escaped = False
                        end_brace = -1
                        for idx, ch in enumerate(tail):
                            if in_str:
                                if escaped:
                                    escaped = False
                                elif ch == "\\":
                                    escaped = True
                                elif ch == in_str:
                                    in_str = None
                            else:
                                if ch in {'"', "'"}:
                                    in_str = ch
                                elif ch == "{":
                                    depth += 1
                                elif ch == "}":
                                    depth -= 1
                                    if depth == 0:
                                        end_brace = idx
                                        break
                        if end_brace != -1:
                            args_dict = self._parse_gemma_call_args(tail[: end_brace + 1])
            if args_dict is None:
                first_brace = text.find("{")
                last_brace = text.rfind("}")
                if first_brace != -1 and last_brace > first_brace:
                    args_dict = self._parse_gemma_call_args(text[first_brace : last_brace + 1])
                elif not args_attr:
                    args_dict = {}
            if tool_name and args_dict is not None:
                return {"name": tool_name, "args": args_dict}

        # 8. Salvage corrupted outer delimiter (e.g. Gemma 4 emitting '<"name": ...}}'
        #    instead of '{"name": ...}}', or omitting the opening '{').
        repaired_candidates: list[str] = []
        if re.match(r'^<\s*["\']name["\']\s*:', text):
            repaired_candidates.append("{" + text[1:])
        elif re.match(r'^["\']name["\']\s*:', text):
            repaired_candidates.append("{" + text)
        for cand in repaired_candidates:
            cand_clean = _strip_trailing_commas(cand)
            if not cand_clean.endswith("}"):
                cand_clean = cand_clean + "}"
            for parser in (json.loads, ast.literal_eval):
                try:
                    parsed = _normalize_tool_call_dict(parser(cand_clean))
                    if parsed is not None:
                        return parsed
                except Exception:
                    continue

        name_kv = re.search(r'["\']name["\']\s*:\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']', text)
        if name_kv:
            tool_name = name_kv.group(1).strip()
            args_kv = re.search(r'["\'](?:args|arguments)["\']\s*:\s*', text)
            args_dict_salvaged: Dict[str, Any] | None = None
            if args_kv:
                tail = text[args_kv.end():].lstrip()
                if tail.startswith("{"):
                    try:
                        obj, _ = decoder.raw_decode(tail)
                        if isinstance(obj, dict):
                            args_dict_salvaged = obj
                    except Exception:
                        pass
                    if args_dict_salvaged is None:
                        first_b = tail.find("{")
                        last_b = tail.rfind("}")
                        if first_b != -1 and last_b > first_b:
                            args_dict_salvaged = self._parse_gemma_call_args(tail[first_b : last_b + 1])
            elif "{" not in text:
                args_dict_salvaged = {}
            if tool_name and args_dict_salvaged is not None:
                return {"name": tool_name, "args": args_dict_salvaged}

        return None

    def _parse_plain_tool_call(self, raw: str) -> Dict[str, Any] | None:
        """Parse unwrapped JSON, code-fenced JSON, or bare Gemma 4 call: tool calls."""
        return self._parse_tool_call_payload(raw)

    def _looks_like_symbol_only_request(self, user_message: str) -> bool:
        """Treat bare ticker-style prompts (e.g. AAPL) as direct analysis requests."""
        text = (user_message or "").strip()
        if not text or " " in text or _GREETING_RE.match(text):
            return False

        upper = text.upper()
        if upper in _TICKER_NOISE or upper.lower() in _SKIP_WORDS:
            return False

        return bool(re.fullmatch(r"\^?[A-Z0-9\.-]{1,10}", upper))

    def _extract_direct_analysis_target(self, user_message: str) -> str:
        """Return target ticker/company for bare non-index symbols or explicit single-stock analysis commands."""
        text = (user_message or "").strip()
        if not text:
            return ""
        if self._parse_index_directive(text) or text.startswith("^"):
            return ""
        if (
            self._looks_like_comparison_request(text)
            or self._looks_like_horizon_detail_question(text)
            or self._looks_like_indicator_question(text)
        ):
            return ""

        if self._looks_like_symbol_only_request(text):
            return text

        match = _DIRECT_ANALYSIS_RE.fullmatch(text) or _DIRECT_ANALYSIS_PREFIXED_RE.fullmatch(text)
        if not match:
            return ""

        raw_target = match.group(1).strip(" ?.!,:;\"'")
        if not raw_target or raw_target.startswith("^"):
            return ""
        if raw_target.lower() in _DIRECT_ANALYSIS_PRONOUNS:
            return ""

        cleaned = re.sub(
            r"\s+(?:stock|shares|company)\b\s*$",
            "",
            raw_target,
            flags=re.IGNORECASE,
        ).strip(" ?.!,:;\"'")
        if not cleaned or cleaned.startswith("^"):
            return ""
        if cleaned.lower() in _DIRECT_ANALYSIS_PRONOUNS or cleaned.lower() in _DIRECT_ANALYSIS_NON_TARGETS:
            return ""
        return cleaned

    def _looks_like_full_analysis_request(self, user_message: str) -> bool:
        """Detect explicit recommendation-style requests for the full analysis card."""
        text = (user_message or "").lower()
        if self._looks_like_horizon_detail_question(text):
            return False

        explicit_analysis_terms = (
            "full analysis", "analy", "analysis", "recommend", "recommendation",
            "should i buy", "should i sell", "buy or sell", "entry point",
            "target price", "price target", "short term", "medium term",
            "long term", "horizon", "rating", "bullish", "bearish",
            "investment thesis", "is it a buy", "is this a buy",
            "good buy", "worth buying", "good investment",
        )
        general_info_terms = (
            "what is", "who is", "tell me about", "company", "business",
            "ceo", "founded", "headquarters", "products", "services",
            "history", "overview",
        )

        has_explicit_analysis_intent = any(term in text for term in explicit_analysis_terms)
        has_general_info_intent = any(term in text for term in general_info_terms)

        # Keep full-analysis for explicit recommendation asks, not generic company Q&A.
        return has_explicit_analysis_intent and not (has_general_info_intent and "should i" not in text)

    def _looks_like_comparison_request(self, user_message: str) -> bool:
        """Detect explicit two-stock comparison requests."""
        return bool(_COMPARISON_SIGNAL_RE.search(user_message or ""))

    def _force_stock_comparison(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> Dict[str, Any] | None:
        """Resolve two tickers and render a side-by-side comparison card."""
        tickers = self._extract_comparison_tickers(
            user_message,
            conversation_history,
            preferred_ticker=preferred_ticker,
        )
        if len(tickers) < 2:
            return None

        analyses = []
        tool_updates: List[str] = []

        for ticker in tickers[:2]:
            try:
                result = self.executor.stock_service.get_analysis(ticker, ticker)
                analyses.append(result)
                tool_updates.append(f"📊 Running analysis for {ticker}...")
            except Exception as exc:
                print(f"[Agent] Comparison analysis failed for {ticker}: {exc}")

        if len(analyses) < 2:
            return None

        comparison_html = self.formatter.format_stock_comparison(analyses)

        return {
            "tool_updates": tool_updates,
            "reply": f"I compared {analyses[0].ticker} and {analyses[1].ticker}. See the comparison card below.",
            "analysis_html": comparison_html,
            "last_analyzed_ticker": analyses[0].ticker,
        }

    def _run_named_analysis(self, company_name: str, previous_ticker: str) -> Dict[str, Any]:
        """Resolve the named company before producing a full analysis card."""
        updates: List[str] = []
        resolve_str, label = self.executor.execute("resolve_ticker", {"company_name": company_name})
        updates.append(label)
        try:
            resolved = json.loads(resolve_str)
        except (TypeError, json.JSONDecodeError):
            logger.warning("Invalid ticker resolution response for %r", company_name)
            resolved = {}
        ticker = resolved.get("ticker", "") if isinstance(resolved, dict) else ""
        if not isinstance(ticker, str) or not ticker.strip():
            return {
                "tool_updates": updates,
                "reply": f"I couldn't resolve {company_name} to a stock ticker, so no analysis card was generated.",
                "analysis_html": "",
                "last_analyzed_ticker": previous_ticker,
            }

        ticker = ticker.upper().strip()
        analysis_str, label = self.executor.execute("run_full_analysis", {"ticker": ticker})
        updates.append(label)
        try:
            result = json.loads(analysis_str)
        except (TypeError, json.JSONDecodeError):
            logger.warning("Invalid analysis response for %s", ticker)
            result = {}
        if (
            not isinstance(result, dict)
            or result.get("error")
            or str(result.get("ticker", "")).upper() != ticker
        ):
            error = result.get("error", "unexpected ticker") if isinstance(result, dict) else "invalid response"
            logger.warning("Analysis failed for %s: %s", ticker, error)
            return {
                "tool_updates": updates,
                "reply": f"I couldn't complete the analysis for {ticker}, so no card was generated. Please try again.",
                "analysis_html": "",
                "last_analyzed_ticker": previous_ticker,
            }

        card = self.formatter.ensure_analysis_markup(result, ticker, result.get("analysis_html", ""))
        if not card:
            logger.warning("Analysis card could not be rendered for %s", ticker)
            return {
                "tool_updates": updates,
                "reply": f"The analysis for {ticker} finished, but its card couldn't be displayed. Please try again.",
                "analysis_html": "",
                "last_analyzed_ticker": previous_ticker,
            }
        return {
            "tool_updates": updates,
            "reply": f"I ran a full analysis for {ticker}. See the detailed recommendation card below.",
            "analysis_html": card,
            "last_analyzed_ticker": ticker,
        }

    def _force_full_analysis(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> Dict[str, Any] | None:
        """Run resolve_ticker + run_full_analysis when LLM skipped tool usage."""
        ticker = ""
        tool_updates: List[str] = []

        # 1) Prioritize explicit index directive or ticker-like token in the current user message.
        ticker = self._parse_index_directive(user_message)
        if not ticker:
            tokens = _TICKER_TOKEN_RE.findall(user_message or "")
            for token in tokens:
                token_u = token.upper()
                if token.lower() in _SKIP_WORDS or token_u in _TICKER_NOISE:
                    continue
                if (token_u.startswith("^") and len(token_u) <= 10) or (2 <= len(token_u) <= 6):
                    ticker = token_u
                    break

        # 2) If no explicit ticker token found, resolve from full message text.
        if not ticker:
            resolve_str, resolve_label = self.executor.execute(
                "resolve_ticker", {"company_name": user_message}
            )
            tool_updates.append(resolve_label)

            try:
                resolved = json.loads(resolve_str)
                ticker = (resolved.get("ticker") or "").upper()
            except Exception:
                ticker = ""

        # 3) Final fallback: reuse history ticker only when user did not specify one.
        if not ticker:
            ticker = self._extract_ticker_from_history(
                conversation_history,
                preferred_ticker=preferred_ticker,
            )
            if ticker:
                tool_updates.append(f"🔎 Reusing last discussed ticker {ticker}...")

        if not ticker:
            return None

        analysis_str, analysis_label = self.executor.execute(
            "run_full_analysis", {"ticker": ticker}
        )
        tool_updates.append(analysis_label)

        try:
            result_data = json.loads(analysis_str)
            if result_data.get("error"):
                return None
            analysis_html = self.formatter.ensure_analysis_markup(
                result_data,
                ticker,
                result_data.get("analysis_html", ""),
            )
            if not analysis_html:
                return None
            return {
                "tool_updates": tool_updates,
                "analysis_html": analysis_html,
                "reply": f"I ran a full analysis for {ticker}. See the detailed recommendation card below.",
                "last_analyzed_ticker": ticker,
            }
        except Exception:
            return None

    def _parse_json_analysis_reply(self, reply: str) -> Dict[str, Any] | None:
        """Parse a model reply that is actually the tool JSON payload."""
        text = (reply or "").strip()
        if not text:
            return None

        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

        if not (text.startswith("{") and text.endswith("}")):
            return None

        try:
            data = json.loads(text)
        except Exception:
            return None

        if not isinstance(data, dict):
            return None

        if not data.get("ticker") or not data.get("recommendations"):
            return None

        return data

    def _extract_ticker_from_history(
        self,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> str:
        """Extract the most recent plausible ticker from prior chat messages."""
        preferred = (preferred_ticker or "").upper().strip()
        if preferred and preferred.lower() not in _SKIP_WORDS and preferred not in _TICKER_NOISE:
            return preferred

        for msg in reversed(conversation_history or []):
            content = (msg.get("content") or "").strip()
            if not content:
                continue

            # Prefer explicit ticker markers from rendered analysis cards.
            match = re.search(r'data-ticker="([^"]+)"', content)
            if match:
                return match.group(1).upper()

            # Prefer a parenthesized ticker after a company name, e.g. MRVL.
            match = re.search(r'\(([A-Z0-9\.\^]{1,10})\)', content)
            if match:
                candidate = match.group(1).upper()
                if candidate.lower() not in _SKIP_WORDS:
                    return candidate

            # Fallback to the last uppercase ticker-like token in the message.
            tokens = re.findall(
                r'(?<![A-Za-z0-9_^])(\^[A-Z0-9.]{1,9}|[A-Z0-9.]{1,10})(?![A-Za-z0-9_])',
                content,
            )
            for token in reversed(tokens):
                if token[0].isdigit() or token.isdigit() or token.lower() in _SKIP_WORDS or token.upper() in _TICKER_NOISE:
                    continue
                if (len(token) >= 2 and len(token) <= 6) or token.startswith('^'):
                    return token.upper()

        return ""

    def _extract_comparison_tickers(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> List[str]:
        """Extract up to two comparison tickers from the query and chat history."""
        resolved: List[str] = []
        seen = set()

        def add_symbol(symbol: str):
            clean = (symbol or "").upper().strip()
            if not clean or clean in seen:
                return
            if clean.lower() in _SKIP_WORDS:
                return
            if len(clean) == 1 and clean.isalpha():
                return
            if re.fullmatch(r'[A-Z0-9\.^]{1,10}', clean):
                resolved.append(clean)
                seen.add(clean)

        # Current context ticker should be part of the comparison when present.
        current_ticker = self._extract_ticker_from_history(
            conversation_history,
            preferred_ticker=preferred_ticker,
        )
        if current_ticker:
            add_symbol(current_ticker)

        # Extract explicit ticker-like tokens from the message.
        for token in re.findall(
            r'(?<![A-Za-z0-9_^])(?:\^[A-Z0-9.]{1,9}|[A-Z0-9.]{1,10})(?![A-Za-z0-9_])',
            user_message or "",
        ):
            token_u = token.upper().strip()
            if token_u[0].isdigit() or token_u.isdigit() or token_u.lower() in _SKIP_WORDS or token_u in _TICKER_NOISE:
                continue
            if len(token_u) == 1 and token_u.isalpha():
                continue
            if re.fullmatch(r'[A-Z0-9]{1,6}(?:\.[A-Z]{1,2})?|\^[A-Z0-9]+', token_u):
                add_symbol(token_u)

        # Resolve phrase chunks around comparison connectors (supports lowercase names).
        lowered = (user_message or "").lower()
        if any(keyword in lowered for keyword in (" vs ", " versus ", " against ", " and ", " or ", "compare ", "between ")):
            chunks = re.split(r'\b(?:vs\.?|versus|against|and|or|compare|between|to)\b', user_message or "", flags=re.IGNORECASE)
            for chunk in chunks:
                phrase = chunk.strip(" ,.?;:!()[]{}\"'")
                if not phrase:
                    continue
                if len(phrase) <= 1 or phrase.lower() in _SKIP_WORDS:
                    continue
                try:
                    result_str, _ = self.executor.execute("resolve_ticker", {"company_name": phrase})
                    result_data = json.loads(result_str)
                    add_symbol(result_data.get("ticker", ""))
                except Exception:
                    continue

        # Resolve title-case company names from the query through the ticker tool.
        phrases = re.findall(r'\b(?:[A-Z][a-z0-9&]+(?:\s+[A-Z][a-z0-9&]+){0,2})\b', user_message or "")
        for phrase in phrases:
            phrase_l = phrase.lower().strip()
            if phrase_l in _SKIP_WORDS:
                continue
            try:
                result_str, _ = self.executor.execute("resolve_ticker", {"company_name": phrase})
                result_data = json.loads(result_str)
                add_symbol(result_data.get("ticker", ""))
            except Exception:
                continue

        # Also scan recent assistant/user messages for a second explicit ticker.
        for msg in reversed(conversation_history or []):
            content = msg.get("content") or ""
            for token in re.findall(
                r'(?<![A-Za-z0-9_^])(?:\^[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,2})?|[A-Z]{1,5}(?:\.[A-Z]{1,2})?)(?![A-Za-z0-9_])',
                content,
            ):
                if token.upper() in _TICKER_NOISE:
                    continue
                add_symbol(token)

        return resolved[:2]

    def _rewrite_generic_followup(
        self,
        reply: str,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> str:
        """Replace repetitive generic follow-up prompts with intent-aware options."""
        text = (reply or "").strip()
        if not text:
            return text

        generic_pattern = re.compile(
            r"Would you like me to run a full analysis for\s+"
            r"([A-Z0-9\.^]{1,10})"
            r",?\s*or\s*would\s*you\s*like\s*to\s*compare\s*it\s*to\s*another\s*stock\??",
            re.IGNORECASE,
        )
        if not generic_pattern.search(text):
            return text

        match = generic_pattern.search(text)
        ticker = (match.group(1).upper() if match else "") or self._extract_ticker_from_history(
            conversation_history,
            preferred_ticker=preferred_ticker,
        )
        if not ticker:
            ticker = "this stock"

        question = (user_message or "").lower()
        replacement = (
            f"Would you like a quick snapshot for {ticker} "
            f"(price, valuation, and 52-week range), or latest news headlines?"
        )

        if any(k in question for k in ("news", "headline", "article", "press", "announcement")):
            replacement = (
                f"Want me to pull the latest 5 headlines for {ticker}, "
                f"or compare today's sentiment vs price move?"
            )
        elif any(k in question for k in ("price", "up", "down", "today", "performance", "trend", "chart", "volume")):
            replacement = (
                f"Want a quick performance snapshot for {ticker} "
                f"(price, day move, and range), or a side-by-side comparison with a peer?"
            )
        elif any(k in question for k in ("valuation", "pe", "p/e", "cheap", "expensive", "multiple")):
            replacement = (
                f"Want me to break down {ticker}'s valuation metrics, "
                f"or compare valuation against a competitor?"
            )
        elif any(k in question for k in ("company", "business", "ceo", "founded", "overview", "what is", "tell me about")):
            replacement = (
                f"Would you like a company snapshot for {ticker} "
                f"(business, key metrics, and recent headlines), or should I focus on one area?"
            )

        return generic_pattern.sub(replacement, text)

    def _parse_index_directive(self, user_message: str) -> str:
        """Extract the symbol from a UI index directive like 'index:^GSPC|S&P 500'."""
        match = re.fullmatch(
            r'\s*index:\s*(\^[A-Za-z0-9.-]{1,10}|[A-Za-z0-9.-]{1,10})(?:\|.*)?\s*',
            user_message or "",
            re.IGNORECASE,
        )
        return match.group(1).upper().strip() if match else ""

    def _build_ticker_hint(self, user_message: str, context_ticker: str = "") -> str:
        """Return a prompt hint pinning the ticker the LLM should operate on.
        When the user message contains an explicit ticker token, that takes priority.
        When it doesn't, the session context ticker is injected so the LLM never
        guesses a random word (e.g. 'NEXT' from 'when are the next earnings?')."""
        if _GREETING_RE.match((user_message or "").strip()):
            return ""
        index_sym = self._parse_index_directive(user_message)
        if index_sym:
            unique = [index_sym]
        else:
            tokens = _TICKER_TOKEN_RE.findall(user_message or "")
            candidates = [
                t.upper() for t in tokens
                if t.lower() not in _SKIP_WORDS and t.upper() not in _TICKER_NOISE
            ]
            unique = list(dict.fromkeys(candidates))  # deduplicate, preserve order
            if not unique:
                lookup_subject = self._extract_lookup_subject(user_message)
                if lookup_subject:
                    unique = [lookup_subject]

        if unique:
            items = ", ".join(f'"{c}"' for c in unique)
            return (
                f"[SYSTEM NOTE: The user message contains these exact strings: {items}. "
                f"When calling resolve_ticker, use the EXACT string as written above — "
                f"do NOT abbreviate, truncate, or alter it in any way.]"
            )

        # No ticker token in the message — pin the session context ticker.
        ctx = (context_ticker or "").upper().strip()
        if ctx and ctx.lower() not in _SKIP_WORDS and ctx not in _TICKER_NOISE:
            return (
                f"[SYSTEM NOTE: The user did not mention a specific ticker. "
                f"The current session context is {ctx}. "
                f"Use {ctx} as the ticker for any tool calls unless the user explicitly names a different company.]"
            )

        return ""

    def _extract_citations(self, tool_name: str, result_str: str) -> List[Dict[str, str]]:
        """Extract citation candidates from tool outputs."""
        try:
            data = json.loads(result_str or "{}")
        except Exception:
            return []

        citations: List[Dict[str, str]] = []

        if tool_name == "get_news":
            for item in data.get("articles", [])[:5]:
                if not isinstance(item, dict):
                    continue
                url = normalize_result_url((item.get("url") or "").strip())
                title = (item.get("headline") or "Source").strip()
                source = (item.get("source") or "Finnhub").strip()
                if url:
                    citations.append({"title": title, "url": url, "source": source})

        elif tool_name == "web_search":
            for item in data.get("results", [])[:5]:
                if not isinstance(item, dict):
                    continue
                url = normalize_result_url((item.get("url") or "").strip())
                title = (item.get("title") or "Source").strip()
                if url:
                    citations.append({"title": title, "url": url, "source": "Web"})

        return citations

    def _looks_like_deal_news_query(self, user_message: str) -> bool:
        """Detect acquisition/deal/news intents that should include source links."""
        text = (user_message or "").lower()
        terms = (
            "acquisition", "acquire", "merger", "m&a", "deal", "agreement",
            "headline", "headlines", "news", "article", "articles", "report",
            "source", "sources",
        )
        return any(term in text for term in terms)

    def _looks_like_past_earnings_request(self, user_message: str) -> bool:
        """Detect questions about previous earnings calls/results, not the next scheduled date."""
        text = (user_message or "").lower()
        if "earn" not in text:
            return False

        markers = (
            "previous", "prev", "last", "prior", "recent earnings", "past earnings",
            "what happened", "what was said", "highlights", "recap", "summary",
            "transcript", "q&a", "qa", "guidance", "beat", "miss", "results",
            "on the call", "during the call",
        )
        return any(marker in text for marker in markers)

    def _looks_like_next_earnings_request(self, user_message: str) -> bool:
        """Detect direct scheduling questions about the next/upcoming earnings call."""
        text = (user_message or "").lower()
        if "earn" not in text:
            return False

        markers = (
            "next", "upcoming", "when is", "when's", "when will", "scheduled",
            "date", "time", "calendar", "up next",
        )
        return any(marker in text for marker in markers)

    def _should_short_circuit_earnings_reply(self, user_message: str) -> bool:
        """Only auto-return get_earnings when user intent is clearly about next-call schedule."""
        if self._looks_like_past_earnings_request(user_message):
            return False
        return self._looks_like_next_earnings_request(user_message)

    def _build_earnings_reply(self, args: Dict[str, Any], result_str: str) -> str:
        """Build a concise deterministic reply for get_earnings tool output."""
        ticker = (args.get("ticker") or "").upper().strip()
        try:
            payload = json.loads(result_str or "{}")
        except Exception:
            payload = {}

        if not isinstance(payload, dict):
            return ""

        ticker = (payload.get("ticker") or ticker or "this company").upper()
        next_available = bool(payload.get("next_earnings_available"))
        next_earnings = payload.get("next_earnings") if isinstance(payload.get("next_earnings"), dict) else {}
        latest_known = (payload.get("latest_known_earnings_date") or "").strip()
        err = (payload.get("error") or "").strip()

        def _humanize_date(raw: Any) -> str:
            text = str(raw or "").strip()
            if not text:
                return ""

            # Parse legacy string form like "[datetime.date(2026, 7, 16)]".
            m = re.search(r"datetime\.date\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})\)", text)
            if m:
                try:
                    from datetime import date as _date
                    dt = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    return dt.strftime("%b %d, %Y")
                except Exception:
                    pass

            # Handle plain ISO date-like strings.
            iso = text.replace("Z", "+00:00")
            for parser in (
                lambda s: __import__("datetime").datetime.strptime(s[:10], "%Y-%m-%d"),
                lambda s: __import__("datetime").datetime.fromisoformat(s),
            ):
                try:
                    dt = parser(iso)
                    return dt.strftime("%b %d, %Y")
                except Exception:
                    continue

            # Strip list wrappers if present.
            text = re.sub(r"^\[|\]$", "", text)
            return text

        def _market_session_text(details: Dict[str, Any]) -> str:
            if not details:
                return ""
            for key in (
                "Earnings Call Time", "earnings_call_time", "earningsTime", "time", "session"
            ):
                value = details.get(key)
                if not value:
                    continue
                raw = str(value).strip()
                low = raw.lower()
                if any(term in low for term in ("before market", "pre-market", "premarket", "bmo")):
                    return "pre-market"
                if any(term in low for term in ("after market", "post-market", "after hours", "amc")):
                    return "post-market"
                return raw
            return ""

        def _format_timestamp_et(raw: Any) -> str:
            if raw in (None, ""):
                return ""

            try:
                ts = float(raw)
            except (TypeError, ValueError):
                return ""

            # Handle millisecond timestamps if provided.
            if ts > 10_000_000_000:
                ts = ts / 1000.0

            try:
                from datetime import datetime, timezone
                from zoneinfo import ZoneInfo

                dt_utc = datetime.fromtimestamp(ts, tz=timezone.utc)
                dt_et = dt_utc.astimezone(ZoneInfo("America/New_York"))
                return dt_et.strftime("%b %d, %Y %I:%M %p ET")
            except Exception:
                return ""

        next_date = ""
        if next_earnings:
            for key in (
                "Earnings Date", "earningsDate", "date", "earnings_date",
                "startdatetime", "startdatetimetz", "startdatetimeutc",
            ):
                value = next_earnings.get(key)
                if value:
                    next_date = _humanize_date(value)
                    break

        timestamp_fields = (
            "earningsCallTimestampStart",
            "earningsCallTimestampEnd",
            "earningsTimestamp",
        )
        timestamp_parts: List[str] = []
        for key in timestamp_fields:
            if key not in next_earnings:
                continue
            formatted = _format_timestamp_et(next_earnings.get(key))
            if not formatted:
                continue
            if key == "earningsCallTimestampStart":
                timestamp_parts.append(f"call start: {formatted}")
            elif key == "earningsCallTimestampEnd":
                timestamp_parts.append(f"call end: {formatted}")
            else:
                timestamp_parts.append(f"event timestamp: {formatted}")

        timestamps_text = ""
        if timestamp_parts:
            timestamps_text = " Timestamp details: " + "; ".join(timestamp_parts) + "."

        session_text = _market_session_text(next_earnings)

        if next_available and next_date:
            if session_text:
                return (
                    f"The next earnings call for {ticker} is scheduled for {next_date} ({session_text})."
                    f"{timestamps_text}"
                )
            return (
                f"The next earnings call for {ticker} is scheduled for {next_date}. "
                f"The pre/post-market session is not provided in the current feed."
                f"{timestamps_text}"
            )

        if next_available:
            return f"I found an upcoming earnings event for {ticker}, but the exact date field is not available in the current feed."

        if latest_known:
            return (
                f"I don't have a confirmed next earnings call date for {ticker} yet. "
                f"The latest known earnings record in the feed is dated {latest_known}."
            )

        if err:
            return f"I couldn't fetch the next earnings call date for {ticker} right now ({err})."

        return f"I don't have a confirmed next earnings call date for {ticker} yet."

    def _fetch_fallback_web_citations(
        self,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        preferred_ticker: str = "",
    ) -> List[Dict[str, str]]:
        """Fetch web_search citations when the model answers without source tools."""
        anchor = self._extract_ticker_from_history(
            conversation_history,
            preferred_ticker=preferred_ticker,
        )
        query = f"{anchor} {user_message}".strip() if anchor else user_message
        try:
            result_str, _ = self.executor.execute("web_search", {"query": query})
            return self._extract_citations("web_search", result_str)
        except Exception:
            return []

    def _looks_like_indicator_question(self, user_message: str) -> bool:
        """Return True when the question is about a specific technical indicator."""
        return bool(_INDICATOR_RE.search(user_message or ""))

    def _looks_like_horizon_detail_question(self, user_message: str) -> bool:
        """Return True for follow-ups asking to expand on a prior horizon outlook."""
        text = (user_message or "")
        if not _HORIZON_DETAIL_RE.search(text):
            return False
        lowered = text.lower()
        return any(term in lowered for term in (
            'short term', 'short-term', 'medium term', 'medium-term', 'long term', 'long-term',
            'next few months', 'next quarter', '6-12 months', 'long run', 'long-term outlook',
            'long term outlook', 'medium-term outlook', 'short-term outlook', 'outlook', 'thesis'
        ))

    def _requested_horizon(self, user_message: str) -> str:
        """Map the user's wording to short/medium/long horizon buckets."""
        text = (user_message or "").lower()
        if any(term in text for term in ('short term', 'short-term', 'next week', 'near term', 'near-term')):
            return 'short'
        if any(term in text for term in ('medium term', 'medium-term', 'next few months', 'next quarter', '3 months')):
            return 'medium'
        if any(term in text for term in ('long term', 'long-term', '6-12 months', 'long run', 'long-run', 'long horizon')):
            return 'long'
        # If the user asks for more detail on the outlook/thesis without naming a
        # horizon, default to long-term because that is the most natural reading.
        return 'long'

    def _build_horizon_detail_context(self, user_message: str, ticker: str) -> str:
        """Fetch the last analyzed stock's recommendation data and inject horizon-specific follow-up context."""
        horizon = self._requested_horizon(user_message)
        if not horizon:
            return ''

        try:
            analysis = self.executor.stock_service.get_analysis(ticker, ticker)
            recs = getattr(analysis, 'recommendations', {}) or {}
            horizon_key = f'{horizon}_term'
            horizon_rec = recs.get(horizon_key) or {}
            if not horizon_rec:
                return ''

            horizon_labels = {
                'short': 'Short-term (1 week)',
                'medium': 'Medium-term (3 months)',
                'long': 'Long-term (6-12 months)',
            }
            lines = [
                f"[FOLLOW-UP CONTEXT for {ticker}]",
                f"The user is asking for more detail on the previous {horizon_labels.get(horizon, horizon)} outlook.",
                f"Previous rating: {horizon_rec.get('label', 'N/A')} | "
                f"Score: {'N/A' if horizon_rec.get('score') is None else horizon_rec['score']}",
            ]

            if horizon_rec.get('summary'):
                lines.append(f"Prior horizon rationale: {horizon_rec.get('summary')}")

            if horizon == 'short':
                tech = (recs.get('technical') or {}).get('summary')
                sent = (recs.get('sentiment') or {}).get('summary')
                if tech:
                    lines.append(f"Technical support: {tech}")
                if sent:
                    lines.append(f"Sentiment support: {sent}")
            elif horizon == 'medium':
                fund = (recs.get('fundamental') or {}).get('summary')
                tech = (recs.get('technical') or {}).get('summary')
                sent = (recs.get('sentiment') or {}).get('summary')
                if fund:
                    lines.append(f"Fundamental support: {fund}")
                if tech:
                    lines.append(f"Technical support: {tech}")
                if sent:
                    lines.append(f"Sentiment support: {sent}")
            else:
                fund = (recs.get('fundamental') or {}).get('summary')
                tech = (recs.get('technical') or {}).get('summary')
                if fund:
                    lines.append(f"Long-term fundamental support: {fund}")
                if tech:
                    lines.append(f"Structural trend support: {tech}")

            tech_brief = recs.get('technical_brief')
            if not isinstance(tech_brief, dict) and isinstance(recs.get('technical'), dict):
                tech_brief = recs['technical'].get('technical_brief')
            if isinstance(tech_brief, dict) and tech_brief.get('has_data'):
                reg = tech_brief.get('regime') or {}
                h_scores = tech_brief.get('horizon_scores') or {}
                lines.append(
                    f"Technical setup: {tech_brief.get('setup_label', 'N/A')} | "
                    f"Trend: {reg.get('trend', 'N/A')} | Volatility: {reg.get('volatility', 'N/A')} | "
                    f"Extension: {reg.get('extension', 'N/A')} | "
                    f"Horizon technical score ({horizon}): {h_scores.get(horizon, 'N/A')}"
                )
                supports = tech_brief.get('supports') or []
                resistances = tech_brief.get('resistances') or []
                if supports:
                    s0 = supports[0]
                    lines.append(
                        f"Nearest support: ${s0['price']:.2f} ({s0['distance_pct']:+.1f}%, {s0['label']})"
                    )
                if resistances:
                    r0 = resistances[0]
                    lines.append(
                        f"Nearest resistance: ${r0['price']:.2f} ({r0['distance_pct']:+.1f}%, {r0['label']})"
                    )
                inv = tech_brief.get('invalidation_level')
                if isinstance(inv, dict) and inv.get('price') is not None:
                    lines.append(
                        f"{inv.get('label', 'Technical structure invalidation')}: "
                        f"${inv['price']:.2f} ({inv.get('distance_pct', 0):+.1f}%)"
                    )
                flags = tech_brief.get('risk_flags') or []
                if flags:
                    flag_str = ", ".join(f.get('label', f.get('code', '')) for f in flags[:4])
                    lines.append(f"Active technical risk flags: {flag_str}")

            lines.append(
                "[Expand specifically on this horizon only. Reference the prior conclusion, explain what drives it, "
                "and add nuance about what could improve or weaken the outlook. Do NOT rerun or restate the entire full analysis card. "
                "Answer in 2-4 short paragraphs.]"
            )
            return "\n".join(lines)
        except Exception as exc:
            print(f"[Agent] Horizon detail context fetch failed for {ticker}: {exc}")
            return ''

    def _format_technical_setup_context(self, ticker: str, setup: Dict[str, Any]) -> str:
        """Format cached core/analysis/technical setup into grounded LLM context."""
        brief = setup.get("technical_brief")
        report = setup.get("technical_report")
        if not isinstance(brief, dict) or not brief.get("has_data"):
            return ""

        reg = brief.get("regime") or {}
        h_scores = brief.get("horizon_scores") or {}
        close = brief.get("close")
        price_str = f"${close:.2f}" if isinstance(close, (int, float)) else "N/A"
        lines = [
            f"[TECHNICAL DATA for {ticker}]",
            (
                f"Price: {price_str}  |  Setup: {brief.get('setup_label', 'N/A')}  |  "
                f"Score: {brief.get('score', 'N/A')} ({brief.get('label', 'N/A')})"
            ),
            (
                f"Regime — Trend: {reg.get('trend', 'N/A')} | Volatility: {reg.get('volatility', 'N/A')} | "
                f"Extension: {reg.get('extension', 'N/A')} | Market: {reg.get('market', 'N/A')}"
            ),
            (
                f"Horizon technical scores — Short (1W): {h_scores.get('short', 'N/A')} | "
                f"Medium (3M): {h_scores.get('medium', 'N/A')} | Long (6-12M): {h_scores.get('long', 'N/A')}"
            ),
        ]

        ind = report.get("indicators") if isinstance(report, dict) else None
        if isinstance(ind, dict):
            def _f(val: Any, spec: str = ".2f") -> str:
                return format(val, spec) if isinstance(val, (int, float)) else "N/A"

            macd_d = ind.get("macd") or {}
            adx_d = ind.get("adx") or {}
            bb_d = ind.get("bollinger") or {}
            vol_d = ind.get("volume") or {}
            lines.append(
                f"RSI(14): {_f(ind.get('rsi_14'))}  |  "
                f"MACD: {_f(macd_d.get('macd_line'), '.4f')} / Signal: {_f(macd_d.get('signal_line'), '.4f')} / "
                f"Hist: {_f(macd_d.get('histogram'), '.4f')} ({macd_d.get('histogram_direction', 'unknown')})"
            )
            lines.append(
                f"ADX(14): {_f(adx_d.get('adx'))} (+DI: {_f(adx_d.get('plus_di'))}, -DI: {_f(adx_d.get('minus_di'))})  |  "
                f"ATR(14): {_f(ind.get('atr_14'))} ({_f(ind.get('atr_pct'))}%)"
            )
            lines.append(
                f"Bollinger — Upper: {_f(bb_d.get('upper'))} | Mid: {_f(bb_d.get('middle'))} | "
                f"Lower: {_f(bb_d.get('lower'))} | %B: {_f(bb_d.get('percent_b'))}"
                + (" (squeeze)" if bb_d.get("is_squeeze") else "")
            )
            lines.append(
                f"Volume — RVOL: {_f(vol_d.get('rvol'))}x | OBV trend: {vol_d.get('obv_trend', 'unknown')} | "
                f"Up/Down ratio: {_f(vol_d.get('up_down_volume_ratio'))}x"
            )

        mas = brief.get("moving_averages") or {}
        if mas:
            ma_bits = []
            for key in ("SMA20", "EMA20", "SMA50", "SMA200"):
                m = mas.get(key)
                if isinstance(m, dict) and isinstance(m.get("value"), (int, float)):
                    side = "above" if m.get("above") else "below"
                    dist_p = m.get("distance_pct")
                    dist_a = m.get("distance_atr")
                    extra = f"{dist_p:+.1f}%" if isinstance(dist_p, (int, float)) else side
                    if isinstance(dist_a, (int, float)):
                        extra += f", {dist_a:+.1f} ATR"
                    ma_bits.append(f"{key} ${m['value']:.2f} ({extra})")
            if ma_bits:
                lines.append("Moving averages: " + " | ".join(ma_bits))

        supports = brief.get("supports") or []
        if supports:
            sup_str = "; ".join(
                f"${s['price']:.2f} ({s['distance_pct']:+.1f}%, {s['label']})" for s in supports[:3]
            )
            lines.append(f"Support levels: {sup_str}")

        resistances = brief.get("resistances") or []
        if resistances:
            res_str = "; ".join(
                f"${r['price']:.2f} ({r['distance_pct']:+.1f}%, {r['label']})" for r in resistances[:3]
            )
            lines.append(f"Resistance levels: {res_str}")

        exp = brief.get("expected_move") or {}
        em1d = exp.get("1d")
        em1w = exp.get("1w")
        if isinstance(em1d, dict) and isinstance(em1w, dict):
            lines.append(
                f"ATR expected move — 1D: ±${em1d['move_abs']:.2f} (±{em1d['move_pct']:.1f}%) | "
                f"1W: ±${em1w['move_abs']:.2f} (±{em1w['move_pct']:.1f}%)"
            )

        inv = brief.get("invalidation_level")
        if isinstance(inv, dict) and isinstance(inv.get("price"), (int, float)):
            lines.append(
                f"{inv.get('label', 'Technical structure invalidation')}: "
                f"${inv['price']:.2f} ({inv.get('distance_pct', 0):+.1f}%)"
            )

        rs = brief.get("relative_strength") or {}
        rs_spy = rs.get("spy")
        if isinstance(rs_spy, dict):
            rs_bits = []
            for lbl, key in (("1M", "rs_1m"), ("3M", "rs_3m"), ("6M", "rs_6m")):
                val = rs_spy.get(key)
                if isinstance(val, (int, float)):
                    rs_bits.append(f"{lbl} {val:+.1f}%")
            if rs_bits:
                lines.append("Relative strength vs SPY: " + ", ".join(rs_bits))

        flags = brief.get("risk_flags") or []
        if flags:
            lines.append(
                "Risk flags: "
                + "; ".join(f"{f.get('label', '')}: {f.get('detail', '')}" for f in flags[:4])
            )

        lines.append(
            "[Use these exact values in your explanation. Frame levels as historical/technical references "
            "(never personalized stop-loss or trade orders). Do NOT repeat the full analysis card. "
            "Answer in 2-3 short paragraphs: first explain what the indicator/level means, "
            "then what the current values show for this stock specifically.]"
        )
        return "\n".join(lines)

    def _build_indicator_context(self, user_message: str, ticker: str) -> str:
        """Fetch live technical values for *ticker* and return a context note
        scoped to the indicators mentioned in the question."""
        # Prefer the cached pure daily technical engine when stock_service is available.
        if self is not None:
            executor = getattr(self, "executor", None)
            stock_service = getattr(executor, "stock_service", None)
            if stock_service is not None and hasattr(stock_service, "get_technical_setup"):
                try:
                    setup = stock_service.get_technical_setup(ticker)
                    if isinstance(setup, dict):
                        formatted = self._format_technical_setup_context(ticker, setup)
                        if formatted:
                            return formatted
                except Exception as exc:
                    print(f"[Agent] Cached technical setup context failed for {ticker}: {exc}")

        try:
            from src.tools.base import is_finite
            from src.tools.technical_analysis import TechnicalAnalysis
            result = TechnicalAnalysis().analyze(ticker)
            if not result or not result.data:
                return ""
            d = result.data

            def _num(key: str, spec: str = ".2f") -> str:
                value = d.get(key)
                return format(value, spec) if is_finite(value) else "N/A"

            # Always include price + MACD block since it's the most common follow-up.
            price = f"${_num('current_price')}" if is_finite(d.get("current_price")) else "N/A"
            change = f"{_num('price_change')}%" if is_finite(d.get("price_change")) else "N/A"
            lines = [
                f"[TECHNICAL DATA for {ticker}]",
                f"Price: {price}  |  Day change: {change}",
            ]

            q = (user_message or "").lower()

            if any(k in q for k in ("macd", "crossover", "signal line", "histogram", "divergence")):
                macd = d.get("macd")
                sig  = d.get("macd_signal")
                if not (is_finite(macd) and is_finite(sig)):
                    status = "N/A"
                elif macd > sig:
                    status = "MACD above its signal line"
                elif macd < sig:
                    status = "MACD below its signal line"
                else:
                    status = "MACD level with its signal line"
                lines.append(
                    f"MACD: {_num('macd', '.4f')}  |  Signal: {_num('macd_signal', '.4f')}  |  "
                    f"Histogram: {_num('macd_hist', '.4f')}  |  Status: {status}"
                )

            if any(k in q for k in ("rsi", "overbought", "oversold")):
                rsi = d.get("rsi")
                state = ""
                if is_finite(rsi):
                    state = " (overbought)" if rsi > 70 else " (oversold)" if rsi < 30 else " (neutral)"
                lines.append(f"RSI: {_num('rsi')}{state}")

            if any(k in q for k in ("stoch", "stochastic")):
                lines.append(f"Stoch %K: {_num('stoch_k')}  |  %D: {_num('stoch_d')}")

            if any(k in q for k in ("adx", "trend strength", "directional")):
                adx = d.get("adx")
                strength = ""
                if is_finite(adx):
                    strength = " (strong trend)" if adx > 25 else " (weak trend)"
                lines.append(
                    f"ADX: {_num('adx')}{strength}  |  +DI: {_num('adx_positive')}  |  -DI: {_num('adx_negative')}"
                )

            if any(k in q for k in ("bollinger", "bb", "band")):
                lines.append(
                    f"Bollinger Bands — Upper: {_num('bb_upper')}  |  Mid: {_num('bb_middle')}  |  Lower: {_num('bb_lower')}"
                )

            if any(k in q for k in ("sma", "ema", "moving average", "golden cross", "death cross")):
                lines.append(
                    f"SMA20: {_num('sma_20')}  |  SMA50: {_num('sma_50')}  |  SMA200: {_num('sma_200')}  |  EMA20: {_num('ema_20')}"
                )

            if any(k in q for k in ("obv", "on-balance", "on balance")):
                lines.append(f"OBV: {_num('obv', '.0f')}")

            if any(k in q for k in ("mfi", "money flow")):
                lines.append(f"MFI: {_num('mfi')}")

            # Always append SMA position flags for context.
            flags = []
            if d.get("above_sma_20") is not None:
                flags.append(f"{'above' if d['above_sma_20'] else 'below'} SMA20")
            if d.get("above_sma_50") is not None:
                flags.append(f"{'above' if d['above_sma_50'] else 'below'} SMA50")
            if d.get("above_sma_200") is not None:
                flags.append(f"{'above' if d['above_sma_200'] else 'below'} SMA200")
            if flags:
                lines.append("Price is " + ", ".join(flags))

            lines.append(
                "[Use these exact values in your explanation. Do NOT repeat the full analysis card. "
                "Answer in 2-3 short paragraphs: first explain what the indicator means, "
                "then what the current values show for this stock specifically.]"
            )
            return "\n".join(lines)
        except Exception as exc:
            print(f"[Agent] Indicator context fetch failed for {ticker}: {exc}")
            return ""

    def _compact_reply_text(self, reply: str, has_analysis_html: bool = False) -> str:
        """Reduce repetitive text and hide internal tool narration in final replies."""
        text = (reply or "").strip()
        if not text:
            return text

        if not has_analysis_html:
            text = re.sub(
                r"\b(?:see|view|check|refer to)\s+(?:the\s+)?(?:full\s+|detailed\s+|analysis\s+|recommendation\s+)*card\s+below[.!]?",
                "An analysis card is not available for this response.",
                text,
                flags=re.IGNORECASE,
            )

        # Remove tool-execution narration that leaks implementation details.
        # Covers: "I ran/called/used/performed ... using/with <tool> ...",
        #         "I ran a quick analysis using get_stock_snapshot ..."
        text = re.sub(
            r"(?:Additionally,\s*)?(?:For your question[^,]*?,\s*)?"
            r"I (?:ran(?: a [^.]+?)? using|called|used|performed(?: a [^.]+?)? (?:using|with)) "
            r"[a-z_A-Z][a-zA-Z_]+"            # tool name token
            r"[^.]*?\.\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"I(?:'ve| have) called (?:the )?[a-z_A-Z][a-zA-Z_]+(?: tool)?\.?(?:\s*Here's what I got:)?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        # Also strip mid-sentence "using <snake_case_tool>" references.
        text = re.sub(
            r"\s+using\s+[a-z][a-z_]{2,}(?=\s|[,.]|$)",
            "",
            text,
            flags=re.IGNORECASE,
        )
        # Strip standalone JSON dumps that occasionally leak through after tool calls.
        text = re.sub(
            r"(?:^|\n)\s*\{\s*\"status\"\s*:\s*.*?\}\s*(?=\n|$)",
            "",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        # Remove filler transition phrases.
        text = re.sub(
            r"Based on (?:the snapshot of [A-Z]{1,6}'s current stock data|the above data),?\s*(?:I can help you better understand[^.]*\.)?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"to provide (?:a snapshot of [^.]+?stock data|an? overview of [^.]+?)\.\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"This information should help you better understand[^.]*\.\s*",
            "",
            text,
            flags=re.IGNORECASE,
        )

        if has_analysis_html:
            # Strip verbatim analysis-card section dumps already shown in the card.
            section_patterns = [
                r"Recommendations:\s.*?(?=(Fundamental Analysis:|Technical Analysis:|Sentiment Analysis:|\n\n|$))",
                r"Fundamental Analysis:\s.*?(?=(Technical Analysis:|Sentiment Analysis:|\n\n|$))",
                r"Technical Analysis:\s.*?(?=(Sentiment Analysis:|\n\n|$))",
                r"Sentiment Analysis:\s.*?(?=(\n\n|$))",
            ]
            for pattern in section_patterns:
                text = re.sub(pattern, "", text, flags=re.IGNORECASE | re.DOTALL)

        # Deduplicate near-identical sentences while preserving paragraph structure.
        seen: set = set()

        def _dedup_paragraph(para: str) -> str:
            sentences = re.split(r"(?<=[.!?])\s+", para)
            out: List[str] = []
            for sentence in sentences:
                clean = sentence.strip()
                if not clean:
                    continue
                norm = re.sub(r"\W+", "", clean).lower()
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                out.append(clean)
            result = " ".join(out).strip()
            return re.sub(r"\s{2,}", " ", result)

        # Split on blank lines to preserve natural paragraph boundaries.
        raw_paras = re.split(r"\n{2,}", text)
        deduped_paras = [_dedup_paragraph(p) for p in raw_paras]
        deduped_paras = [p for p in deduped_paras if p]

        # When an analysis card is already rendered, cap to 3 paragraphs.
        if has_analysis_html and len(deduped_paras) > 3:
            deduped_paras = deduped_paras[:3]

        compact = "\n\n".join(deduped_paras)
        return compact or text

    def _correct_ticker_arg(self, args: Dict, user_message: str) -> Dict:
        """If the LLM's company_name looks mangled vs the original user message,
        replace it with the closest matching token from the user's input."""
        llm_name = (args.get("company_name") or "").upper().strip()
        index_sym = self._parse_index_directive(user_message)
        if index_sym:
            if llm_name != index_sym:
                print(f"[Agent] Corrected ticker arg (index directive): {llm_name!r} -> {index_sym!r}")
                return {**args, "company_name": index_sym}
            return args

        tokens = _TICKER_TOKEN_RE.findall(user_message or "")
        candidates = list(dict.fromkeys(
            t.upper() for t in tokens if t.lower() not in _SKIP_WORDS
        ))
        if not candidates:
            return args
        # If user provided exactly one clear ticker-like token, trust it.
        if len(candidates) == 1 and llm_name != candidates[0]:
            forced = candidates[0]
            print(f"[Agent] Corrected ticker arg (explicit): {llm_name!r} -> {forced!r}")
            return {**args, "company_name": forced}
        # Exact match — LLM got it right
        if llm_name in candidates:
            return args
        if llm_name:
            # 1. Substring match: candidate contains the LLM's guess
            #    e.g. LLM says "CMSA", user typed "CMCSA" → "CMCSA" contains "CMSA"
            #    or LLM says "GSPC", user typed "^GSPC" → "^GSPC" contains "GSPC"
            substr_matches = [c for c in candidates if llm_name in c]
            if substr_matches:
                best = max(substr_matches, key=len)
                print(f"[Agent] Corrected ticker arg (substr): {llm_name!r} -> {best!r}")
                return {**args, "company_name": best}
            # 2. Caret-stripped exact match
            caret_matches = [c for c in candidates if c.startswith("^") and c[1:] == llm_name]
            if caret_matches:
                best = caret_matches[0]
                print(f"[Agent] Corrected ticker arg (caret): {llm_name!r} -> {best!r}")
                return {**args, "company_name": best}
            # 3. Prefix match using first 3 chars
            prefix = llm_name[:3]
            prefix_matches = [
                c for c in candidates
                if c.startswith(prefix) or (c.startswith("^") and c[1:].startswith(prefix))
            ]
            if prefix_matches:
                best = max(prefix_matches, key=len)
                print(f"[Agent] Corrected ticker arg (prefix): {llm_name!r} -> {best!r}")
                return {**args, "company_name": best}
        # 4. No match found — keep original
        return args

    def _extract_explicit_ticker(self, user_message: str) -> str:
        """Extract a single explicit ticker token from user input, if present."""
        index_sym = self._parse_index_directive(user_message)
        if index_sym:
            return index_sym
        tokens = _TICKER_TOKEN_RE.findall(user_message or "")
        candidates = list(dict.fromkeys(
            t.upper() for t in tokens
            if t.lower() not in _SKIP_WORDS and t.upper() not in _TICKER_NOISE
        ))
        if not candidates:
            return ""
        caret_candidates = [c for c in candidates if c.startswith("^")]
        if len(caret_candidates) == 1:
            return caret_candidates[0]
        # If multiple are present, avoid forcing to prevent harming comparison flows.
        if len(candidates) == 1:
            return candidates[0]
        return ""

    def _has_explicit_ticker_tokens(self, user_message: str) -> bool:
        """Return True when the user message contains at least one explicit ticker-like token."""
        if self._parse_index_directive(user_message):
            return True
        # Use strict uppercase ticker pattern to avoid false positives from
        # natural-language words in follow-up questions (e.g., "may").
        tokens = re.findall(
            r'(?<![A-Za-z0-9_^])(?:\^[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,2})?|[A-Z]{2,6}(?:\.[A-Z]{1,2})?)(?![A-Za-z0-9_])',
            user_message or "",
        )
        candidates = [
            t
            for t in tokens
            if t.lower() not in _SKIP_WORDS and t.upper() not in _TICKER_NOISE
        ]
        return bool(candidates)

    @staticmethod
    def _format_empty_result_reply(subject: str = "") -> str:
        return _format_empty_result_reply(subject)

    def _extract_lookup_subject(self, user_message: str) -> str:
        """Extract a company or ticker subject from explanation queries like 'what does MXL do?'."""
        text = (user_message or "").strip()
        if not text:
            return ""
        raw_subject = ""
        for pattern in _LOOKUP_PATTERNS:
            match = pattern.match(text)
            if match:
                raw_subject = match.group(1).strip()
                break
        if not raw_subject:
            return ""

        cleaned = raw_subject.strip(" ?.!,:;\"'")
        cleaned_lower = cleaned.lower()
        if not cleaned or cleaned_lower in _GENERIC_LOOKUP_REFS:
            return ""

        # Strip optional trailing market entity words (stock/company/ticker/share/shares).
        stripped = re.sub(
            r"\s+(?:stock|company|ticker|shares?|inc\.?|corp\.?|ltd\.?|llc|plc)$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip(" ?.!,:;\"'")
        stripped_lower = stripped.lower()
        if not stripped or stripped_lower in _GENERIC_LOOKUP_REFS:
            return ""

        # Ignore metric/timeframe follow-ups about the active stock (e.g., "the 1 month trend", "its P/E").
        if stripped_lower.startswith((
            "its ", "their ", "my ", "our ", "the next ", "the last ",
            "the latest ", "the recent ", "the current ", "the 1 ", "the 5 ", "the 30 ",
        )):
            return ""
        if stripped_lower.startswith(("the ", "a ", "an ")) and stripped_lower.endswith((
            " trend", " price", " ratio", " yield", " margin", " earnings",
            " revenue", " outlook", " thesis", " chart", " history", " news",
            " volume", " ceo", " cfo", " rating", " score",
        )):
            return ""

        article_free = re.sub(r"^(?:the|a|an)\s+", "", stripped_lower).strip()
        if not article_free or article_free in _GENERIC_LOOKUP_REFS:
            return ""
        if article_free in _FINANCIAL_CONCEPT_SUBJECTS or article_free in _SKIP_WORDS:
            return ""
        if len(stripped.split()) > 5:
            return ""

        return re.sub(r"^(?:the|a|an)\s+", "", stripped, flags=re.IGNORECASE).strip()

    def _is_clearly_out_of_scope(self, user_message: str, context_ticker: str = "") -> bool:
        """Return True for clearly unrelated everyday requests with no stock/company framing."""
        text = (user_message or "").strip()
        if not text:
            return False
        if _GREETING_RE.match(text):
            return False
        if self._parse_index_directive(text):
            return False
        if re.search(r"(?<![A-Za-z0-9_^])\^[A-Za-z0-9]{1,8}", text):
            return False
        if _MARKET_SCOPE_RE.search(text):
            return False
        if context_ticker and re.search(
            r"\b(it|its|this stock|the stock|this company|the company|this ticker)\b",
            text,
            re.IGNORECASE,
        ):
            return False

        lookup_subject = self._extract_lookup_subject(text)
        if lookup_subject and not _OUT_OF_SCOPE_TOPIC_RE.search(lookup_subject):
            return False

        return bool(_OUT_OF_SCOPE_TOPIC_RE.search(text))

    def _is_general_financial_concept_question(self, user_message: str) -> bool:
        """Return True for textbook financial concept questions like 'what is RSI?' or 'what is VWAP?'."""
        text = (user_message or "").strip()
        if not text:
            return False
        if re.search(
            r"\b(its|their|this stock|the stock|this company|the company|this ticker|the ticker)\b",
            text,
            re.IGNORECASE,
        ):
            return False
        match = _FINANCIAL_CONCEPT_QUESTION_RE.fullmatch(text)
        if not match:
            return False
        phrase = " ".join(match.group(1).strip(" ?.!,:;\"'").lower().split())
        if not phrase or phrase not in _FINANCIAL_CONCEPT_SUBJECTS:
            return False
        tokens = re.findall(
            r"(?<![A-Za-z0-9_^])(?:\^[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,2})?|[A-Z]{2,6}(?:\.[A-Z]{1,2})?)(?![A-Za-z0-9_])",
            text,
        )
        phrase_words = set(re.findall(r"[a-z0-9]+", phrase))
        for tok in tokens:
            if tok.lower() in _SKIP_WORDS or tok.upper() in _TICKER_NOISE:
                continue
            if tok.lower() not in phrase_words:
                return False
        return True

    def _select_analyze_ticker(
        self,
        *,
        user_message: str,
        reply: str,
        analysis_html: str,
        canned_reply: bool,
        active_ticker: str,
    ) -> str:
        """Return an uppercase public ticker for an inline Analyze CTA, or '' when inapplicable."""
        if analysis_html or canned_reply:
            return ""
        ticker = (active_ticker or "").upper().strip()
        if not ticker or ticker.startswith("^"):
            return ""
        if is_transient_error_reply(reply):
            return ""
        if _GREETING_RE.match((user_message or "").strip()):
            return ""
        if self._is_general_financial_concept_question(user_message):
            return ""
        return ticker

    def _looks_like_search_punt(self, reply: str) -> bool:
        """Return True when the LLM asks permission to search or punts due to missing info."""
        text = (reply or "").strip()
        if not text:
            return False
        return any(pattern.search(text) for pattern in _SEARCH_PUNT_PATTERNS)

    def _has_market_framing(
        self,
        user_message: str,
        lookup_subject: str,
        resolved_ticker: str,
    ) -> bool:
        if resolved_ticker:
            return True
        if _MARKET_SCOPE_RE.search(user_message or ""):
            return True
        if re.search(r"\bwhat\s+does\s+.+?\s+do\b", user_message or "", re.IGNORECASE):
            return True
        if self._has_explicit_ticker_tokens(user_message):
            return True
        return False

    def _prefetch_company_lookup(
        self,
        *,
        user_message: str,
        lookup_subject: str,
        initial_context_ticker: str,
        current_context_ticker: str,
        tool_updates: List[str],
        tool_context: List[str],
        citations: List[Dict[str, str]],
        turn_state: Dict[str, Any],
    ) -> tuple[Dict[str, Any] | None, str]:
        """Pre-fetch resolve_ticker + snapshot (and web_search if needed) for company lookup queries.

        Returns (early_response_or_None, updated_context_ticker).
        """
        resolve_arg = self._extract_explicit_ticker(user_message) or lookup_subject
        try:
            res_str, res_label = self.executor.execute(
                "resolve_ticker", {"company_name": resolve_arg}
            )
        except Exception as exc:
            logger.warning("Pre-fetch resolve_ticker failed for %r: %s", resolve_arg, exc)
            return None, current_context_ticker

        if not isinstance(res_str, str):
            return None, current_context_ticker

        turn_state["lookup_prefetched"] = True
        turn_state["lookup_subject"] = lookup_subject
        turn_state["resolved_attempted"] = True
        turn_state["resolved_result_str"] = res_str
        tool_updates.append(res_label)

        try:
            res_data = json.loads(res_str)
        except Exception:
            res_data = None

        if (
            isinstance(res_data, dict)
            and not res_data.get("error")
            and isinstance(res_data.get("ticker"), str)
            and res_data["ticker"].strip()
        ):
            resolved = res_data["ticker"].upper().strip()
            company_name = (res_data.get("company_name") or "").strip()
            current_context_ticker = resolved
            turn_state["resolved_ticker"] = resolved
            turn_state["resolved_company_name"] = company_name
            tool_context.append(f"[Tool result for resolve_ticker]\n{res_str}\n")

            snapshot_data = None
            try:
                snap_str, snap_label = self.executor.execute(
                    "get_stock_snapshot", {"ticker": resolved}
                )
                if isinstance(snap_str, str):
                    turn_state["snapshot_attempted"] = True
                    turn_state["snapshot_result_str"] = snap_str
                    tool_updates.append(snap_label)
                    tool_context.append(f"[Tool result for get_stock_snapshot]\n{snap_str}\n")
                    try:
                        parsed_snap = json.loads(snap_str)
                    except Exception:
                        parsed_snap = None
                    if isinstance(parsed_snap, dict) and not parsed_snap.get("error"):
                        snapshot_data = parsed_snap
                        turn_state["snapshot_data"] = parsed_snap
                        if (
                            isinstance(parsed_snap.get("company_name"), str)
                            and parsed_snap["company_name"].strip()
                        ):
                            company_name = parsed_snap["company_name"].strip()
                            turn_state["resolved_company_name"] = company_name
            except Exception as exc:
                logger.warning("Pre-fetch get_stock_snapshot failed for %s: %s", resolved, exc)

            business_summary = (
                snapshot_data.get("business_summary").strip()
                if isinstance(snapshot_data, dict)
                and isinstance(snapshot_data.get("business_summary"), str)
                else ""
            )
            if not business_summary:
                name_part = (
                    f" {company_name}"
                    if company_name and company_name.upper() != resolved.upper()
                    else ""
                )
                web_query = f"{resolved}{name_part} stock company business overview"
                try:
                    web_str, web_label = self.executor.execute(
                        "web_search", {"query": web_query}
                    )
                    if isinstance(web_str, str):
                        turn_state["web_search_attempted"] = True
                        turn_state["web_search_result_str"] = web_str
                        tool_updates.append(web_label)
                        try:
                            web_data = json.loads(web_str)
                        except Exception:
                            web_data = None
                        web_results = (
                            [
                                item for item in web_data["results"]
                                if isinstance(item, dict) and (item.get("title") or item.get("snippet"))
                            ]
                            if isinstance(web_data, dict) and isinstance(web_data.get("results"), list)
                            else []
                        )
                        turn_state["web_search_results"] = web_results
                        citations.extend(self._extract_citations("web_search", web_str))
                        tool_context.append(f"[Tool result for web_search]\n{web_str}\n")
                except Exception as exc:
                    logger.warning("Pre-fetch web_search failed for %r: %s", web_query, exc)

            tool_context.append(
                f"[SYSTEM NOTE: Live data for {resolved} has already been fetched above. "
                "Answer the user's question directly and concisely in HTML without repeating "
                "resolve_ticker or get_stock_snapshot.]"
            )
            return None, current_context_ticker

        # resolve_ticker did not resolve cleanly -> pre-fetch web_search
        web_query = f"{lookup_subject} stock company"
        try:
            web_str, web_label = self.executor.execute("web_search", {"query": web_query})
        except Exception as exc:
            logger.warning("Pre-fetch web_search failed for %r: %s", web_query, exc)
            return None, current_context_ticker

        if not isinstance(web_str, str):
            return None, current_context_ticker

        turn_state["web_search_attempted"] = True
        turn_state["web_search_result_str"] = web_str
        tool_updates.append(web_label)

        try:
            web_data = json.loads(web_str)
        except Exception:
            web_data = None

        has_web_error = isinstance(web_data, dict) and bool(web_data.get("error"))
        web_results = (
            [
                item for item in web_data["results"]
                if isinstance(item, dict) and (item.get("title") or item.get("snippet"))
            ]
            if isinstance(web_data, dict) and isinstance(web_data.get("results"), list)
            else []
        )
        turn_state["web_search_results"] = web_results

        has_market_framing = self._has_market_framing(user_message, lookup_subject, "")

        if web_results:
            combined_web_text = " ".join(
                f"{item.get('title', '')} {item.get('snippet', '')}" for item in web_results
            )
            if not has_market_framing and not _BUSINESS_EVIDENCE_RE.search(combined_web_text):
                citations.clear()
                return (
                    {
                        "tool_updates": tool_updates,
                        "reply": _OUT_OF_SCOPE_REPLY,
                        "analysis_html": "",
                        "last_analyzed_ticker": initial_context_ticker,
                    },
                    initial_context_ticker,
                )

            citations.extend(self._extract_citations("web_search", web_str))
            tool_context.append(f"[Tool result for web_search]\n{web_str}\n")
            tool_context.append(
                "[SYSTEM NOTE: Web search results have already been fetched above. "
                "Answer the user's question directly and concisely in HTML without calling "
                "resolve_ticker or web_search again.]"
            )
            return None, current_context_ticker

        if not has_web_error and isinstance(web_data, dict):
            if has_market_framing or lookup_subject:
                return (
                    {
                        "tool_updates": tool_updates,
                        "reply": _format_empty_result_reply(lookup_subject),
                        "analysis_html": "",
                        "last_analyzed_ticker": current_context_ticker,
                    },
                    current_context_ticker,
                )
            return (
                {
                    "tool_updates": tool_updates,
                    "reply": _OUT_OF_SCOPE_REPLY,
                    "analysis_html": "",
                    "last_analyzed_ticker": initial_context_ticker,
                },
                initial_context_ticker,
            )

        return None, current_context_ticker

    def _recover_from_search_punt(
        self,
        *,
        user_message: str,
        initial_context_ticker: str,
        current_context_ticker: str,
        model_key: str,
        tool_updates: List[str],
        citations: List[Dict[str, str]],
        turn_state: Dict[str, Any],
    ) -> tuple[str, str, bool]:
        """Autonomously resolve, snapshot, and/or web-search when the LLM punts on a reply.

        Returns (reply_html, updated_context_ticker, is_canned_exact_reply).
        """
        lookup_subject = self._extract_lookup_subject(user_message)
        explicit_ticker = self._extract_explicit_ticker(user_message)
        resolved_ticker = turn_state.get("resolved_ticker") or ""
        company_name = turn_state.get("resolved_company_name") or ""
        snapshot_data = turn_state.get("snapshot_data")
        web_results = list(turn_state.get("web_search_results") or [])

        subject = lookup_subject or explicit_ticker or resolved_ticker
        if not subject and current_context_ticker:
            subject = current_context_ticker

        # 1) Resolve subject if not already attempted this turn.
        if subject and not turn_state.get("resolved_attempted") and not resolved_ticker:
            try:
                res_str, label = self.executor.execute("resolve_ticker", {"company_name": subject})
                tool_updates.append(label)
                turn_state["resolved_attempted"] = True
                res_data = json.loads(res_str)
                if (
                    isinstance(res_data, dict)
                    and not res_data.get("error")
                    and isinstance(res_data.get("ticker"), str)
                    and res_data["ticker"].strip()
                ):
                    resolved_ticker = res_data["ticker"].upper().strip()
                    company_name = (res_data.get("company_name") or "").strip()
                    current_context_ticker = resolved_ticker
                    turn_state["resolved_ticker"] = resolved_ticker
                    turn_state["resolved_company_name"] = company_name
            except Exception as exc:
                logger.warning("Punt recovery resolve_ticker failed for %r: %s", subject, exc)

        # 2) Fetch snapshot for resolved ticker if not already fetched.
        if resolved_ticker and not turn_state.get("snapshot_attempted"):
            try:
                snap_str, label = self.executor.execute("get_stock_snapshot", {"ticker": resolved_ticker})
                tool_updates.append(label)
                turn_state["snapshot_attempted"] = True
                snap_data = json.loads(snap_str)
                if isinstance(snap_data, dict) and not snap_data.get("error"):
                    snapshot_data = snap_data
                    turn_state["snapshot_data"] = snap_data
                    if isinstance(snap_data.get("company_name"), str) and snap_data["company_name"].strip():
                        company_name = snap_data["company_name"].strip()
                        turn_state["resolved_company_name"] = company_name
            except Exception as exc:
                logger.warning("Punt recovery get_stock_snapshot failed for %s: %s", resolved_ticker, exc)

        business_summary = (
            (snapshot_data.get("business_summary") or "").strip()
            if isinstance(snapshot_data, dict) and isinstance(snapshot_data.get("business_summary"), str)
            else ""
        )

        # 3) Run web_search automatically if snapshot summary is absent and we haven't searched yet.
        if not business_summary and not turn_state.get("web_search_attempted"):
            if resolved_ticker:
                name_part = (
                    f" {company_name}"
                    if company_name and company_name.upper() != resolved_ticker.upper()
                    else ""
                )
                query = f"{resolved_ticker}{name_part} stock company business overview"
            elif subject:
                query = f"{subject} stock company"
            else:
                query = (user_message or "").strip()

            if query:
                try:
                    web_str, label = self.executor.execute("web_search", {"query": query})
                    tool_updates.append(label)
                    turn_state["web_search_attempted"] = True
                    new_citations = self._extract_citations("web_search", web_str)
                    web_data = json.loads(web_str)
                    if isinstance(web_data, dict) and isinstance(web_data.get("results"), list):
                        web_results = [
                            item for item in web_data["results"]
                            if isinstance(item, dict) and (item.get("title") or item.get("snippet"))
                        ]
                        turn_state["web_search_results"] = web_results
                    if web_results:
                        citations.extend(new_citations)
                except Exception as exc:
                    logger.warning("Punt recovery web_search failed for %r: %s", query, exc)

        has_market_framing = self._has_market_framing(user_message, lookup_subject, resolved_ticker)

        # 4) Decide final reply from gathered evidence.
        if business_summary or web_results:
            if not resolved_ticker and not has_market_framing:
                combined_web_text = " ".join(
                    f"{item.get('title', '')} {item.get('snippet', '')}" for item in web_results
                )
                if not _BUSINESS_EVIDENCE_RE.search(combined_web_text):
                    citations.clear()
                    return _OUT_OF_SCOPE_REPLY, initial_context_ticker, True

            context_lines: List[str] = []
            if isinstance(snapshot_data, dict) and business_summary:
                context_lines.append(
                    f"Company: {company_name or resolved_ticker} ({resolved_ticker})"
                )
                if snapshot_data.get("sector"):
                    context_lines.append(f"Sector: {snapshot_data['sector']}")
                if snapshot_data.get("industry"):
                    context_lines.append(f"Industry: {snapshot_data['industry']}")
                if snapshot_data.get("price") is not None:
                    context_lines.append(
                        f"Price: {snapshot_data['price']} {snapshot_data.get('currency') or 'USD'}"
                    )
                context_lines.append(f"Business Summary: {business_summary}")
            if web_results:
                context_lines.append("Web Search Results:")
                for item in web_results[:3]:
                    title = (item.get("title") or "").strip()
                    snippet = (item.get("snippet") or "").strip()
                    context_lines.append(f"- {title}: {snippet}")

            synth_prompt = (
                f"[SYSTEM]\nAnswer the user's question directly and concisely in HTML "
                f"(<b>, <br>, <ul><li>) using ONLY the facts below. "
                f"Do NOT ask permission to search or offer to perform a web search.\n"
                f"[User]\n{user_message}\n"
                f"[Facts]\n" + "\n".join(context_lines) + "\n[Assistant]"
            )
            synthesized = ""
            try:
                raw_synth = self.llm.generate_raw(synth_prompt, model_key)
                if isinstance(raw_synth, str):
                    synthesized = _TOOL_CALL_RE.sub("", _strip_thought_blocks(raw_synth)).strip()
            except Exception:
                synthesized = ""

            if synthesized and not self._looks_like_search_punt(synthesized):
                return synthesized, current_context_ticker, False

            # Deterministic HTML fallback so a punt can never leak through.
            if isinstance(snapshot_data, dict) and business_summary:
                header_name = html.escape(company_name or resolved_ticker or subject)
                ticker_badge = (
                    f" ({html.escape(resolved_ticker)})"
                    if resolved_ticker and resolved_ticker.upper() not in (company_name or "").upper()
                    else ""
                )
                meta_bits = [
                    html.escape(val.strip())
                    for val in (snapshot_data.get("sector"), snapshot_data.get("industry"))
                    if isinstance(val, str) and val.strip()
                ]
                meta = f" — {' / '.join(meta_bits)}" if meta_bits else ""
                return (
                    f"<b>{header_name}{ticker_badge}</b>{meta}<br>{html.escape(business_summary)}",
                    current_context_ticker,
                    False,
                )

            heading = html.escape(company_name or resolved_ticker or subject or "Summary")
            bullets: List[str] = []
            for item in web_results[:2]:
                title = (item.get("title") or "").strip()
                snippet = (item.get("snippet") or "").strip()
                if title and snippet:
                    bullets.append(f"<li><b>{html.escape(title)}</b>: {html.escape(snippet)}</li>")
                elif snippet:
                    bullets.append(f"<li>{html.escape(snippet)}</li>")
                elif title:
                    bullets.append(f"<li><b>{html.escape(title)}</b></li>")
            if bullets:
                return f"<b>{heading}</b><br><ul>{''.join(bullets)}</ul>", current_context_ticker, False

        # 5) Nothing usable from snapshot profile or web search.
        in_scope = bool(
            has_market_framing or lookup_subject or initial_context_ticker
        )
        if in_scope:
            display_subject = resolved_ticker or subject
            return _format_empty_result_reply(display_subject), current_context_ticker, True

        citations.clear()
        return _OUT_OF_SCOPE_REPLY, initial_context_ticker, True
