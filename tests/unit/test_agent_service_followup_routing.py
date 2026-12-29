"""Unit tests for AgentService follow-up routing behavior."""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web")))

from services.agent_service import AgentService
from services.agent_tools import ToolExecutor


def test_long_term_followup_does_not_rerun_full_analysis():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"run_full_analysis","args":{"ticker":"TSLA"}}</tool_call>',
        "Long-term outlook remains constructive based on durable fundamentals and structural trend context.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    analysis_obj = SimpleNamespace(
        recommendations={
            "long_term": {"label": "BUY", "score": 66.0, "summary": "Long-horizon business quality and valuation: margins are stable"},
            "fundamental": {"summary": "margins are stable, debt is low"},
            "technical": {"summary": "Price above SMA200 (long-term uptrend), Golden cross (SMA20 > SMA50)"},
            "sentiment": {"summary": "Neutral news backdrop"},
        }
    )

    executor = MagicMock()
    executor.stock_service.get_analysis.return_value = analysis_obj

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="give me more about the long term outlook",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="TSLA",
    )

    # The route should reuse existing context, not execute tools again.
    executor.execute.assert_not_called()

    assert "🧭 Reusing prior full-analysis context..." in result["tool_updates"]
    assert result["analysis_html"] == ""
    assert result["last_analyzed_ticker"] == "TSLA"
    assert "long-term outlook" in result["reply"].lower() or "outlook" in result["reply"].lower()


def test_followup_skips_resolve_ticker_without_explicit_ticker_in_query():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"why did it fall in may 2026"}}</tool_call>',
        "It fell due to a mix of weak guidance, macro pressure, and multiple compression.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.return_value = ("{}", "noop")

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="why did it fall in may 2026?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NFLX",
    )

    # resolve_ticker should be bypassed; no tool execution needed.
    executor.execute.assert_not_called()
    assert "🔎 Using previous ticker NFLX..." in result["tool_updates"]
    assert result["last_analyzed_ticker"] == "NFLX"


def test_build_earnings_reply_humanizes_date_and_session():
    svc = AgentService(llm_service=MagicMock(), tool_executor=MagicMock(), formatting_service=MagicMock())
    payload = {
        "ticker": "NFLX",
        "next_earnings_available": True,
        "next_earnings": {
            "Earnings Date": "[datetime.date(2026, 7, 16)]",
            "Earnings Call Time": "After Market Close",
        },
        "latest_known_earnings_date": "",
        "error": None,
    }

    reply = svc._build_earnings_reply({"ticker": "NFLX"}, __import__("json").dumps(payload))
    assert "Jul 16, 2026" in reply
    assert "post-market" in reply.lower()


def test_build_earnings_reply_includes_human_readable_timestamps():
    svc = AgentService(llm_service=MagicMock(), tool_executor=MagicMock(), formatting_service=MagicMock())
    payload = {
        "ticker": "TSLA",
        "next_earnings_available": True,
        "next_earnings": {
            "Earnings Date": "2026-07-22",
            "earningsCallTimestampStart": 1776893400,
            "earningsCallTimestampEnd": 1776897000,
            "earningsTimestamp": 1776888000,
        },
        "latest_known_earnings_date": "",
        "error": None,
    }

    reply = svc._build_earnings_reply({"ticker": "TSLA"}, __import__("json").dumps(payload))
    assert "Timestamp details:" in reply
    assert "ET" in reply
    assert "call start:" in reply


def test_past_earnings_question_does_not_short_circuit_on_get_earnings():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"get_earnings","args":{"ticker":"AMZN"}}</tool_call>',
        '<tool_call>{"name":"web_search","args":{"query":"AMZN previous earnings call transcript highlights"}}</tool_call>',
        "On the previous AMZN earnings call, management emphasized AWS margin expansion and capex discipline.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            __import__("json").dumps(
                {
                    "ticker": "AMZN",
                    "next_earnings_available": True,
                    "next_earnings": {"Earnings Date": "2026-07-30"},
                    "latest_known_earnings_date": "2026-04-29",
                    "error": None,
                }
            ),
            "💰 Fetching earnings data for AMZN...",
        ),
        (
            __import__("json").dumps(
                {
                    "results": [
                        {
                            "title": "AMZN Q1 2026 earnings call transcript",
                            "url": "https://example.com/amzn-q1-2026",
                            "snippet": "Highlights from the call",
                        }
                    ]
                }
            ),
            "🌐 Searching web...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what happened in the previous AMZN earnings call?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="AMZN",
    )

    assert executor.execute.call_count == 2
    assert executor.execute.call_args_list[0].args[0] == "get_earnings"
    assert executor.execute.call_args_list[1].args[0] == "web_search"
    assert "previous amzn earnings call" in result["reply"].lower()


def test_index_symbol_helpers_preserve_caret_and_keep_hallucination_guard():
    svc = AgentService(
        llm_service=MagicMock(),
        tool_executor=MagicMock(),
        formatting_service=MagicMock(),
    )

    # _build_ticker_hint pins exact ^-prefixed index symbols without noise words
    gspc_hint = svc._build_ticker_hint("index:^GSPC|S&P 500")
    assert '"^GSPC"' in gspc_hint
    assert '"GSPC"' not in gspc_hint
    assert '"INDEX"' not in gspc_hint

    dji_hint = svc._build_ticker_hint("index:^DJI|Dow Jones")
    assert '"^DJI"' in dji_hint
    assert '"DOW"' not in dji_hint
    assert '"JONES"' not in dji_hint

    ixic_hint = svc._build_ticker_hint("index:^IXIC|Nasdaq Composite")
    assert '"^IXIC"' in ixic_hint

    n225_hint = svc._build_ticker_hint("check ^N225 today")
    assert '"^N225"' in n225_hint

    # _extract_explicit_ticker extracts caret index symbols from directives and prose
    assert svc._extract_explicit_ticker("^GSPC") == "^GSPC"
    assert svc._extract_explicit_ticker("index:^GSPC|S&P 500") == "^GSPC"
    assert svc._extract_explicit_ticker("give me a snapshot of ^GSPC today") == "^GSPC"
    assert svc._extract_explicit_ticker("index:^DJI|Dow Jones") == "^DJI"
    assert svc._extract_explicit_ticker("index:^IXIC|Nasdaq Composite") == "^IXIC"
    assert svc._extract_explicit_ticker("^N225") == "^N225"

    # _correct_ticker_arg restores missing caret and preserves valid caret + equity guard
    assert svc._correct_ticker_arg({"company_name": "GSPC"}, "index:^GSPC|S&P 500") == {
        "company_name": "^GSPC"
    }
    assert svc._correct_ticker_arg({"company_name": "GSPC"}, "check ^GSPC today") == {
        "company_name": "^GSPC"
    }
    assert svc._correct_ticker_arg({"company_name": "^GSPC"}, "^GSPC") == {
        "company_name": "^GSPC"
    }
    # Regression guard: existing equity ticker hallucination correction remains intact
    assert svc._correct_ticker_arg({"company_name": "CMSA"}, "analyze CMCSA") == {
        "company_name": "CMCSA"
    }

    # _has_explicit_ticker_tokens recognizes caret index symbols and directives
    assert svc._has_explicit_ticker_tokens("index:^GSPC|S&P 500") is True
    assert svc._has_explicit_ticker_tokens("^GSPC") is True
    assert svc._has_explicit_ticker_tokens("^N225") is True


