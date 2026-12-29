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

import json
import logging
import re
from typing import Any, Dict, List

from .agent import (
    AgentAnalysisFlowsMixin,
    AgentIndicatorContextMixin,
    AgentMarketPulseFormatMixin,
    AgentMarketPulseMixin,
    AgentPostprocessMixin,
    AgentRecoveryMixin,
    AgentRoutingMixin,
    AgentTickerMixin,
    AgentToolParserMixin,
    AgentTurnLifecycleMixin,
)
from .agent.patterns import (
    MAX_TOOL_ITERATIONS,
    _BARE_BUY_OR_POSTURE_RE,
    _BUSINESS_EVIDENCE_RE,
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
    _IMPERATIVE_DIRECTIVE_RE,
    _INDICATOR_RE,
    _JSON_STRING_OR_TRAILING_COMMA_RE,
    _JSON_STRING_OR_UNQUOTED_KEY_RE,
    _LOOKUP_PATTERNS,
    _MARKET_ANCHOR_RE,
    _MARKET_DISCLAIMER,
    _MARKET_DOING_SKIP_TARGETS,
    _MARKET_LOOKUP_REJECT_RE,
    _MARKET_NON_TICKER_ABBREVS,
    _MARKET_SCOPE_RE,
    _NON_COMPARISON_IDIOM_RE,
    _OUT_OF_SCOPE_REPLY,
    _OUT_OF_SCOPE_TOPIC_RE,
    _POSSESSIVE_NON_COMPANY_WORDS,
    _SEARCH_PUNT_PATTERNS,
    _SHORTING_INTENT_RE,
    _SKIP_WORDS,
    _THOUGHT_BLOCK_PATTERNS,
    _TICKER_NOISE,
    _TICKER_TOKEN_RE,
    _TOOL_CALL_RE,
    _TOOL_NARRATION_STALL_RE,
    _format_empty_result_reply,
)
from .agent.tool_call_parser import (
    _normalize_tool_call_dict,
    _quote_unquoted_keys,
    _strip_thought_blocks,
    _strip_trailing_commas,
)
from .agent_prompts import build_chat_prompt, is_transient_error_reply, load_system_prompt
from .agent_tools import ToolExecutor
from .formatting_service import FormattingService
from .llm_service import LLMService
from .tool_schemas import TOOL_SCHEMAS

_SYSTEM_PROMPT = load_system_prompt(TOOL_SCHEMAS)
logger = logging.getLogger(__name__)


