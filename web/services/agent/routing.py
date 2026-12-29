"""Scope and intent classification helpers for AgentService."""
from __future__ import annotations

import re

from .patterns import (
    _BARE_BUY_OR_POSTURE_RE,
    _COMPARISON_SIGNAL_RE,
    _DIRECT_ANALYSIS_NON_TARGETS,
    _DIRECT_ANALYSIS_PREFIXED_RE,
    _DIRECT_ANALYSIS_PRONOUNS,
    _DIRECT_ANALYSIS_RE,
    _FINANCIAL_CONCEPT_QUESTION_RE,
    _FINANCIAL_CONCEPT_SUBJECTS,
    _GENERIC_LOOKUP_REFS,
    _GREETING_RE,
    _HORIZON_DETAIL_RE,
    _INDICATOR_RE,
    _LOOKUP_PATTERNS,
    _MARKET_ANCHOR_RE,
    _MARKET_DOING_SKIP_TARGETS,
    _MARKET_LOOKUP_REJECT_RE,
    _MARKET_NON_TICKER_ABBREVS,
    _MARKET_SCOPE_RE,
    _NON_COMPARISON_IDIOM_RE,
    _OUT_OF_SCOPE_TOPIC_RE,
    _POSSESSIVE_NON_COMPANY_WORDS,
    _SKIP_WORDS,
    _TICKER_NOISE,
)


class AgentRoutingMixin:
    """Mixin providing query scope, intent, and subject extraction classifiers."""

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

    def _looks_like_symbol_only_request(self, user_message: str) -> bool:
        """Treat bare ticker-style prompts (e.g. AAPL) as direct analysis requests."""
        text = (user_message or "").strip()
        if not text or " " in text or _GREETING_RE.match(text):
            return False

        upper = text.upper()
        if upper in _TICKER_NOISE or upper.lower() in _SKIP_WORDS:
            return False

        return bool(re.fullmatch(r"\^?[A-Z0-9\.-]{1,10}", upper))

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
        """Detect explicit two-stock comparison requests while ignoring binary market idioms."""
        text = (user_message or "").strip()
        if not text:
            return False
        sanitized = _NON_COMPARISON_IDIOM_RE.sub(" ", text)
        return bool(_COMPARISON_SIGNAL_RE.search(sanitized))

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

        # Reject broad-market / volume / breadth metric phrases so they never enter company lookup.
        if _MARKET_LOOKUP_REJECT_RE.search(cleaned_lower) or cleaned_lower.endswith("looking like"):
            return ""

        article_free = re.sub(r"^(?:the|a|an)\s+", "", stripped_lower).strip()
        if not article_free or article_free in _GENERIC_LOOKUP_REFS:
            return ""
        if article_free in _FINANCIAL_CONCEPT_SUBJECTS or article_free in _SKIP_WORDS:
            return ""
        if len(stripped.split()) > 5:
            return ""

        return re.sub(r"^(?:the|a|an)\s+", "", stripped, flags=re.IGNORECASE).strip()

    def _is_bare_buy_or_posture_question(self, user_message: str) -> bool:
        """Return True for bare directional questions like 'Is it a good day to buy?' without market noun."""
        text = (user_message or "").strip()
        if not text:
            return False
        if _MARKET_ANCHOR_RE.search(text):
            return False
        return bool(_BARE_BUY_OR_POSTURE_RE.search(text))

    def _has_explicit_security_reference(self, user_message: str) -> bool:
        """Return True when the prompt names an explicit stock/ETF/index symbol."""
        text = (user_message or "").strip()
        if not text:
            return False
        if self._parse_index_directive(text):
            return True
        if re.search(r"(?<![A-Za-z0-9_^])\^[A-Za-z0-9]{1,8}", text):
            return True

        # Strict uppercase ticker symbols (e.g. SPY, QQQ, AAPL, NVDA, MSFT, XLK)
        upper_tokens = re.findall(
            r"(?<![A-Za-z0-9_^])([A-Z]{2,6}(?:\.[A-Z]{1,2})?)(?![A-Za-z0-9_])",
            text,
        )
        for tok in upper_tokens:
            if (
                tok.lower() in _SKIP_WORDS
                or tok in _TICKER_NOISE
                or tok in _MARKET_NON_TICKER_ABBREVS
            ):
                continue
            return True

        # Possessive company name (e.g. "Nvidia's trading volume", "Apple's volume")
        for poss in re.findall(r"\b([A-Za-z]{2,})['’]s\b", text):
            if poss.lower() not in _POSSESSIVE_NON_COMPANY_WORDS:
                return True

        # Single-security "How is <entity> doing?" where <entity> is not a market phrase
        doing_m = re.fullmatch(
            r"\s*how(?:'s|’s|\s+is|\s+are)\s+(.+?)\s+doing(?:\s+today)?\s*[?.!]*\s*",
            text,
            re.IGNORECASE,
        )
        if doing_m:
            target = doing_m.group(1).strip(" ?.!,:;\"'").lower()
            if target and target not in _MARKET_DOING_SKIP_TARGETS:
                return True

        return False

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
