"""Reply post-processing, citation extraction, and follow-up rewriting helpers."""
from __future__ import annotations

import json
import re
from typing import Dict, List

from src.tools.web_search import normalize_result_url

from ..agent_prompts import is_transient_error_reply
from .patterns import _GREETING_RE


class AgentPostprocessMixin:
    """Mixin for compacting replies, extracting citations, and selecting follow-up actions."""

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

        elif tool_name == "get_market_pulse":
            for item in data.get("headlines", [])[:3]:
                if not isinstance(item, dict):
                    continue
                url = normalize_result_url((item.get("url") or "").strip())
                title = (item.get("headline") or item.get("title") or "Market News").strip()
                source = (item.get("source") or "Market News").strip()
                if url:
                    citations.append({"title": title, "url": url, "source": source})

        return citations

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