class AgentService(
    AgentTurnLifecycleMixin,
    AgentToolParserMixin,
    AgentRoutingMixin,
    AgentTickerMixin,
    AgentMarketPulseMixin,
    AgentMarketPulseFormatMixin,
    AgentAnalysisFlowsMixin,
    AgentIndicatorContextMixin,
    AgentRecoveryMixin,
    AgentPostprocessMixin,
):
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
        active_scope: str = "",
    ) -> Dict[str, Any]:
        initial_context_ticker = (last_analyzed_ticker or "").upper().strip()
        current_context_ticker = initial_context_ticker
        initial_scope = (active_scope or "").strip().lower()
        turn_active_scope = initial_scope if initial_scope in ("market", "stock") else (
            "stock" if initial_context_ticker else ""
        )
        turn_active_ticker: str = ""
        market_pulse_html: str = ""

        early = self._try_early_route(
            user_message=user_message,
            conversation_history=conversation_history,
            model_key=model_key,
            current_context_ticker=current_context_ticker,
            initial_scope=initial_scope,
            turn_active_scope=turn_active_scope,
        )
        if early is not None:
            return early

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

        (
            early_response,
            current_context_ticker,
            turn_active_ticker,
            turn_active_scope,
            stock_market_backdrop,
        ) = self._seed_turn_context(
            user_message=user_message,
            initial_context_ticker=initial_context_ticker,
            current_context_ticker=current_context_ticker,
            initial_scope=initial_scope,
            turn_active_scope=turn_active_scope,
            turn_active_ticker=turn_active_ticker,
            tool_updates=tool_updates,
            tool_context=tool_context,
            citations=citations,
            turn_state=turn_state,
        )
        if early_response is not None:
            return early_response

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
                # Guardrail: small local LLMs sometimes narrate a tool call ("I'm getting a quick
                # snapshot for CMCSA. Please wait.") instead of emitting <tool_call>. Retry once
                # with a strict correction, or execute the snapshot directly if it stalls again.
                if (
                    not analysis_html
                    and not market_pulse_html
                    and self._looks_like_tool_narration_stall(reply)
                ):
                    if iteration < MAX_TOOL_ITERATIONS - 1 and not turn_state.get("narration_retried"):
                        turn_state["narration_retried"] = True
                        tool_context.append(
                            "[SYSTEM ERROR: Do NOT tell the user to wait or narrate fetching data. "
                            "Output ONLY a valid <tool_call>{\"name\": \"...\", \"args\": {...}}</tool_call> block right now.]"
                        )
                        continue
                    recovered = self._recover_from_narration_stall(
                        user_message=user_message,
                        current_context_ticker=current_context_ticker,
                        model_key=model_key,
                        tool_updates=tool_updates,
                        tool_context=tool_context,
                        turn_state=turn_state,
                    )
                    if recovered is not None:
                        reply, current_context_ticker = recovered
                        if turn_state.get("resolved_ticker"):
                            turn_active_ticker = turn_state["resolved_ticker"]

                return self._finalize_reply(
                    reply=reply,
                    user_message=user_message,
                    conversation_history=conversation_history,
                    model_key=model_key,
                    initial_context_ticker=initial_context_ticker,
                    current_context_ticker=current_context_ticker,
                    turn_active_ticker=turn_active_ticker,
                    turn_active_scope=turn_active_scope,
                    analysis_html=analysis_html,
                    market_pulse_html=market_pulse_html,
                    stock_market_backdrop=stock_market_backdrop,
                    tool_updates=tool_updates,
                    citations=citations,
                    turn_state=turn_state,
                    strip_tool_tags_after_citations=False,
                )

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
            is_horizon_followup = bool(
                current_context_ticker and self._looks_like_horizon_detail_question(user_message)
            )

            short_circuited, args, turn_active_ticker = self._apply_tool_guards(
                tool_name=tool_name,
                args=args,
                user_message=user_message,
                current_context_ticker=current_context_ticker,
                turn_active_ticker=turn_active_ticker,
                is_horizon_followup=is_horizon_followup,
                tool_updates=tool_updates,
                tool_context=tool_context,
                turn_state=turn_state,
            )
            if short_circuited:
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

            (
                immediate_response,
                result_str,
                current_context_ticker,
                turn_active_ticker,
                turn_active_scope,
                analysis_html,
                market_pulse_html,
            ) = self._handle_tool_result(
                tool_name=tool_name,
                args=args,
                result_str=result_str,
                user_message=user_message,
                current_context_ticker=current_context_ticker,
                turn_active_ticker=turn_active_ticker,
                turn_active_scope=turn_active_scope,
                is_horizon_followup=is_horizon_followup,
                analysis_html=analysis_html,
                market_pulse_html=market_pulse_html,
                stock_market_backdrop=stock_market_backdrop,
                tool_updates=tool_updates,
                tool_context=tool_context,
                citations=citations,
                turn_state=turn_state,
            )
            if immediate_response is not None:
                return immediate_response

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
        return self._finalize_reply(
            reply=reply,
            user_message=user_message,
            conversation_history=conversation_history,
            model_key=model_key,
            initial_context_ticker=initial_context_ticker,
            current_context_ticker=current_context_ticker,
            turn_active_ticker=turn_active_ticker,
            turn_active_scope=turn_active_scope,
            analysis_html=analysis_html,
            market_pulse_html=market_pulse_html,
            stock_market_backdrop=stock_market_backdrop,
            tool_updates=tool_updates,
            citations=citations,
            turn_state=turn_state,
            strip_tool_tags_after_citations=True,
        )