@pytest.mark.parametrize("symbol", ["^GSPC", "^IXIC", "^DJI", "^N225"])
def test_resolve_ticker_validates_caret_index_symbols_directly_via_get_quote(symbol):
    repo = MagicMock()
    repo.get_quote.return_value = {
        "status": "ok",
        "data": {"symbol": symbol, "name": "S&P 500", "price": 5900.0, "currency": "USD"},
    }
    repo.search_company.side_effect = AssertionError("search_company should not be called")

    executor = ToolExecutor(repository=repo, stock_service=MagicMock())
    result_str, _ = executor._resolve_ticker({"company_name": symbol})
    payload = json.loads(result_str)

    assert payload == {"ticker": symbol, "company_name": "S&P 500"}
    repo.get_quote.assert_called_once_with(symbol)
    repo.search_company.assert_not_called()


def test_get_stock_snapshot_handles_index_fast_info_key_and_attribute_errors(monkeypatch):
    class RaisingIndexFastInfo:
        last_price = 5900.25

        def __getattr__(self, name):
            if name == "year_high":
                raise KeyError("year_high")
            if name in ("year_low", "three_month_average_volume"):
                raise AttributeError(name)
            raise AttributeError(name)

        def __getitem__(self, key):
            raise KeyError(key)

    class StubTicker:
        def __init__(self, sym):
            assert sym == "^GSPC"
            self.fast_info = RaisingIndexFastInfo()
            self.info = {"shortName": "S&P 500", "currency": "USD"}

    monkeypatch.setattr("yfinance.Ticker", StubTicker)
    repo = MagicMock(spec=["get_quote"])
    executor = ToolExecutor(repository=repo, stock_service=MagicMock())

    result_str, _ = executor._get_stock_snapshot({"ticker": "^GSPC"})
    data = json.loads(result_str)

    assert "error" not in data
    assert data["ticker"] == "^GSPC"
    assert data["company_name"] == "S&P 500"
    assert data["currency"] == "USD"
    assert data["price"] == pytest.approx(5900.25)
    assert data["52w_high"] is None
    assert data["52w_low"] is None
    assert data["avg_volume_3m"] is None
    assert data["trailing_pe"] is None
    assert data["market_cap"] is None
    repo.get_quote.assert_not_called()


@pytest.mark.parametrize("info_raises", [False, True])
def test_get_stock_snapshot_falls_back_to_info_and_repository_quote_when_fast_info_fails(
    monkeypatch, info_raises
):
    class BrokenFastInfoTicker:
        def __init__(self, sym):
            assert sym == "^GSPC"

        @property
        def fast_info(self):
            raise RuntimeError("fast_info unavailable for index")

        @property
        def info(self):
            if info_raises:
                raise RuntimeError("info unavailable")
            return {
                "shortName": "S&P 500",
                "currency": "USD",
                "fiftyTwoWeekHigh": 6100.0,
                "fiftyTwoWeekLow": 4900.0,
            }

    monkeypatch.setattr("yfinance.Ticker", BrokenFastInfoTicker)
    repo = MagicMock(spec=["get_quote"])
    repo.get_quote.return_value = {
        "status": "ok",
        "data": {"symbol": "^GSPC", "name": "S&P 500", "price": 5912.5, "currency": "USD"},
    }
    executor = ToolExecutor(repository=repo, stock_service=MagicMock())

    result_str, _ = executor._get_stock_snapshot({"ticker": "^GSPC"})
    data = json.loads(result_str)

    assert "error" not in data
    assert data["ticker"] == "^GSPC"
    assert data["company_name"] == "S&P 500"
    assert data["currency"] == "USD"
    assert data["price"] == pytest.approx(5912.5)
    assert data["avg_volume_3m"] is None
    if info_raises:
        assert data["52w_high"] is None
        assert data["52w_low"] is None
    else:
        assert data["52w_high"] == pytest.approx(6100.0)
        assert data["52w_low"] == pytest.approx(4900.0)
    repo.get_quote.assert_called_once_with("^GSPC")


def test_agent_service_preserves_caret_index_across_directive_tool_calls():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"GSPC"}}</tool_call>',
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"GSPC"}}</tool_call>',
        "The S&P 500 (^GSPC) is trading near 5,900 USD today.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "^GSPC", "company_name": "S&P 500"}),
            "🔍 Resolving ticker for '^GSPC'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "^GSPC",
                    "company_name": "S&P 500",
                    "price": 5900.0,
                    "currency": "USD",
                }
            ),
            "⚡ Fetching live snapshot for ^GSPC...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="index:^GSPC|S&P 500",
        conversation_history=[],
        model_key="gemma3",
    )

    assert executor.execute.call_count == 2
    assert executor.execute.call_args_list[0].args == ("resolve_ticker", {"company_name": "^GSPC"})
    assert executor.execute.call_args_list[1].args == ("get_stock_snapshot", {"ticker": "^GSPC"})
    assert result["last_analyzed_ticker"] == "^GSPC"


def test_agent_service_restores_caret_index_on_followup_turn():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"get_price_history","args":{"ticker":"GSPC","period":"1mo"}}</tool_call>',
        "Over the past month, ^GSPC has trended higher by 2.61%.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.return_value = (
        json.dumps(
            {
                "ticker": "^GSPC",
                "period": "1mo",
                "start_price": 5750.0,
                "end_price": 5900.0,
                "change_pct": 2.61,
                "data_points": 21,
            }
        ),
        "📈 Fetching 1mo price history for ^GSPC...",
    )

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what is the 1 month trend?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="^GSPC",
    )

    assert executor.execute.call_count == 1
    assert executor.execute.call_args_list[0].args == (
        "get_price_history",
        {"ticker": "^GSPC", "period": "1mo"},
    )
    assert result["last_analyzed_ticker"] == "^GSPC"


def test_get_stock_snapshot_enriches_business_profile_and_truncates_summary(monkeypatch):
    long_summary = (
        "MaxLinear, Inc. provides communications systems-on-chip solutions worldwide. "
        "Its products address broadband access, connectivity, infrastructure, and industrial markets. "
        + "The company designs high-performance radio frequency, analog, digital, and mixed-signal "
        "integrated circuits for fiber, cable, Wi-Fi, Ethernet, and optical data center networks. " * 6
    )
    assert len(long_summary) > 600

    class StubTicker:
        def __init__(self, sym):
            assert sym == "MXL"
            self.fast_info = SimpleNamespace(
                last_price=22.5,
                year_high=30.0,
                year_low=12.0,
                three_month_average_volume=1_200_000,
            )
            self.info = {
                "shortName": "MaxLinear, Inc.",
                "currency": "USD",
                "sector": "  Technology  ",
                "industry": "  Semiconductors  ",
                "longBusinessSummary": long_summary,
                "trailingPE": 18.5,
                "marketCap": 1_900_000_000,
            }

    monkeypatch.setattr("yfinance.Ticker", StubTicker)
    repo = MagicMock(spec=["get_quote"])
    executor = ToolExecutor(repository=repo, stock_service=MagicMock())

    result_str, _ = executor._get_stock_snapshot({"ticker": "MXL"})
    data = json.loads(result_str)

    assert "error" not in data
    assert data["ticker"] == "MXL"
    assert data["company_name"] == "MaxLinear, Inc."
    assert data["sector"] == "Technology"
    assert data["industry"] == "Semiconductors"
    assert isinstance(data["business_summary"], str)
    assert 0 < len(data["business_summary"]) <= 503
    assert data["business_summary"].startswith("MaxLinear, Inc.")
    assert data["price"] == pytest.approx(22.5)
    assert data["52w_high"] == pytest.approx(30.0)
    assert data["52w_low"] == pytest.approx(12.0)
    assert data["avg_volume_3m"] == pytest.approx(1_200_000)
    assert data["trailing_pe"] == pytest.approx(18.5)
    assert data["market_cap"] == pytest.approx(1_900_000_000)


