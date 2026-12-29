"""Shared regex patterns, keyword sets, and static replies for AgentService."""
from __future__ import annotations

import html
import re

MAX_TOOL_ITERATIONS = 5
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


_COMPARISON_SIGNAL_RE = re.compile(
    r'\b(compare|vs\.?|versus|against|better than|worse than|compared to|between|'
    r'should i buy|which is better|which one|or)\b',
    re.IGNORECASE,
)
_NON_COMPARISON_IDIOM_RE = re.compile(
    r'\b('
    r'long\s+or\s+short|short\s+or\s+long|'
    r'up\s+or\s+down|down\s+or\s+up|'
    r'heavy\s+or\s+light|light\s+or\s+heavy|'
    r'bullish\s+or\s+bearish|bearish\s+or\s+bullish|'
    r'broad\s+or\s+just\s+tech|broad\s+or\s+narrow|narrow\s+or\s+broad|'
    r'green\s+or\s+red|red\s+or\s+green|'
    r'leading\s+or\s+lagging|lagging\s+or\s+leading|'
    r'open\s+or\s+closed|closed\s+or\s+open|'
    r'risk[-\s]?on\s+or\s+risk[-\s]?off|risk[-\s]?off\s+or\s+risk[-\s]?on|'
    r'defensive\s+or\s+cyclical|cyclical\s+or\s+defensive|'
    r'buy\s+or\s+sell|buyers\s+or\s+sellers|rising\s+or\s+falling'
    r')\b',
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
    # Broad market / pulse words that must never be injected as ticker hints
    'doing', 'trading', 'looking', 'short', 'rally', 'selloff', 'sectors', 'sector',
    'breadth', 'futures', 'bullish', 'bearish', 'green', 'red', 'moving', 'leading',
    'lagging', 'heavy', 'light', 'buyers', 'sellers', 'conviction', 'stocks',
    'markets', 'indices', 'vix', 'yield', 'yields', 'rates', 'session', 'todays',
    'premarket', 'afterhours', 'weekend', 'holiday', 'broad', 'narrow', 'tech',
    'defensive', 'cyclical',
}
_TICKER_NOISE = {
    'P', 'E', 'PE', 'EPS', 'RSI', 'MACD', 'ADX', 'MFI', 'SMA', 'EMA', 'BB',
    'ATR', 'OBV', 'ROI', 'ROE', 'ROA', 'PCT', 'USD', 'N/A', 'PEG', 'IPO',
}
_MARKET_NON_TICKER_ABBREVS = {
    'US', 'USA', 'SP', 'ET', 'EST', 'EDT', 'AM', 'PM', 'GDP', 'CPI', 'FOMC',
    'FED', 'NYSE', 'NASDAQ', 'DOW', 'ETF', 'ETFS', 'RVOL', 'YTD', 'QTD', 'MTD',
    'TNX', 'VIX',
}
_MARKET_DOING_SKIP_TARGETS = {
    'it', 'this', 'that', 'the market', 'market', 'the stock market', 'stock market',
    'us market', 'the us market', 'u.s. market', 'the u.s. market',
    'markets', 'the markets', 'stocks', 'us stocks', 'wall street',
    'equities', 'the broad market', 'broad market', 'indices', 'the indices',
    'the economy',
}
_MARKET_LOOKUP_REJECT_RE = re.compile(
    r'\b('
    r'trading\s+volume|market\s+volume|today(?:[\'’]s|s)?\s+(?:trading\s+)?volume|'
    r'volume\s+looking|the\s+market|stock\s+market|market\s+doing|market\s+breadth|'
    r'market\s+pulse|market\s+update|market\s+posture|market\s+regime|market\s+sentiment|'
    r'moving\s+the\s+market|driving\s+the\s+market|happening\s+(?:in|with|to)\s+the\s+market|'
    r'sectors?|vix|treasury\s+yield|10y\s+yield|bond\s+yields?|wall\s+street'
    r')\b',
    re.IGNORECASE,
)
_MARKET_DISCLAIMER = "Educational market regime analysis, not personalized investment advice."
_MARKET_ANCHOR_RE = re.compile(
    r"\b(the\s+market|stock\s+market|markets|stocks|equities|wall\s+street|"
    r"broad\s+market|overall\s+market|us\s+market|u\.s\.\s+market|indices|"
    r"s&p\s*500|s&p|nasdaq|dow\s+jones|dow|russell\s*2000|russell|"
    r"today['’]?s\s+market|market\s+today)\b",
    re.IGNORECASE,
)
_BARE_BUY_OR_POSTURE_RE = re.compile(
    r"^\s*(?:"
    r"(?:is\s+it|is\s+today|today\s+is)?\s*(?:a\s+)?good\s+(?:day|time)\s+to\s+"
    r"(?:buy|sell|long|short|go\s+long|go\s+short|long\s+or\s+short|short\s+or\s+long|buy\s+or\s+sell|trade|invest)"
    r"(?:\s+(?:today|right\s+now|now))?|"
    r"should\s+i\s+(?:buy|sell|long|short|go\s+long|go\s+short|buy\s+or\s+sell|long\s+or\s+short)"
    r"(?:\s+(?:today|right\s+now|now))?|"
    r"(?:long\s+or\s+short|short\s+or\s+long|bullish\s+or\s+bearish|bearish\s+or\s+bullish)"
    r"(?:\s+(?:today|right\s+now|now))?"
    r")\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_POSSESSIVE_NON_COMPANY_WORDS = {
    "today", "market", "week", "month", "year", "session", "it", "that",
    "what", "who", "how", "where", "there", "here", "let", "fed", "us",
}
_SHORTING_INTENT_RE = re.compile(r"\b(short|shorting|short[-\s]?sell(?:ing)?)\b", re.IGNORECASE)
_TOOL_NARRATION_STALL_RE = re.compile(
    r"(?:"
    r"\b(?:please\s+wait|one\s+moment|just\s+a\s+moment|hold\s+on|hang\s+tight|bear\s+with\s+me)\b"
    r"|"
    r"^\s*(?:sure[,!.]?\s+|okay[,!.]?\s+|ok[,!.]?\s+)?"
    r"(?:i['’]m|i\s+am|let\s+me|i['’]ll|i\s+will)\s+"
    r"(?:getting|get|fetching|fetch|pulling|pull|checking|check|looking\s+up|look\s+up|running|run|gathering|gather)\s+"
    r"(?:a\s+|the\s+|some\s+)?(?:quick\s+)?(?:live\s+)?(?:snapshot|data|info|information|price|quote|analysis|details|numbers|update|news|chart|metrics)\b"
    r")",
    re.IGNORECASE,
)
_IMPERATIVE_DIRECTIVE_RE = re.compile(
    r"^\s*(?:<[^>]+>\s*)*"
    r"(?:"
    r"(?:yes|no)[,!]?\s+(?:it(?:'s|’s|\s+is)\s+a\s+good\s+day\s+to\s+)?"
    r"(?:buy|sell|short|go\s+long|go\s+short)\b"
    r"|"
    r"(?:buy|sell|short|go\s+long|go\s+short)\s+"
    r"(?:now|immediately|today|the\s+market|stocks|everything|aggressively)\b"
    r")[^.!?\n]*[.!?]?\s*",
    re.IGNORECASE,
)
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
