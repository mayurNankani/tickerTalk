"""Broad-market pulse query classification and orchestration helpers."""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Any, Dict, List, Optional

from ..agent_prompts import is_transient_error_reply
from .patterns import (
    _GREETING_RE,
    _MARKET_ANCHOR_RE,
    _SHORTING_INTENT_RE,
    _TOOL_CALL_RE,
)
from .tool_call_parser import _strip_thought_blocks

logger = logging.getLogger(__name__)


class AgentMarketPulseMixin:
    """Mixin handling broad-market regime query classification and pulse execution."""

    def _classify_market_query(
        self,
        user_message: str,
        active_scope: str = "",
        context_ticker: str = "",
    ) -> Optional[str]:
        """Classify general US market queries into focus ('pulse'|'volume'|'posture'|'sectors') or None."""
        text = (user_message or "").strip()
        if not text or _GREETING_RE.match(text):
            return None
        if self._parse_index_directive(text):
            return None
        if re.search(r"(?<![A-Za-z0-9_^])\^[A-Za-z0-9]{1,8}", text):
            return None
        if re.match(
            r"^\s*(?:please\s+)?(?:run\s+(?:a\s+|an\s+)?)?(?:full\s+)?analy[sz]e\b",
            text,
            re.IGNORECASE,
        ):
            return None
        if self._has_explicit_security_reference(text):
            return None
        if self._is_general_financial_concept_question(text):
            return None

        lowered = text.lower()
        scope = (active_scope or "").strip().lower()
        has_market_anchor = bool(_MARKET_ANCHOR_RE.search(lowered))

        # Preserve single-stock pronoun follow-ups unless the prompt explicitly mentions the market.
        if not has_market_anchor and re.search(
            r"\b(this stock|the stock|that stock|this company|the company|this ticker|its\s+)\b",
            lowered,
        ):
            return None

        # 1. Sector leadership & breadth
        if re.search(
            r"\b(?:"
            r"(?:which|what)\s+sectors?|"
            r"sectors?\s+(?:are\s+)?(?:leading|lagging|up|down|green|red|outperforming|underperforming|winning|losing|strong|weak)|"
            r"(?:leading|lagging|top|worst|best)\s+sectors?|"
            r"sector\s+(?:breadth|rotation|performance|leaders|laggards|leadership|breakdown|summary)|"
            r"market\s+breadth|"
            r"breadth\s+(?:today|looking|right\s+now)|"
            r"is\s+(?:this|the)\s+(?:rally|move|selloff|market)\s+(?:broad|narrow)|"
            r"broad\s+or\s+(?:just\s+tech|narrow)|"
            r"defensives?\s+(?:vs\.?|versus|or)\s+cyclicals?|"
            r"cyclicals?\s+(?:vs\.?|versus|or)\s+defensives?"
            r")\b",
            lowered,
        ):
            return "sectors"

        # 2. Trading volume & participation
        if re.search(
            r"\b(?:"
            r"today['’]?s?\s+trading\s+volume|"
            r"trading\s+volume|"
            r"market\s+volume|"
            r"market\s+participation|"
            r"volume\s+(?:looking\s+like|today|right\s+now|heavy\s+or\s+light|light\s+or\s+heavy)|"
            r"is\s+(?:today['’]?s?\s+)?(?:trading\s+)?volume\s+(?:heavy|light|high|low|normal|elevated|strong|weak)|"
            r"(?:buyers|sellers)\s+(?:showing\s+)?conviction|"
            r"(?:buying|selling|volume)\s+conviction"
            r")\b",
            lowered,
        ):
            return "volume"
        if scope == "market" and re.search(r"\b(volume|rvol|participation)\b", lowered):
            return "volume"

        # 3. Directional posture ("buy", "long or short", "bullish or bearish")
        if has_market_anchor and re.search(
            r"\b(?:"
            r"good\s+(?:day|time)\s+to\s+(?:buy|sell|long|short|go\s+long|go\s+short|trade|invest)|"
            r"should\s+i\s+(?:buy|sell|long|short|go\s+long|go\s+short)|"
            r"long\s+or\s+short|short\s+or\s+long|go\s+long|go\s+short|"
            r"short\s+the\s+market|buy\s+the\s+market|"
            r"bullish\s+or\s+bearish|bearish\s+or\s+bullish|bullish|bearish|"
            r"risk[-\s]?on|risk[-\s]?off|posture|regime|safe\s+to\s+buy|buy\s+the\s+dip"
            r")\b",
            lowered,
        ):
            return "posture"

        if self._is_bare_buy_or_posture_question(text):
            # PRD Decision #2: if a stock is active and we are not in market scope,
            # stay in stock scope (and inject a 1-line broad market backdrop).
            if context_ticker and scope != "market":
                return None
            return "posture"

        # 4. General market pulse / daily snapshot / off-hours / catalysts
        if re.search(
            r"(?:"
            r"\bhow(?:'s|’s|\s+is|\s+are)\s+(?:the\s+)?(?:us\s+|u\.s\.\s+|stock\s+|broad\s+|overall\s+)?(?:market|markets|stocks|equities|wall\s+street)\b|"
            r"\b(?:market\s+(?:update|pulse|summary|overview|recap|snapshot|status|check|news|headlines|today|right\s+now)|today['’]?s?\s+market|daily\s+market)\b|"
            r"\b(?:are\s+stocks|is\s+the\s+market|are\s+(?:the\s+)?markets)\s+(?:up\s+or\s+down|down\s+or\s+up|green\s+or\s+red|up|down|green|red|open|closed|rallying|selling\s+off|falling|rising)\b|"
            r"\b(?:why\s+(?:is|are)\s+(?:the\s+market|markets|stocks)\s+(?:up|down|rallying|falling|dropping|selling\s+off|green|red)|"
            r"what(?:'s|’s|\s+is)\s+(?:moving|driving|happening\s+(?:in|with|to))\s+(?:the\s+market|markets|stocks)|"
            r"what\s+happened\s+(?:in|to)\s+the\s+market)\b|"
            r"\b(?:pre[-\s]?market|after[-\s]?hours|overnight|weekend|holiday)\s+(?:market\s+)?(?:update|pulse|check|status|summary|recap)\b|"
            r"\b(?:is\s+the\s+market\s+(?:open|closed)|market\s+hours)\b"
            r")",
            lowered,
        ):
            return "pulse"

        if scope == "market" and re.search(
            r"\b(vix|volatility|10y|treasury|yields?|rates?|movers|gainers|losers|headlines|catalysts?)\b",
            lowered,
        ):
            return "pulse"

        return None

    @staticmethod
    def _looks_like_market_catalyst_query(user_message: str) -> bool:
        lowered = (user_message or "").lower()
        return any(
            kw in lowered
            for kw in (
                "why", "moving", "driving", "news", "headline", "headlines",
                "catalyst", "happening", "happened", "update", "recap",
            )
        )

    def _run_market_pulse(
        self,
        *,
        user_message: str,
        focus: str,
        conversation_history: List[Dict[str, str]],
        model_key: str,
        current_context_ticker: str,
    ) -> Dict[str, Any]:
        """Fast-path handler for general US market-level Q&A."""
        tool_updates: List[str] = []
        result_str, label = self.executor.execute("get_market_pulse", {"focus": focus})
        tool_updates.append(label)

        try:
            payload = json.loads(result_str)
        except Exception:
            payload = {"available": False}

        if not isinstance(payload, dict):
            payload = {"available": False}

        market_pulse_html = str(payload.pop("market_pulse_html", "") or "")

        if not payload.get("available"):
            reason = str(
                payload.get("unavailable_reason")
                or payload.get("error")
                or "Live US market data feeds are temporarily unavailable."
            )
            return {
                "tool_updates": tool_updates,
                "reply": (
                    f"<b>US Market Data Unavailable</b><br>{html.escape(reason)} "
                    "Please try again in a moment."
                ),
                "analysis_html": "",
                "market_pulse_html": "",
                "last_analyzed_ticker": current_context_ticker,
                "active_scope": "market",
            }

        citations = self._extract_citations("get_market_pulse", json.dumps(payload))
        facts_text = self._build_market_pulse_llm_context(payload, focus)
        asks_short = bool(_SHORTING_INTENT_RE.search(user_message or ""))

        focus_guidance = {
            "pulse": (
                "Give a crisp 2-4 bullet daily US market update covering index direction, "
                "regime posture, VIX/rates or volume highlights, and key sector/news drivers."
            ),
            "volume": (
                "Focus directly on today's trading volume and participation using the SPY/QQQ/IWM "
                "pace-adjusted RVOL, qualitative band, price direction context, and any session caveats."
            ),
            "sectors": (
                "Focus directly on sector breadth (N/11 advancing), top leaders and laggards, "
                "cyclical vs defensive rotation tilt, and the RSP vs SPY broad-vs-narrow spread."
            ),
            "posture": (
                "Provide educational 4-pillar regime framing for the user's directional question. "
                "NEVER issue imperative trade directives ('Yes, buy today', 'Short now'). "
                "Include BOTH supporting and cautionary signals, explicitly distinguish short-term "
                "tactical trading from long-term investing, and end with a brief non-advisory note."
            ),
        }.get(focus, "Give a concise 2-4 bullet market update grounded in the live metrics.")

        if asks_short:
            focus_guidance += (
                " Explicitly explain asymmetric short-selling risk (unlimited theoretical downside "
                "and sharp short-covering rallies/squeezes)."
            )

        synth_prompt = (
            "[SYSTEM]\n"
            "You are tickerTalk answering a general US stock market question. "
            "A compact Market Pulse HTML card is already displayed above your message — do NOT output card markup "
            "or repeat raw tables. Write 2-4 concise, tailored HTML bullets (<ul><li><b>...</b> ...</li></ul>) "
            "grounded ONLY in the live market metrics below. Never invent numbers. "
            "Always reflect the exact session state and timestamp/date.\n"
            f"Guidance: {focus_guidance}\n"
            f"[User]\n{user_message}\n"
            f"[Live US Market Pulse Facts]\n{facts_text}\n"
            "[Assistant]"
        )

        reply = ""
        try:
            raw_reply = self.llm.generate_raw(synth_prompt, model_key)
            if isinstance(raw_reply, str):
                reply = _TOOL_CALL_RE.sub("", _strip_thought_blocks(raw_reply)).strip()
        except Exception as exc:
            logger.warning("Market pulse LLM synthesis failed: %s", exc)
            reply = ""

        if not reply or is_transient_error_reply(reply):
            reply = self._build_deterministic_market_pulse_reply(payload, focus, user_message)
        else:
            reply = self._compact_reply_text(reply, has_analysis_html=False)

        reply = self._ensure_market_compliance_framing(reply, payload, focus, user_message)

        attach_headlines = (
            focus == "pulse" or self._looks_like_market_catalyst_query(user_message)
        )
        if attach_headlines and citations:
            reply = self.formatter.append_citations_html(reply, citations[:3])

        return {
            "tool_updates": tool_updates,
            "reply": reply,
            "analysis_html": "",
            "market_pulse_html": market_pulse_html,
            "last_analyzed_ticker": current_context_ticker,
            "active_scope": "market",
        }