def test_get_stock_snapshot_index_returns_none_for_missing_business_profile(monkeypatch):
    class StubIndexTicker:
        def __init__(self, sym):
            assert sym == "^GSPC"
            self.fast_info = SimpleNamespace(last_price=5900.0)
            self.info = {"shortName": "S&P 500", "currency": "USD"}

    monkeypatch.setattr("yfinance.Ticker", StubIndexTicker)
    repo = MagicMock(spec=["get_quote"])
    executor = ToolExecutor(repository=repo, stock_service=MagicMock())

    result_str, _ = executor._get_stock_snapshot({"ticker": "^GSPC"})
    data = json.loads(result_str)

    assert "error" not in data
    assert data["ticker"] == "^GSPC"
    assert data["price"] == pytest.approx(5900.0)
    assert data["sector"] is None
    assert data["industry"] is None
    assert data["business_summary"] is None


@pytest.mark.parametrize(
    ("query", "expected_ticker", "company_name"),
    [
        ("what is mxl", "MXL", "MaxLinear, Inc."),
        ("what does maas do", "MAAS", "MAAS Group"),
    ],
)
def test_lowercase_company_lookup_followup_switches_ticker_away_from_previous_context(
    query, expected_ticker, company_name
):
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        f'<tool_call>{{"name":"resolve_ticker","args":{{"company_name":"{expected_ticker.lower()}"}}}}</tool_call>',
        f'<tool_call>{{"name":"get_stock_snapshot","args":{{"ticker":"{expected_ticker}"}}}}</tool_call>',
        f"{company_name} ({expected_ticker}) develops specialized solutions for its target markets.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": expected_ticker, "company_name": company_name}),
            f"🔍 Resolving ticker for '{expected_ticker}'...",
        ),
        (
            json.dumps(
                {
                    "ticker": expected_ticker,
                    "company_name": company_name,
                    "price": 22.5,
                    "currency": "USD",
                    "sector": "Technology",
                    "industry": "Semiconductors",
                    "business_summary": f"{company_name} operates in its core segment.",
                }
            ),
            f"⚡ Fetching live snapshot for {expected_ticker}...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message=query,
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    assert executor.execute.call_count == 2
    assert executor.execute.call_args_list[0].args == (
        "resolve_ticker",
        {"company_name": expected_ticker},
    )
    assert executor.execute.call_args_list[1].args == (
        "get_stock_snapshot",
        {"ticker": expected_ticker},
    )
    assert not any("Using previous ticker NVDA" in u for u in result["tool_updates"])
    assert result["last_analyzed_ticker"] == expected_ticker


def test_pronoun_metric_followup_stays_anchored_to_previous_ticker():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"NVDA"}}</tool_call>',
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"NVDA"}}</tool_call>',
        "NVDA currently trades at a trailing P/E ratio of 45.2.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.return_value = (
        json.dumps(
            {
                "ticker": "NVDA",
                "company_name": "NVIDIA Corporation",
                "price": 135.0,
                "currency": "USD",
                "trailing_pe": 45.2,
            }
        ),
        "⚡ Fetching live snapshot for NVDA...",
    )

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what's the P/E?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    assert "🔎 Using previous ticker NVDA..." in result["tool_updates"]
    assert executor.execute.call_count == 1
    assert executor.execute.call_args_list[0].args == ("get_stock_snapshot", {"ticker": "NVDA"})
    assert result["last_analyzed_ticker"] == "NVDA"


def test_punt_after_snapshot_without_summary_runs_web_search_with_citations():
    punt_text = (
        "I’m sorry, I couldn’t find enough information to answer that question. "
        "I can perform a web search for you. Would you like me to do that?"
    )
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"MAAS"}}</tool_call>',
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"MAAS"}}</tool_call>',
        punt_text,
        "<b>MAAS Group (MAAS)</b> provides construction materials, civil infrastructure, and industrial services.",
    ]

    captured_citations = []

    def append_citations(reply, citations):
        captured_citations.extend(citations)
        if citations:
            links = " ".join(f'<a href="{c["url"]}">{c["title"]}</a>' for c in citations)
            return f"{reply}<br>{links}"
        return reply

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = append_citations
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "MAAS", "company_name": "MAAS Group"}),
            "🔍 Resolving ticker for 'MAAS'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "MAAS",
                    "company_name": "MAAS Group",
                    "price": 4.25,
                    "currency": "USD",
                    "sector": None,
                    "industry": None,
                    "business_summary": None,
                }
            ),
            "⚡ Fetching live snapshot for MAAS...",
        ),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "MAAS Group Holdings Overview",
                            "url": "https://example.com/maas-overview",
                            "snippet": "MAAS Group is a diversified industrial and civil infrastructure provider.",
                        }
                    ]
                }
            ),
            "🌐 Searching web: 'MAAS MAAS Group stock company business overview'...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what does MAAS do",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "get_stock_snapshot",
        "web_search",
    ]
    assert any(c["url"] == "https://example.com/maas-overview" for c in captured_citations)
    assert "MAAS Group" in result["reply"]
    assert "https://example.com/maas-overview" in result["reply"]
    assert "would you like me to" not in result["reply"].lower()
    assert "perform a web search" not in result["reply"].lower()
    assert result["last_analyzed_ticker"] == "MAAS"


def test_immediate_punt_and_synthesis_punt_uses_deterministic_snapshot_html_fallback():
    punt_text = (
        "I’m sorry, I couldn’t find enough information to answer that question. "
        "I can perform a web search for you. Would you like me to do that?"
    )
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        punt_text,
        "I can perform a web search for you. Would you like me to do that?",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "MXL", "company_name": "MaxLinear, Inc."}),
            "🔍 Resolving ticker for 'mxl'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "MXL",
                    "company_name": "MaxLinear, Inc.",
                    "price": 22.5,
                    "currency": "USD",
                    "sector": "Technology",
                    "industry": "Semiconductors",
                    "business_summary": "MaxLinear, Inc. provides communications systems-on-chip solutions worldwide.",
                }
            ),
            "⚡ Fetching live snapshot for MXL...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what is mxl",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "get_stock_snapshot",
    ]
    formatter.append_citations_html.assert_called_once()
    assert "<b>MaxLinear, Inc. (MXL)</b>" in result["reply"]
    assert "Technology / Semiconductors" in result["reply"]
    assert "communications systems-on-chip solutions" in result["reply"]
    assert "would you like me to" not in result["reply"].lower()
    assert "perform a web search" not in result["reply"].lower()
    assert result["last_analyzed_ticker"] == "MXL"


