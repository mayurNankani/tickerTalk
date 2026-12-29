"""Deterministic stock analysis, comparison, and earnings flows."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List

from .patterns import (
    _SKIP_WORDS,
    _TICKER_NOISE,
    _TICKER_TOKEN_RE,
)

logger = logging.getLogger(__name__)


class AgentAnalysisFlowsMixin:
    """Mixin providing deterministic analysis, comparison, and earnings reply flows."""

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

    def _should_short_circuit_earnings_reply(self, user_message: str) -> bool:
        """Only auto-return get_earnings when user intent is clearly about next-call schedule."""
        if self._looks_like_past_earnings_request(user_message):
            return False
        return self._looks_like_next_earnings_request(user_message)
