"""Ticker extraction, hallucination guard, and history resolution helpers."""
from __future__ import annotations

import json
import re
from typing import Dict, List

from .patterns import (
    _GREETING_RE,
    _SKIP_WORDS,
    _TICKER_NOISE,
    _TICKER_TOKEN_RE,
)


class AgentTickerMixin:
    """Mixin guarding ticker symbols against LLM mangling and resolving context tickers."""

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