@pytest.mark.parametrize(
    "prompt",
    [
        "give me a pasta recipe",
        "what is the weather in Seattle?",
        "write a python sort function",
    ],
)
def test_clearly_out_of_scope_prompts_preserve_context_and_return_exact_copy(prompt):
    llm = MagicMock()
    executor = MagicMock()
    formatter = MagicMock()

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    result = svc.run(
        user_message=prompt,
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    expected = (
        "I’m focused on stocks, companies, and market topics, so I can’t help with that request."
        "<br><br>"
        'Try asking about a stock or company instead — for example: '
        '<strong>"What does MXL do?"</strong> or <strong>"Analyze NVDA"</strong>.'
    )
    assert result["reply"] == expected
    assert result["tool_updates"] == []
    assert result["analysis_html"] == ""
    assert result["last_analyzed_ticker"] == "NVDA"
    llm.generate_raw.assert_not_called()
    executor.execute.assert_not_called()


def test_private_company_lookup_runs_web_search_with_citations_not_out_of_scope():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"Stripe"}}</tool_call>',
        "I don't have enough information about Stripe. Would you like me to perform a web search?",
        "<b>Stripe</b> is a private fintech company that builds online payment processing infrastructure and APIs.",
    ]

    captured_citations = []

    def append_citations(reply, citations):
        captured_citations.extend(citations)
        return reply

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = append_citations
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"error": "Could not resolve ticker for 'Stripe'"}),
            "🔍 Resolving ticker for 'Stripe'...",
        ),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "Stripe | Financial Infrastructure Platform",
                            "url": "https://stripe.com/about",
                            "snippet": "Stripe is a fintech company offering payment processing software and APIs.",
                        }
                    ]
                }
            ),
            "🌐 Searching web: 'Stripe stock company'...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    assert svc._is_clearly_out_of_scope("what does Stripe do?") is False

    result = svc.run(
        user_message="what does Stripe do?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="",
    )

    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "web_search",
    ]
    assert any(c["url"] == "https://stripe.com/about" for c in captured_citations)
    assert "Stripe" in result["reply"]
    assert "focused on stocks" not in result["reply"]
    assert "would you like me to" not in result["reply"].lower()


@pytest.mark.parametrize(
    ("prompt", "llm_reply"),
    [
        ("what is RSI?", "RSI (Relative Strength Index) measures momentum on a 0 to 100 scale."),
        ("hi", "Hello! Ask me about any stock, ETF, or market index."),
    ],
)
def test_financial_concepts_and_greetings_pass_through_to_llm(prompt, llm_reply):
    llm = MagicMock()
    llm.generate_raw.return_value = llm_reply
    executor = MagicMock()
    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    assert svc._is_clearly_out_of_scope(prompt, "NVDA") is False

    result = svc.run(
        user_message=prompt,
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="NVDA",
    )

    llm.generate_raw.assert_called_once()
    assert result["reply"] == llm_reply
    assert "focused on stocks" not in result["reply"]


def test_unresolvable_in_scope_symbol_returns_exact_empty_result_fallback():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"ZZZZQQ"}}</tool_call>',
        "I’m sorry, I couldn’t find enough information to answer that question. I can perform a web search for you. Would you like me to do that?",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"error": "Could not resolve ticker for 'ZZZZQQ'"}),
            "🔍 Resolving ticker for 'ZZZZQQ'...",
        ),
        (
            json.dumps({"results": []}),
            "🌐 Searching web: 'ZZZZQQ stock company'...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what is ZZZZQQ stock?",
        conversation_history=[],
        model_key="gemma3",
        last_analyzed_ticker="",
    )

    expected = (
        "I couldn’t find reliable market or company information for <strong>ZZZZQQ</strong>, "
        "even after checking market data and the web.<br><br>"
        "Double-check the ticker symbol or try the full company name, and I’ll look it up right away."
    )
    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "web_search",
    ]
    assert result["reply"] == expected
    assert "focused on stocks" not in result["reply"]
    assert "would you like me to" not in result["reply"].lower()
    assert "perform a web search" not in result["reply"].lower()


@pytest.mark.parametrize(
    ("raw_payload", "expected"),
    [
        (
            '```json\n{"name":"resolve_ticker","args":{"company_name":"NVDA"}}\n```',
            {"name": "resolve_ticker", "args": {"company_name": "NVDA"}},
        ),
        (
            '{"name":"resolve_ticker","arguments":{"company_name":"NVDA"}}',
            {"name": "resolve_ticker", "args": {"company_name": "NVDA"}},
        ),
        (
            '{"name":"get_stock_snapshot","arguments":"{\\"ticker\\": \\"NVDA\\"}"}',
            {"name": "get_stock_snapshot", "args": {"ticker": "NVDA"}},
        ),
        (
            '{"name":"web_search","args":{"query":"NVDA","tags":["ai",],},}',
            {"name": "web_search", "args": {"query": "NVDA", "tags": ["ai"]}},
        ),
        (
            "{'name': 'resolve_ticker', 'args': {'company_name': 'NVDA'}}",
            {"name": "resolve_ticker", "args": {"company_name": "NVDA"}},
        ),
        (
            '{"name":"get_news","args":{"ticker":"AAPL"}} extra text',
            {"name": "get_news", "args": {"ticker": "AAPL"}},
        ),
        (
            'call:resolve_ticker{company_name:"NVDA"}',
            {"name": "resolve_ticker", "args": {"company_name": "NVDA"}},
        ),
        (
            'call:web_search{query:<|"|>https://example.com "NVDA"<|"|>}',
            {"name": "web_search", "args": {"query": 'https://example.com "NVDA"'}},
        ),
        (
            'call:default_api:resolve_ticker{company_name:"MAAS"}',
            {"name": "resolve_ticker", "args": {"company_name": "MAAS"}},
        ),
        (
            '<validator_call name="resolve_ticker" args={"company_name": "MAAS"}</validator_call>',
            {"name": "resolve_ticker", "args": {"company_name": "MAAS"}},
        ),
        (
            '<validator_call name="get_stock_snapshot" args=\'{"ticker": "MAAS"}\' />',
            {"name": "get_stock_snapshot", "args": {"ticker": "MAAS"}},
        ),
        (
            '<call name="web_search" arguments={query:"MAAS stock"}></call>',
            {"name": "web_search", "args": {"query": "MAAS stock"}},
        ),
        (
            '<"name": "resolve_ticker", "args": {"company_name": "IREN"}}',
            {"name": "resolve_ticker", "args": {"company_name": "IREN"}},
        ),
        (
            '"name": "get_stock_snapshot", "args": {"ticker": "IREN"}}',
            {"name": "get_stock_snapshot", "args": {"ticker": "IREN"}},
        ),
    ],
)
def test_parse_tool_call_payload_handles_gemma4_and_relaxed_variants(raw_payload, expected):
    svc = AgentService(
        llm_service=MagicMock(),
        tool_executor=MagicMock(),
        formatting_service=MagicMock(),
    )
    assert svc._parse_tool_call_payload(raw_payload) == expected


