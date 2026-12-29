"""Turn lifecycle phase helpers for AgentService.run()."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .patterns import (
    _MARKET_DOING_SKIP_TARGETS,
    _OUT_OF_SCOPE_REPLY,
    _TOOL_CALL_RE,
)


class AgentTurnLifecycleMixin:
    """Mixin implementing early routing, context seeding, tool guards, result handling, and reply finalization."""

    def _try_early_route(
        self,
        *,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        model_key: str,
        current_context_ticker: str,
        initial_scope: str,
        turn_active_scope: str,
    ) -> Optional[Dict[str, Any]]:
        """Handle deterministic fast-paths before entering the LLM tool loop."""
        if self._is_clearly_out_of_scope(user_message, current_context_ticker):
            return {
                "tool_updates": [],
                "reply": _OUT_OF_SCOPE_REPLY,
                "analysis_html": "",
                "market_pulse_html": "",
                "last_analyzed_ticker": current_context_ticker,
                "active_scope": turn_active_scope,
            }

        market_focus = self._classify_market_query(
            user_message,
            active_scope=initial_scope,
            context_ticker=current_context_ticker,
        )
        if market_focus:
            return self._run_market_pulse(
                user_message=user_message,
                focus=market_focus,
                conversation_history=conversation_history,
                model_key=model_key,
                current_context_ticker=current_context_ticker,
            )

        doing_match = re.fullmatch(
            r"\s*how(?:'s|’s|\s+is|\s+are)\s+(.+?)\s+doing(?:\s+(?:today|right\s+now|now|lately|recently))?\s*[?.!]*\s*",
            user_message,
            re.IGNORECASE,
        )
        if doing_match:
            doing_target = doing_match.group(1).strip(" ?.!,:;\"'")
            if doing_target and doing_target.lower() not in _MARKET_DOING_SKIP_TARGETS:
                named = self._run_named_analysis(doing_target, current_context_ticker)
                named.setdefault("market_pulse_html", "")
                named["active_scope"] = "stock"
                return named

        # Explicit comparison requests are easier to answer deterministically than
        # through the single-stock tool loop, so handle them up front.
        if self._looks_like_comparison_request(user_message):
            forced = self._force_stock_comparison(
                user_message,
                conversation_history,
                preferred_ticker=current_context_ticker,
            )
            if forced:
                forced.setdefault("market_pulse_html", "")
                forced["active_scope"] = "stock"
                return forced

        direct_target = self._extract_direct_analysis_target(user_message)
        if direct_target:
            named = self._run_named_analysis(direct_target, current_context_ticker)
            named.setdefault("market_pulse_html", "")
            named["active_scope"] = "stock"
            return named

        return None

    def _seed_turn_context(
        self,
        *,
        user_message: str,
        initial_context_ticker: str,
        current_context_ticker: str,
        initial_scope: str,
        turn_active_scope: str,
        turn_active_ticker: str,
        tool_updates: List[str],
        tool_context: List[str],
        citations: List[Dict[str, str]],
        turn_state: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], str, str, str, str]:
        """Pre-fetch backdrop, lookup, horizon, and indicator context before the LLM loop."""
        stock_market_backdrop = ""

        # Decision #2: Bare "Is it a good day to buy?" / "Should I buy today?" right
        # after analyzing a stock stays in stock scope for that ticker AND weaves in
        # a 1-line broad market backdrop.
        if (
            current_context_ticker
            and initial_scope != "market"
            and self._is_bare_buy_or_posture_question(user_message)
            and not self._has_explicit_security_reference(user_message)
        ):
            stock_market_backdrop = self._fetch_market_backdrop_line()
            if stock_market_backdrop:
                turn_active_ticker = current_context_ticker
                turn_active_scope = "stock"
                tool_context.append(
                    f"[BROAD MARKET BACKDROP]\n{stock_market_backdrop}\n"
                    f"[SYSTEM NOTE: The user is asking about the active stock {current_context_ticker}. "
                    f"Evaluate {current_context_ticker} and include this 1-line broad market backdrop in your reply.]"
                )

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
                return (
                    early_response,
                    current_context_ticker,
                    turn_active_ticker,
                    turn_active_scope,
                    stock_market_backdrop,
                )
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

        return (
            None,
            current_context_ticker,
            turn_active_ticker,
            turn_active_scope,
            stock_market_backdrop,
        )

    def _apply_tool_guards(
        self,
        *,
        tool_name: str,
        args: Dict[str, Any],
        user_message: str,
        current_context_ticker: str,
        turn_active_ticker: str,
        is_horizon_followup: bool,
        tool_updates: List[str],
        tool_context: List[str],
        turn_state: Dict[str, Any],
    ) -> Tuple[bool, Dict[str, Any], str]:
        """Apply follow-up reuse, ticker-correction, and duplicate-call guards."""
        lookup_subject = self._extract_lookup_subject(user_message)
        has_explicit_ticker_tokens = self._has_explicit_ticker_tokens(user_message)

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
            return True, args, turn_active_ticker

        if is_horizon_followup and tool_name == "resolve_ticker":
            turn_active_ticker = current_context_ticker
            tool_updates.append(f"🔎 Using previous ticker {current_context_ticker}...")
            tool_context.append(
                f"[Tool result for resolve_ticker]\n"
                f"{{\"ticker\": \"{current_context_ticker}\", \"company_name\": \"{current_context_ticker}\"}}\n"
            )
            return True, args, turn_active_ticker

        if is_horizon_followup and tool_name == "run_full_analysis":
            tool_updates.append("🧭 Reusing prior full-analysis context...")
            tool_context.append(
                "[Tool result for run_full_analysis]\n"
                "{\"info\": \"Skipped because the user asked for a deeper explanation of the existing horizon outlook. Reuse the prior analysis context instead of rerunning the full card.\"}\n"
            )
            return True, args, turn_active_ticker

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
                return True, args, turn_active_ticker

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
                return True, args, turn_active_ticker

        if (
            tool_name == "web_search"
            and turn_state.get("lookup_prefetched")
            and turn_state.get("web_search_attempted")
            and turn_state.get("web_search_result_str")
        ):
            tool_context.append(
                f"[Tool result for web_search]\n{turn_state['web_search_result_str']}\n"
            )
            return True, args, turn_active_ticker

        return False, args, turn_active_ticker

    def _handle_tool_result(
        self,
        *,
        tool_name: str,
        args: Dict[str, Any],
        result_str: str,
        user_message: str,
        current_context_ticker: str,
        turn_active_ticker: str,
        turn_active_scope: str,
        is_horizon_followup: bool,
        analysis_html: str,
        market_pulse_html: str,
        stock_market_backdrop: str,
        tool_updates: List[str],
        tool_context: List[str],
        citations: List[Dict[str, str]],
        turn_state: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], str, str, str, str, str, str]:
        """Update turn state from a tool result and handle immediate-return paths."""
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
                                if stock_market_backdrop:
                                    reply = self._append_market_backdrop_if_missing(
                                        reply, stock_market_backdrop
                                    )
                                reply = self.formatter.append_citations_html(reply, citations)
                                return (
                                    {
                                        "tool_updates": tool_updates,
                                        "reply": reply,
                                        "analysis_html": analysis_html,
                                        "market_pulse_html": "",
                                        "last_analyzed_ticker": current_context_ticker,
                                        "active_scope": "stock",
                                    },
                                    result_str,
                                    current_context_ticker,
                                    turn_active_ticker,
                                    turn_active_scope,
                                    analysis_html,
                                    market_pulse_html,
                                )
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
                    response_dict: Dict[str, Any] = {
                        "tool_updates": tool_updates,
                        "reply": reply,
                        "analysis_html": analysis_html,
                        "last_analyzed_ticker": current_context_ticker,
                    }
                    if analyze_ticker:
                        response_dict["analyze_ticker"] = analyze_ticker
                    return (
                        response_dict,
                        result_str,
                        current_context_ticker,
                        turn_active_ticker,
                        turn_active_scope,
                        analysis_html,
                        market_pulse_html,
                    )
            elif self._looks_like_past_earnings_request(user_message):
                tool_context.append(
                    "[SYSTEM NOTE: The user asked about a previous earnings call. "
                    "Use get_earnings output for date anchors only, then call web_search for recap/transcript sources.]"
                )

        if tool_name == "get_market_pulse":
            try:
                mp_data = json.loads(result_str)
                if isinstance(mp_data, dict):
                    mp_html = mp_data.pop("market_pulse_html", "")
                    if isinstance(mp_html, str) and mp_html:
                        market_pulse_html = mp_html
                    turn_active_scope = "market"
                    result_str = json.dumps(mp_data)
            except Exception:
                pass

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
                        if stock_market_backdrop:
                            reply = self._append_market_backdrop_if_missing(
                                reply, stock_market_backdrop
                            )
                        reply = self.formatter.append_citations_html(reply, citations)
                        return (
                            {
                                "tool_updates": tool_updates,
                                "reply": reply,
                                "analysis_html": analysis_html,
                                "market_pulse_html": "",
                                "last_analyzed_ticker": current_context_ticker,
                                "active_scope": "stock",
                            },
                            result_str,
                            current_context_ticker,
                            turn_active_ticker,
                            turn_active_scope,
                            analysis_html,
                            market_pulse_html,
                        )
                    compact = {
                        k: v for k, v in result_data.items()
                        if k not in ("analysis_html", "recent_news_headlines")
                    }
                    result_str = json.dumps(compact)
            except Exception:
                pass

        return (
            None,
            result_str,
            current_context_ticker,
            turn_active_ticker,
            turn_active_scope,
            analysis_html,
            market_pulse_html,
        )

    def _finalize_reply(
        self,
        *,
        reply: str,
        user_message: str,
        conversation_history: List[Dict[str, str]],
        model_key: str,
        initial_context_ticker: str,
        current_context_ticker: str,
        turn_active_ticker: str,
        turn_active_scope: str,
        analysis_html: str,
        market_pulse_html: str,
        stock_market_backdrop: str,
        tool_updates: List[str],
        citations: List[Dict[str, str]],
        turn_state: Dict[str, Any],
        strip_tool_tags_after_citations: bool = False,
    ) -> Dict[str, Any]:
        """Apply post-loop guardrails, recovery, formatting, and citations to build the response."""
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
        if stock_market_backdrop and not market_pulse_html:
            reply = self._append_market_backdrop_if_missing(reply, stock_market_backdrop)
        reply = self.formatter.append_citations_html(reply, citations)
        final_reply = _TOOL_CALL_RE.sub("", reply).strip() if strip_tool_tags_after_citations else reply

        is_market_turn = bool(market_pulse_html) or turn_active_scope == "market"
        final_scope = "market" if is_market_turn else (
            "stock" if (analysis_html or turn_active_ticker or current_context_ticker) else turn_active_scope
        )
        analyze_ticker = (
            ""
            if is_market_turn
            else self._select_analyze_ticker(
                user_message=user_message,
                reply=final_reply,
                analysis_html=analysis_html,
                canned_reply=canned_reply,
                active_ticker=turn_active_ticker,
            )
        )
        response_dict: Dict[str, Any] = {
            "tool_updates": tool_updates,
            "reply": final_reply,
            "analysis_html": analysis_html,
            "market_pulse_html": market_pulse_html,
            "last_analyzed_ticker": (
                initial_context_ticker if is_market_turn else current_context_ticker
            ),
            "active_scope": final_scope,
        }
        if analyze_ticker:
            response_dict["analyze_ticker"] = analyze_ticker
        return response_dict
