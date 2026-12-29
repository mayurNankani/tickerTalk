"""Company lookup pre-fetching and stall/punt recovery helpers for AgentService."""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Any, Dict, List

from ..agent_prompts import is_transient_error_reply
from .patterns import (
    _BUSINESS_EVIDENCE_RE,
    _MARKET_NON_TICKER_ABBREVS,
    _OUT_OF_SCOPE_REPLY,
    _SEARCH_PUNT_PATTERNS,
    _SKIP_WORDS,
    _TICKER_NOISE,
    _TOOL_CALL_RE,
    _TOOL_NARRATION_STALL_RE,
    _format_empty_result_reply,
)
from .tool_call_parser import _strip_thought_blocks

logger = logging.getLogger(__name__)


class AgentRecoveryMixin:
    """Mixin handling company lookup pre-fetch and recovery from LLM stalls or search punts."""

    @staticmethod
    def _format_empty_result_reply(subject: str = "") -> str:
        return _format_empty_result_reply(subject)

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

    def _recover_from_narration_stall(
        self,
        *,
        user_message: str,
        current_context_ticker: str,
        model_key: str,
        tool_updates: List[str],
        tool_context: List[str],
        turn_state: Dict[str, Any],
    ) -> tuple[str, str] | None:
        """If the LLM keeps narrating instead of emitting <tool_call>, fetch snapshot data directly."""
        candidate = ""
        for token in re.findall(
            r'(?<![A-Za-z0-9_^])(?:\^[A-Z0-9]{1,8}|[A-Z]{2,6}(?:\.[A-Z]{1,2})?)(?![A-Za-z0-9_])',
            user_message or "",
        ):
            if (
                token.lower() in _SKIP_WORDS
                or token in _TICKER_NOISE
                or token in _MARKET_NON_TICKER_ABBREVS
            ):
                continue
            candidate = token
            break
        if not candidate:
            candidate = current_context_ticker
        if not candidate:
            return None

        resolved_ticker = candidate
        try:
            res_str, res_label = self.executor.execute("resolve_ticker", {"company_name": candidate})
            tool_updates.append(res_label)
            res_data = json.loads(res_str)
            if isinstance(res_data, dict) and res_data.get("ticker"):
                resolved_ticker = str(res_data["ticker"]).upper().strip()
                turn_state["resolved_attempted"] = True
                turn_state["resolved_ticker"] = resolved_ticker
                turn_state["resolved_company_name"] = res_data.get("company_name") or resolved_ticker
                turn_state["resolved_result_str"] = res_str
        except Exception:
            pass

        try:
            snap_str, snap_label = self.executor.execute("get_stock_snapshot", {"ticker": resolved_ticker})
            tool_updates.append(snap_label)
            snap_data = json.loads(snap_str)
        except Exception:
            return None

        if not isinstance(snap_data, dict) or snap_data.get("error") or snap_data.get("price") is None:
            return None

        turn_state["snapshot_attempted"] = True
        turn_state["snapshot_data"] = snap_data
        turn_state["snapshot_result_str"] = snap_str

        synth_prompt = (
            f"[SYSTEM]\nAnswer the user's question concisely in HTML (<b>, <br>, <ul><li>) "
            f"using ONLY this live stock snapshot. Do not emit <tool_call> or say 'Please wait'.\n\n"
            f"[User]\n{user_message}\n\n"
            f"[Tool Result: get_stock_snapshot]\n{snap_str}\n\n"
            f"[Assistant]"
        )
        try:
            synthesized = _strip_thought_blocks(self.llm.generate_raw(synth_prompt, model_key))
            synthesized = _TOOL_CALL_RE.sub("", synthesized).strip()
            if (
                synthesized
                and not is_transient_error_reply(synthesized)
                and not self._looks_like_tool_narration_stall(synthesized)
            ):
                return synthesized, resolved_ticker
        except Exception:
            pass

        name = html.escape(str(snap_data.get("company_name") or resolved_ticker))
        price = snap_data.get("price")
        currency = html.escape(str(snap_data.get("currency") or "USD"))
        lines = [f"<b>{name} ({html.escape(resolved_ticker)})</b> is trading at <b>${float(price):,.2f}</b> {currency}."]
        details = []
        if snap_data.get("52w_low") is not None and snap_data.get("52w_high") is not None:
            details.append(f"52-week range: ${float(snap_data['52w_low']):,.2f} – ${float(snap_data['52w_high']):,.2f}")
        if snap_data.get("trailing_pe") is not None:
            details.append(f"Trailing P/E: {float(snap_data['trailing_pe']):.2f}")
        if snap_data.get("market_cap") is not None:
            mc = float(snap_data["market_cap"])
            mc_str = f"${mc / 1e12:.2f}T" if mc >= 1e12 else (f"${mc / 1e9:.2f}B" if mc >= 1e9 else f"${mc / 1e6:.1f}M")
            details.append(f"Market cap: {mc_str}")
        if details:
            lines.append("<ul>" + "".join(f"<li>{d}</li>" for d in details) + "</ul>")
        return "<br>".join(lines), resolved_ticker

    def _looks_like_tool_narration_stall(self, reply: str) -> bool:
        """Return True when the LLM emits a dead-end 'fetching / please wait' narration without a tool call."""
        text = (reply or "").strip()
        if not text or len(text) > 240:
            return False
        # Real data answers containing formatted prices/percentages are not stalls.
        if re.search(r"\$\d|\d+(?:\.\d+)?%", text):
            return False
        return bool(_TOOL_NARRATION_STALL_RE.search(text))

    def _looks_like_search_punt(self, reply: str) -> bool:
        """Return True when the LLM asks permission to search or punts due to missing info."""
        text = (reply or "").strip()
        if not text:
            return False
        return any(pattern.search(text) for pattern in _SEARCH_PUNT_PATTERNS)