def test_parse_tool_call_payload_unparseable_returns_none_and_run_falls_back_safely():
    llm = MagicMock()
    llm.generate_raw.return_value = "<tool_call>{broken: [}</tool_call>"
    executor = MagicMock()
    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    assert svc._parse_tool_call_payload("not a valid tool call") is None
    assert svc._parse_tool_call_payload("{broken: [}") is None

    result = svc.run(
        user_message="check NVDA latest headlines",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    executor.execute.assert_not_called()
    assert result["reply"] == "I ran into an issue. Please rephrase."


def test_agent_service_executes_native_gemma4_call_and_strips_thought_blocks():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<|thought|>Need to resolve NVDA first<|/thought|>'
        '<|call>call:resolve_ticker{company_name:<|"|>NVDA<|"|>}<call|>',
        '<think>internal reasoning</think>'
        'NVIDIA (NVDA) designs GPUs and AI infrastructure.'
        '<|thought|>secret chain<|/thought|>',
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.return_value = (
        json.dumps({"ticker": "NVDA", "company_name": "NVIDIA Corporation"}),
        "🔍 Resolving ticker for 'NVDA'...",
    )

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="check NVDA market cap",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    executor.execute.assert_called_once_with("resolve_ticker", {"company_name": "NVDA"})
    assert result["last_analyzed_ticker"] == "NVDA"
    assert "NVIDIA (NVDA) designs GPUs and AI infrastructure." in result["reply"]
    assert "internal reasoning" not in result["reply"]
    assert "secret chain" not in result["reply"]
    assert "<think>" not in result["reply"]
    assert "<|thought|>" not in result["reply"]


def test_agent_service_executes_gemma4_validator_call_xml_tag_end_to_end():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call><validator_call name="resolve_ticker" args={"company_name": "MAAS"}</validator_call></tool_call>',
        "MAAS is Maase Inc., listed on NASDAQ.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.return_value = (
        json.dumps({"ticker": "MAAS", "company_name": "Maase Inc."}),
        "🔍 Resolving ticker for 'MAAS'...",
    )

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="check MAAS market cap",
        conversation_history=[],
        model_key="gemma4:12b-mlx",
    )

    executor.execute.assert_called_once_with("resolve_ticker", {"company_name": "MAAS"})
    assert result["last_analyzed_ticker"] == "MAAS"
    assert "Maase Inc." in result["reply"]
    assert "I ran into an issue" not in result["reply"]


def test_build_chat_prompt_strips_poisoned_error_turns_from_history():
    from services.agent_prompts import build_chat_prompt

    history = [
        {"role": "user", "content": "Analyze NVDA"},
        {"role": "assistant", "content": "NVDA is rated BUY."},
        {"role": "user", "content": "what is MAAS"},
        {"role": "assistant", "content": "I ran into an issue. Please rephrase."},
        {"role": "user", "content": "what about IREN"},
        {
            "role": "assistant",
            "content": "Sorry, gemma4:12b-mlx timed out after 120s while generating a response.",
        },
    ]

    prompt = build_chat_prompt("SYS", "what does MAAS do", history)
    assert "Analyze NVDA" in prompt
    assert "NVDA is rated BUY." in prompt
    assert "I ran into an issue" not in prompt
    assert "timed out after 120s" not in prompt
    assert "what about IREN" not in prompt


def test_chat_route_skips_persisting_transient_error_and_supports_reset():
    from flask import Flask
    from routes.stock_routes import init_stock_routes

    agent_service = MagicMock()
    agent_service.llm = SimpleNamespace(default_model="gemma3:latest")
    agent_service.run.side_effect = [
        {
            "reply": "NVDA is rated BUY.",
            "tool_updates": [],
            "analysis_html": "",
            "last_analyzed_ticker": "NVDA",
        },
        {
            "reply": "I ran into an issue. Please rephrase.",
            "tool_updates": [],
            "analysis_html": "",
            "last_analyzed_ticker": "NVDA",
        },
    ]

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(init_stock_routes(agent_service))
    client = app.test_client()

    r1 = client.post("/chat", json={"history": [{"role": "user", "content": "NVDA"}]})
    assert r1.status_code == 200
    r2 = client.post("/chat", json={"history": [{"role": "user", "content": "MAAS"}]})
    assert r2.status_code == 200

    with client.session_transaction() as sess:
        assert len(sess["conversation_history"]) == 2
        assert sess["conversation_history"][-1]["content"] == "NVDA is rated BUY."
        assert sess["last_analyzed_ticker"] == "NVDA"

    r_reset = client.post("/chat/reset")
    assert r_reset.status_code == 200
    with client.session_transaction() as sess:
        assert "conversation_history" not in sess
        assert "last_analyzed_ticker" not in sess


@pytest.mark.parametrize(
    ("user_message", "expected_target", "resolved_ticker", "company_name"),
    [
        ("IREN", "IREN", "IREN", "IREN Limited"),
        ("Analyze NVDA", "NVDA", "NVDA", "NVIDIA Corporation"),
        ("Analyze Apple stock", "Apple", "AAPL", "Apple Inc."),
        ("Give me a NVIDIA report", "NVIDIA", "NVDA", "NVIDIA Corporation"),
    ],
)
def test_direct_analysis_fast_path_skips_llm_and_renders_card(
    user_message, expected_target, resolved_ticker, company_name
):
    llm = MagicMock()
    card_html = (
        f"<div class='analysis-block stock-card' data-ticker='{resolved_ticker}'>"
        "<div class='rec-section-title'>Time Horizon Recommendations</div>"
        "<span class='badge badge-buy'>BUY</span></div>"
    )
    formatter = MagicMock()
    formatter.ensure_analysis_markup.return_value = card_html
    formatter.append_citations_html.side_effect = lambda reply, citations: reply

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": resolved_ticker, "company_name": company_name}),
            f"🔍 Resolving ticker for '{expected_target}'...",
        ),
        (
            json.dumps(
                {
                    "ticker": resolved_ticker,
                    "company_name": company_name,
                    "analysis_html": card_html,
                }
            ),
            f"📊 Running full analysis for {resolved_ticker}...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    assert svc._extract_direct_analysis_target(user_message) == expected_target

    result = svc.run(
        user_message=user_message,
        conversation_history=[],
        model_key="gemma4:latest",
    )

    llm.generate_raw.assert_not_called()
    assert [call.args for call in executor.execute.call_args_list] == [
        ("resolve_ticker", {"company_name": expected_target}),
        ("run_full_analysis", {"ticker": resolved_ticker}),
    ]
    assert result["analysis_html"] == card_html
    assert result["last_analyzed_ticker"] == resolved_ticker
    assert resolved_ticker in result["reply"]


@pytest.mark.parametrize(
    "user_message",
    [
        "^GSPC",
        "index:^GSPC|S&P 500",
        "Analyze it",
        "Compare NVDA vs AMD",
        "Analyze the long term outlook",
        "Analyze RSI",
    ],
)
def test_direct_analysis_fast_path_rejects_non_direct_queries(user_message):
    svc = AgentService(
        llm_service=MagicMock(),
        tool_executor=MagicMock(),
        formatting_service=MagicMock(),
    )
    assert svc._extract_direct_analysis_target(user_message) == ""


def test_resolve_ticker_chains_run_full_analysis_in_single_llm_call():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"Palantir"}}</tool_call>',
        "This second LLM call should never be reached.",
    ]

    card_html = (
        "<div class='analysis-block stock-card' data-ticker='PLTR'>"
        "<div class='rec-section-title'>Time Horizon Recommendations</div>"
        "<span class='badge badge-buy'>BUY</span></div>"
    )
    formatter = MagicMock()
    formatter.ensure_analysis_markup.return_value = card_html
    formatter.append_citations_html.side_effect = lambda reply, citations: reply

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "PLTR", "company_name": "Palantir Technologies Inc."}),
            "🔍 Resolving ticker for 'Palantir'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "PLTR",
                    "company_name": "Palantir Technologies Inc.",
                    "analysis_html": card_html,
                }
            ),
            "📊 Running full analysis for PLTR...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="is Palantir a good buy right now?",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    assert llm.generate_raw.call_count == 1
    assert [call.args for call in executor.execute.call_args_list] == [
        ("resolve_ticker", {"company_name": "Palantir"}),
        ("run_full_analysis", {"ticker": "PLTR"}),
    ]
    assert result["analysis_html"] == card_html
    assert result["last_analyzed_ticker"] == "PLTR"


def test_run_full_analysis_short_circuits_immediately_without_second_llm_call():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"run_full_analysis","args":{"ticker":"NVDA"}}</tool_call>',
        "This second summary LLM call should never be reached.",
    ]

    card_html = (
        "<div class='analysis-block stock-card' data-ticker='NVDA'>"
        "<div class='rec-section-title'>Time Horizon Recommendations</div>"
        "<span class='badge badge-strong-buy'>STRONG BUY</span></div>"
    )
    formatter = MagicMock()
    formatter.ensure_analysis_markup.return_value = card_html
    formatter.append_citations_html.side_effect = lambda reply, citations: reply

    executor = MagicMock()
    executor.execute.return_value = (
        json.dumps(
            {
                "ticker": "NVDA",
                "company_name": "NVIDIA Corporation",
                "analysis_html": card_html,
            }
        ),
        "📊 Running full analysis for NVDA...",
    )

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="should I buy NVDA?",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    assert llm.generate_raw.call_count == 1
    executor.execute.assert_called_once_with("run_full_analysis", {"ticker": "NVDA"})
    assert result["analysis_html"] == card_html
    assert result["last_analyzed_ticker"] == "NVDA"


def test_company_lookup_prefetch_with_business_summary_uses_single_llm_call():
    llm = MagicMock()
    llm.generate_raw.return_value = (
        "<b>Ondas Holdings Inc. (ONDS)</b> develops private wireless networks and autonomous drone systems."
    )

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "ONDS", "company_name": "Ondas Holdings Inc."}),
            "🔍 Resolving ticker for 'ONDS'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "ONDS",
                    "company_name": "Ondas Holdings Inc.",
                    "price": 1.45,
                    "currency": "USD",
                    "sector": "Technology",
                    "industry": "Communication Equipment",
                    "business_summary": "Ondas Holdings Inc. provides private wireless data solutions and commercial drone platforms.",
                }
            ),
            "⚡ Fetching live snapshot for ONDS...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what is ONDS",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    assert llm.generate_raw.call_count == 1
    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "get_stock_snapshot",
    ]
    prompt_sent = llm.generate_raw.call_args.args[0]
    assert "[Tool result for get_stock_snapshot]" in prompt_sent
    assert "private wireless data solutions and commercial drone platforms" in prompt_sent
    assert result["last_analyzed_ticker"] == "ONDS"
    assert "Ondas Holdings Inc." in result["reply"]


def test_company_lookup_prefetch_without_business_summary_runs_web_search_in_single_llm_call():
    llm = MagicMock()
    llm.generate_raw.return_value = (
        "<b>Maase Inc. (MAAS)</b> provides industrial services and construction materials."
    )

    captured_citations = []

    def append_citations(reply, citations):
        captured_citations.extend(citations)
        if citations:
            links = " ".join(f'<a href="{c["url"]}">{c["title"]}</a>' for c in citations)
            return f"{reply}<br>{links}"
        return reply

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = append_citations
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "MAAS", "company_name": "Maase Inc."}),
            "🔍 Resolving ticker for 'MAAS'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "MAAS",
                    "company_name": "Maase Inc.",
                    "price": 4.25,
                    "currency": "USD",
                    "sector": None,
                    "industry": None,
                    "business_summary": None,
                }
            ),
            "⚡ Fetching live snapshot for MAAS...",
        ),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "Maase Inc. Company Profile",
                            "url": "https://example.com/maas-profile",
                            "snippet": "Maase Inc. provides industrial services and construction materials.",
                        }
                    ]
                }
            ),
            "🌐 Searching web: 'MAAS Maase Inc. stock company business overview'...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what does MAAS do",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    assert llm.generate_raw.call_count == 1
    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "get_stock_snapshot",
        "web_search",
    ]
    assert any(c["url"] == "https://example.com/maas-profile" for c in captured_citations)
    assert "https://example.com/maas-profile" in result["reply"]
    assert result["last_analyzed_ticker"] == "MAAS"


def test_company_lookup_prefetch_zero_llm_calls_on_empty_or_non_business_unresolved():
    # Case 1: Unresolvable stock symbol with empty web search -> 0 LLM calls + exact empty-result copy
    llm_empty = MagicMock()
    formatter = MagicMock()
    executor_empty = MagicMock()
    executor_empty.execute.side_effect = [
        (
            json.dumps({"error": "Could not resolve ticker for 'ZZZZQQ'"}),
            "🔍 Resolving ticker for 'ZZZZQQ'...",
        ),
        (
            json.dumps({"results": []}),
            "🌐 Searching web: 'ZZZZQQ stock company'...",
        ),
    ]

    svc_empty = AgentService(
        llm_service=llm_empty, tool_executor=executor_empty, formatting_service=formatter
    )
    res_empty = svc_empty.run(
        user_message="what is ZZZZQQ stock?",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="",
    )

    llm_empty.generate_raw.assert_not_called()
    assert res_empty["reply"] == (
        "I couldn’t find reliable market or company information for <strong>ZZZZQQ</strong>, "
        "even after checking market data and the web.<br><br>"
        "Double-check the ticker symbol or try the full company name, and I’ll look it up right away."
    )

    # Case 2: Non-business unresolved lookup -> 0 LLM calls + exact out-of-scope copy + preserves ticker
    llm_oos = MagicMock()
    executor_oos = MagicMock()
    executor_oos.execute.side_effect = [
        (
            json.dumps({"error": "Could not resolve ticker for 'bluejay'"}),
            "🔍 Resolving ticker for 'bluejay'...",
        ),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "Blue jay - Wikipedia",
                            "url": "https://en.wikipedia.org/wiki/Blue_jay",
                            "snippet": "The blue jay is a passerine bird native to eastern North America.",
                        }
                    ]
                }
            ),
            "🌐 Searching web: 'bluejay stock company'...",
        ),
    ]

    svc_oos = AgentService(
        llm_service=llm_oos, tool_executor=executor_oos, formatting_service=formatter
    )
    res_oos = svc_oos.run(
        user_message="what is bluejay?",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )

    llm_oos.generate_raw.assert_not_called()
    assert res_oos["reply"] == (
        "I’m focused on stocks, companies, and market topics, so I can’t help with that request."
        "<br><br>"
        'Try asking about a stock or company instead — for example: '
        '<strong>"What does MXL do?"</strong> or <strong>"Analyze NVDA"</strong>.'
    )
    assert res_oos["last_analyzed_ticker"] == "NVDA"


def test_company_lookup_prefetch_deduplicates_repeated_tool_calls_from_llm():
    llm = MagicMock()
    llm.generate_raw.side_effect = [
        '<tool_call>{"name":"resolve_ticker","args":{"company_name":"ONDS"}}</tool_call>',
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"ONDS"}}</tool_call>',
        "<b>Ondas Holdings Inc. (ONDS)</b> develops private wireless networks and autonomous drones.",
    ]

    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    executor = MagicMock()
    executor.execute.side_effect = [
        (
            json.dumps({"ticker": "ONDS", "company_name": "Ondas Holdings Inc."}),
            "🔍 Resolving ticker for 'ONDS'...",
        ),
        (
            json.dumps(
                {
                    "ticker": "ONDS",
                    "company_name": "Ondas Holdings Inc.",
                    "price": 1.45,
                    "currency": "USD",
                    "sector": "Technology",
                    "industry": "Communication Equipment",
                    "business_summary": "Ondas Holdings Inc. provides private wireless data solutions.",
                }
            ),
            "⚡ Fetching live snapshot for ONDS...",
        ),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)

    result = svc.run(
        user_message="what is ONDS",
        conversation_history=[],
        model_key="gemma4:latest",
    )

    # Pre-fetch ran resolve_ticker + get_stock_snapshot once; LLM retries must hit the cache.
    assert executor.execute.call_count == 2
    assert [call.args[0] for call in executor.execute.call_args_list] == [
        "resolve_ticker",
        "get_stock_snapshot",
    ]
    assert result["last_analyzed_ticker"] == "ONDS"
    assert "Ondas Holdings Inc." in result["reply"]


def test_analyze_ticker_returned_for_company_lookups_and_stock_followups():
    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    # 1) Company lookup with business summary -> ONDS
    llm_onds = MagicMock()
    llm_onds.generate_raw.return_value = "<b>Ondas Holdings Inc. (ONDS)</b> builds private wireless networks."
    exec_onds = MagicMock()
    exec_onds.execute.side_effect = [
        (json.dumps({"ticker": "ONDS", "company_name": "Ondas Holdings Inc."}), "🔍 Resolving..."),
        (
            json.dumps(
                {
                    "ticker": "ONDS",
                    "company_name": "Ondas Holdings Inc.",
                    "price": 1.45,
                    "currency": "USD",
                    "business_summary": "Ondas Holdings Inc. builds private wireless networks.",
                }
            ),
            "⚡ Fetching snapshot...",
        ),
    ]
    svc_onds = AgentService(llm_service=llm_onds, tool_executor=exec_onds, formatting_service=formatter)
    res_onds = svc_onds.run(user_message="what is ONDS", conversation_history=[], model_key="gemma4:latest")
    assert res_onds.get("analyze_ticker") == "ONDS"

    # 2) Company lookup falling back to web_search -> MAAS
    llm_maas = MagicMock()
    llm_maas.generate_raw.return_value = "<b>Maase Inc. (MAAS)</b> provides industrial services."
    exec_maas = MagicMock()
    exec_maas.execute.side_effect = [
        (json.dumps({"ticker": "MAAS", "company_name": "Maase Inc."}), "🔍 Resolving..."),
        (
            json.dumps(
                {
                    "ticker": "MAAS",
                    "company_name": "Maase Inc.",
                    "price": 4.25,
                    "currency": "USD",
                    "business_summary": None,
                }
            ),
            "⚡ Fetching snapshot...",
        ),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "Maase Inc.",
                            "url": "https://example.com/maas",
                            "snippet": "Maase Inc. provides industrial services.",
                        }
                    ]
                }
            ),
            "🌐 Searching web...",
        ),
    ]
    svc_maas = AgentService(llm_service=llm_maas, tool_executor=exec_maas, formatting_service=formatter)
    res_maas = svc_maas.run(user_message="what does MAAS do", conversation_history=[], model_key="gemma4:latest")
    assert res_maas.get("analyze_ticker") == "MAAS"

    # 3) Stock follow-up with active last_analyzed_ticker -> NVDA
    llm_nvda = MagicMock()
    llm_nvda.generate_raw.side_effect = [
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"NVDA"}}</tool_call>',
        "NVDA trades at a trailing P/E of 45.2.",
    ]
    exec_nvda = MagicMock()
    exec_nvda.execute.return_value = (
        json.dumps({"ticker": "NVDA", "company_name": "NVIDIA Corporation", "trailing_pe": 45.2}),
        "⚡ Fetching snapshot...",
    )
    svc_nvda = AgentService(llm_service=llm_nvda, tool_executor=exec_nvda, formatting_service=formatter)
    res_nvda = svc_nvda.run(
        user_message="what's the P/E?",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )
    assert res_nvda.get("analyze_ticker") == "NVDA"


def test_chat_route_forwards_and_filters_analyze_ticker():
    from flask import Flask
    from routes.stock_routes import init_stock_routes

    agent_service = MagicMock()
    agent_service.llm = SimpleNamespace(default_model="gemma4:latest")
    agent_service.run.side_effect = [
        {
            "reply": "<b>Ondas Holdings (ONDS)</b> makes wireless platforms.",
            "tool_updates": [],
            "analysis_html": "",
            "last_analyzed_ticker": "ONDS",
            "analyze_ticker": "ONDS",
        },
        {
            "reply": "I ran a full analysis for ONDS.",
            "tool_updates": [],
            "analysis_html": "<div class='analysis-block stock-card' data-ticker='ONDS'>card</div>",
            "last_analyzed_ticker": "ONDS",
            "analyze_ticker": "ONDS",
        },
        {
            "reply": "S&P 500 (^GSPC) is near 5,900.",
            "tool_updates": [],
            "analysis_html": "",
            "last_analyzed_ticker": "^GSPC",
            "analyze_ticker": "^GSPC",
        },
    ]

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(init_stock_routes(agent_service))
    client = app.test_client()

    r1 = client.post("/chat", json={"history": [{"role": "user", "content": "what is ONDS"}]})
    assert r1.status_code == 200
    assert r1.get_json()["analyze_ticker"] == "ONDS"

    r2 = client.post("/chat", json={"history": [{"role": "user", "content": "Analyze ONDS"}]})
    assert r2.status_code == 200
    assert "analyze_ticker" not in r2.get_json()

    r3 = client.post("/chat", json={"history": [{"role": "user", "content": "index:^GSPC|S&P 500"}]})
    assert r3.status_code == 200
    assert "analyze_ticker" not in r3.get_json()


@pytest.mark.parametrize(
    ("user_message", "expected_target", "ticker", "company_name"),
    [
        ("Analyze NVDA", "NVDA", "NVDA", "NVIDIA Corporation"),
        ("How is Tesla doing?", "Tesla", "TSLA", "Tesla, Inc."),
    ],
)
def test_analyze_ticker_omitted_for_full_analysis_cards(user_message, expected_target, ticker, company_name):
    llm = MagicMock()
    card_html = (
        f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
        "<div class='rec-section-title'>Time Horizon Recommendations</div>"
        "<span class='badge badge-buy'>BUY</span></div>"
    )
    formatter = MagicMock()
    formatter.ensure_analysis_markup.return_value = card_html
    formatter.append_citations_html.side_effect = lambda reply, citations: reply

    executor = MagicMock()
    executor.execute.side_effect = [
        (json.dumps({"ticker": ticker, "company_name": company_name}), "🔍 Resolving..."),
        (json.dumps({"ticker": ticker, "company_name": company_name, "analysis_html": card_html}), "📊 Analyzing..."),
    ]

    svc = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    result = svc.run(user_message=user_message, conversation_history=[], model_key="gemma4:latest")

    assert result["analysis_html"] == card_html
    assert "analyze_ticker" not in result


def test_analyze_ticker_omitted_for_non_stock_and_ineligible_replies():
    formatter = MagicMock()
    formatter.append_citations_html.side_effect = lambda reply, citations: reply
    formatter.ensure_analysis_markup.side_effect = lambda *args, **kwargs: ""

    # 1) Out-of-scope with active ticker
    svc_oos = AgentService(llm_service=MagicMock(), tool_executor=MagicMock(), formatting_service=formatter)
    res_oos = svc_oos.run(
        user_message="give me a pasta recipe",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )
    assert "analyze_ticker" not in res_oos

    # 2) Greeting with active ticker
    llm_hi = MagicMock()
    llm_hi.generate_raw.return_value = "Hello! Ask me about any stock."
    svc_hi = AgentService(llm_service=llm_hi, tool_executor=MagicMock(), formatting_service=formatter)
    res_hi = svc_hi.run(
        user_message="hi",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )
    assert "analyze_ticker" not in res_hi

    # 3) General financial concept with active ticker
    llm_rsi = MagicMock()
    llm_rsi.generate_raw.return_value = "RSI measures price momentum from 0 to 100."
    svc_rsi = AgentService(llm_service=llm_rsi, tool_executor=MagicMock(), formatting_service=formatter)
    res_rsi = svc_rsi.run(
        user_message="what is RSI?",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )
    assert "analyze_ticker" not in res_rsi

    # 4) Private company (unresolved ticker + business web results)
    llm_stripe = MagicMock()
    llm_stripe.generate_raw.return_value = "<b>Stripe</b> is a private fintech payments company."
    exec_stripe = MagicMock()
    exec_stripe.execute.side_effect = [
        (json.dumps({"error": "Could not resolve ticker for 'Stripe'"}), "🔍 Resolving..."),
        (
            json.dumps(
                {
                    "results": [
                        {
                            "title": "Stripe",
                            "url": "https://stripe.com/about",
                            "snippet": "Stripe is a fintech company offering payment software.",
                        }
                    ]
                }
            ),
            "🌐 Searching web...",
        ),
    ]
    svc_stripe = AgentService(llm_service=llm_stripe, tool_executor=exec_stripe, formatting_service=formatter)
    res_stripe = svc_stripe.run(
        user_message="what does Stripe do?",
        conversation_history=[],
        model_key="gemma4:latest",
        last_analyzed_ticker="NVDA",
    )
    assert "analyze_ticker" not in res_stripe

    # 5) Unresolvable symbol
    exec_bad = MagicMock()
    exec_bad.execute.side_effect = [
        (json.dumps({"error": "Could not resolve ticker for 'ZZZZQQ'"}), "🔍 Resolving..."),
        (json.dumps({"results": []}), "🌐 Searching web..."),
    ]
    svc_bad = AgentService(llm_service=MagicMock(), tool_executor=exec_bad, formatting_service=formatter)
    res_bad = svc_bad.run(
        user_message="what is ZZZZQQ stock?",
        conversation_history=[],
        model_key="gemma4:latest",
    )
    assert "analyze_ticker" not in res_bad

    # 6) Market index (^GSPC)
    llm_idx = MagicMock()
    llm_idx.generate_raw.side_effect = [
        '<tool_call>{"name":"get_stock_snapshot","args":{"ticker":"^GSPC"}}</tool_call>',
        "The S&P 500 (^GSPC) is trading near 5,900.",
    ]
    exec_idx = MagicMock()
    exec_idx.execute.return_value = (
        json.dumps({"ticker": "^GSPC", "company_name": "S&P 500", "price": 5900.0}),
        "⚡ Fetching snapshot...",
    )
    svc_idx = AgentService(llm_service=llm_idx, tool_executor=exec_idx, formatting_service=formatter)
    res_idx = svc_idx.run(
        user_message="index:^GSPC|S&P 500",
        conversation_history=[],
        model_key="gemma4:latest",
    )
    assert "analyze_ticker" not in res_idx

    # 7) Transient error replies (timeout and generic fallback)
    for error_reply in (
        "Sorry, gemma4:latest timed out after 120s while generating a response.",
        "I ran into an issue. Please rephrase.",
    ):
        llm_err = MagicMock()
        llm_err.generate_raw.return_value = error_reply
        exec_err = MagicMock()
        exec_err.execute.side_effect = [
            (json.dumps({"ticker": "ONDS", "company_name": "Ondas Holdings Inc."}), "🔍 Resolving..."),
            (
                json.dumps(
                    {
                        "ticker": "ONDS",
                        "company_name": "Ondas Holdings Inc.",
                        "business_summary": "Ondas builds private wireless networks.",
                    }
                ),
                "⚡ Fetching snapshot...",
            ),
        ]
        svc_err = AgentService(llm_service=llm_err, tool_executor=exec_err, formatting_service=formatter)
        res_err = svc_err.run(
            user_message="what is ONDS",
            conversation_history=[],
            model_key="gemma4:latest",
        )
        assert "analyze_ticker" not in res_err


def test_frontend_analyze_action_button_wiring_and_cache_busters():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    components_js = (root / "web" / "js" / "components" / "chat-interface.js").read_text(encoding="utf-8")
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    style_css = (root / "web" / "styles" / "chat.css").read_text(encoding="utf-8")

    handle_start = components_js.index("handleChatResponse(data)")
    handle_end = components_js.index("stopProcessing()", handle_start)
    handle_body = components_js[handle_start:handle_end]
    assert "analyzeTicker" in handle_body
    assert "data.analyze_ticker" in handle_body

    assert "msg.role === 'assistant' && msg.analyzeTicker && !msg.isAnalysis" in index_html
    assert 'class="analyze-action-btn"' in index_html
    assert "@click=\"sendMessage('Analyze ' + msg.analyzeTicker)\"" in index_html
    assert "/static/style.css?v=29" in index_html
    assert "/static/components.js?v=17" in index_html

    assert ".message-actions" in style_css
    assert ".analyze-action-btn" in style_css
