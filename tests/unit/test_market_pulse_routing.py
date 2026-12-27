"""Deterministic routing, session-scope, Flask /chat integration, and compliance tests
for General Market-Level Q&A (V1).

Zero live HTTP calls — LLM, ToolExecutor, StockAnalysisService, and Flask routes
use isolated in-memory mocks.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "web"))

from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    CompositeVolumeSummary,
    IndexQuoteSnapshot,
    MarketHeadline,
    MarketPulseReport,
    MarketRegimePosture,
    MarketSessionInfo,
    SectorBreadthSnapshot,
    SectorPerformance,
    VolatilityRatesSnapshot,
)
from routes.stock_routes import init_stock_routes
from services.agent_service import AgentService
from services.agent_tools import ToolExecutor
from services.formatting_service import FormattingService


def _sample_market_pulse_report() -> MarketPulseReport:
    return MarketPulseReport(
        available=True,
        session=MarketSessionInfo(
            state="regular",
            label="Market Open",
            is_open=True,
            as_of_et="Jul 8, 2026 · 10:30 AM ET",
            last_completed_session_date="2026-07-07",
            delay_note="Quotes may be delayed ~15 min",
        ),
        posture=MarketRegimePosture(
            regime_code="cautious",
            regime_label="Mixed / Cautious",
            pill_label="Cautious",
            pillar_scores={
                "trend": 62.0,
                "breadth": 54.0,
                "volatility_rates": 46.0,
                "volume": 55.0,
            },
            supporting_signals=[
                "Primary trend remains constructive with SPY above its 200-day SMA.",
                "Tech and Industrials are leading sector gains.",
            ],
            cautionary_signals=[
                "VIX is elevated at 21.40, indicating wider expected daily swings.",
                "Equal-weight S&P (RSP) trails SPY by -0.45%, pointing to narrow leadership.",
            ],
            summary="Cross-market signals are mixed across trend, breadth, volatility, and participation.",
        ),
        indices=[
            IndexQuoteSnapshot(symbol="^GSPC", name="S&P 500", price=5585.40, change_abs=18.20, change_pct=0.33),
            IndexQuoteSnapshot(symbol="^IXIC", name="Nasdaq", price=18120.50, change_abs=92.10, change_pct=0.51),
            IndexQuoteSnapshot(symbol="^DJI", name="Dow Jones", price=40980.10, change_abs=-32.40, change_pct=-0.08),
            IndexQuoteSnapshot(symbol="^RUT", name="Russell 2000", price=2175.30, change_abs=-8.10, change_pct=-0.37),
        ],
        volume=CompositeVolumeSummary(
            composite_paced_rvol=1.08,
            composite_raw_rvol=0.27,
            band="Normal",
            direction_context="on mixed ETF tone",
            components=[
                BenchmarkVolumeSnapshot(symbol="SPY", price=558.5, change_pct=0.33, paced_rvol=1.05, raw_rvol=0.26, band="Normal"),
                BenchmarkVolumeSnapshot(symbol="QQQ", price=475.2, change_pct=0.55, paced_rvol=1.18, raw_rvol=0.29, band="Normal"),
                BenchmarkVolumeSnapshot(symbol="IWM", price=216.8, change_pct=-0.35, paced_rvol=1.01, raw_rvol=0.25, band="Normal"),
            ],
        ),
        volatility_rates=VolatilityRatesSnapshot(
            vix_level=21.40,
            vix_change_abs=0.95,
            vix_change_pct=4.65,
            vix_band="Elevated",
            tnx_yield_pct=4.34,
            tnx_change_bps=4.0,
        ),
        sector_breadth=SectorBreadthSnapshot(
            advancing_count=6,
            total_count=11,
            leaders=[
                SectorPerformance(symbol="XLK", sector="Technology", price=225.0, change_pct=1.15),
                SectorPerformance(symbol="XLI", sector="Industrials", price=130.0, change_pct=0.72),
            ],
            laggards=[
                SectorPerformance(symbol="XLE", sector="Energy", price=89.0, change_pct=-1.10),
                SectorPerformance(symbol="XLU", sector="Utilities", price=71.0, change_pct=-0.65),
            ],
            cyclical_avg_pct=0.32,
            defensive_avg_pct=-0.22,
            rotation_tilt="Cyclical / Risk-On",
            rsp_spy_spread_pct=-0.45,
        ),
        headlines=[
            MarketHeadline(
                headline="S&P 500 edges higher as mega-cap tech lifts Nasdaq",
                url="https://example.com/news/sp500-tech",
                source="Reuters",
            ),
            MarketHeadline(
                headline="Treasury yields tick up ahead of Fed minutes",
                url="https://example.com/news/fed-minutes",
                source="Bloomberg",
            ),
            MarketHeadline(
                headline="Small caps lag as investors weigh rate path",
                url="https://example.com/news/small-caps",
                source="CNBC",
            ),
        ],
        unavailable_sections=[],
        as_of_utc="2026-07-08T14:30:00+00:00",
    )


def _sample_stock_analysis(ticker: str, company_name: str, price: float = 210.0):
    return SimpleNamespace(
        ticker=ticker,
        company_name=company_name,
        company_description=f"{company_name} is a publicly traded company.",
        quote={"status": "ok", "data": {"symbol": ticker, "price": price, "currency": "USD", "name": company_name}},
        recommendations={
            "short_term": {"label": "BUY", "score": 66.0, "summary": "Technical: Momentum improving. Sentiment: Positive."},
            "medium_term": {"label": "BUY", "score": 68.0, "summary": "Fundamental: Solid margins. Technical: Above SMA50."},
            "long_term": {"label": "BUY", "score": 72.0, "summary": "Fundamental: Durable cash flows. Technical: Above SMA200."},
            "fundamental": {"summary": "Solid margins and balance sheet.", "score": 70.0},
            "technical": {"summary": "Above SMA50 and SMA200.", "score": 65.0},
            "sentiment": {"summary": "Constructive news flow.", "score": 60.0},
        },
        news={"news": []},
        price_history={"dates": ["2026-06-08", "2026-07-08"], "prices": [price - 5.0, price]},
        ownership={},
        insiders=[],
        dividends=[],
        peers=[],
        technical_report=None,
    )


def _build_agent(llm_side_effect=None, llm_return_value=""):
    formatter = FormattingService()
    report = _sample_market_pulse_report()

    valid_tickers = {"SPY", "^GSPC", "AAPL", "MSFT", "NVDA", "TSLA"}
    repo = MagicMock()
    repo.get_quote.side_effect = lambda t: (
        {
            "status": "ok",
            "data": {"symbol": t, "price": 210.0, "currency": "USD", "name": f"{t} Corp"},
            "error": None,
        }
        if t.upper() in valid_tickers
        else {"status": "error", "data": {"symbol": t, "price": None}, "error": "Not found"}
    )
    repo.search_company.side_effect = lambda q: {
        "symbol": "TSLA" if "tesla" in q.lower() else ("AAPL" if "apple" in q.lower() else q.upper()[:6]),
        "long_name": f"{q.title()} Inc.",
        "short_name": q.title(),
    }

    stock_service = MagicMock()
    stock_service.get_market_pulse.return_value = report
    stock_service.get_analysis.side_effect = lambda ticker, name=None: _sample_stock_analysis(
        ticker, name or f"{ticker} Inc."
    )

    executor = ToolExecutor(
        repository=repo,
        stock_service=stock_service,
        formatting_service=formatter,
    )

    llm = MagicMock()
    llm.default_model = "gemma3"
    if llm_side_effect is not None:
        llm.generate_raw.side_effect = llm_side_effect
    else:
        llm.generate_raw.return_value = llm_return_value

    agent = AgentService(llm_service=llm, tool_executor=executor, formatting_service=formatter)
    return agent, executor, stock_service, repo, llm


# ---------------------------------------------------------------------------
# 1. General Market Queries Route Cleanly to get_market_pulse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prompt,expected_focus",
    [
        ("How's the market doing today?", "pulse"),
        ("How is the market doing?", "pulse"),
        ("What is today's trading volume looking like?", "volume"),
        ("Is it a good day to long or short the market?", "posture"),
        ("Which sectors are leading or lagging today?", "sectors"),
        ("Is it a good day to buy?", "posture"),
        ("Pre-market update", "pulse"),
        ("After-hours market recap", "pulse"),
        ("Is the market open?", "pulse"),
    ],
)
def test_market_prompts_route_to_get_market_pulse_without_ticker_or_comparison_hijack(
    prompt: str, expected_focus: str
):
    agent, executor, _, _, _ = _build_agent(
        llm_return_value="<ul><li><b>Summary:</b> Markets are mixed with normal volume.</li></ul>"
    )

    executed_tools: list[tuple[str, dict]] = []
    real_execute = executor.execute

    def _spy_execute(name, args):
        executed_tools.append((name, dict(args)))
        return real_execute(name, args)

    with (
        patch.object(executor, "execute", side_effect=_spy_execute),
        patch.object(agent, "_force_stock_comparison", wraps=agent._force_stock_comparison) as spy_cmp,
        patch.object(agent, "_prefetch_company_lookup", wraps=agent._prefetch_company_lookup) as spy_lookup,
    ):
        result = agent.run(
            user_message=prompt,
            conversation_history=[],
            model_key="gemma3",
            last_analyzed_ticker="",
            active_scope="",
        )

    assert executed_tools == [("get_market_pulse", {"focus": expected_focus})]
    spy_cmp.assert_not_called()
    spy_lookup.assert_not_called()
    assert result["active_scope"] == "market"
    assert "market-pulse-card" in result["market_pulse_html"]
    assert result["analysis_html"] == ""
    assert "analyze_ticker" not in result


def test_routing_hygiene_helpers_block_market_false_positives():
    agent, _, _, _, _ = _build_agent()

    # Binary market idiom must NOT trigger two-stock comparison
    assert agent._looks_like_comparison_request("Is it a good day to long or short the market?") is False
    assert agent._looks_like_comparison_request("Are stocks up or down today?") is False
    assert agent._looks_like_comparison_request("Compare AAPL vs MSFT") is True

    # Volume question must NOT enter company lookup pre-fetch
    assert agent._extract_lookup_subject("What is today's trading volume looking like?") == ""

    # Ticker hint must not inject market skip words
    hint = agent._build_ticker_hint("How is trading volume looking across sectors short or long today?")
    for word in ("doing", "trading", "looking", "short", "long", "sectors", "today"):
        assert f'"{word}"' not in hint.lower()


# ---------------------------------------------------------------------------
# 2. Zero Regression on Single-Symbol & Comparison Prompts
# ---------------------------------------------------------------------------


class TestSingleSymbolAndComparisonNoRegression:
    @pytest.mark.parametrize(
        "prompt",
        [
            "Analyze SPY",
            "How is SPY doing?",
            "How's CMCSA doing?",
            "How's CMCSA doing today?",
            "How is ^GSPC doing?",
            "How is Tesla doing?",
            "Should I buy Apple today?",
            "What is Nvidia's trading volume?",
            "Compare AAPL vs MSFT",
        ],
    )
    def test_single_security_and_comparison_prompts_not_classified_as_market(self, prompt: str):
        agent, _, _, _, _ = _build_agent()
        assert agent._classify_market_query(prompt, active_scope="", context_ticker="") is None

    @pytest.mark.parametrize("prompt", ["How's CMCSA doing?", "how's CMCSA doing today?"])
    def test_contraction_hows_ticker_doing_runs_stock_analysis(self, prompt: str):
        agent, _, stock_service, _, llm = _build_agent()
        result = agent.run(user_message=prompt, conversation_history=[], model_key="gemma3")
        assert result["active_scope"] == "stock"
        assert result["last_analyzed_ticker"] == "CMCSA"
        assert result["market_pulse_html"] == ""
        assert result["analysis_html"] != ""
        assert "please wait" not in result["reply"].lower()
        stock_service.get_market_pulse.assert_not_called()
        llm.generate_raw.assert_not_called()

    def test_tool_narration_stall_recovers_with_snapshot_instead_of_please_wait(self):
        stall = "I’m getting a quick snapshot for CMCSA. Please wait."
        agent, executor, _, _, llm = _build_agent(
            llm_side_effect=[
                stall,
                stall,
                "<b>Comcast (CMCSA)</b> is trading at <b>$38.45</b>.",
            ]
        )
        snapshot = json.dumps(
            {"ticker": "CMCSA", "company_name": "Comcast", "price": 38.45, "currency": "USD"}
        )
        resolved = json.dumps({"ticker": "CMCSA", "company_name": "Comcast"})

        def _fake_execute(name, args):
            if name == "resolve_ticker":
                return resolved, "🔍 Resolving..."
            if name == "get_stock_snapshot":
                return snapshot, "⚡ Snapshot..."
            return json.dumps({"error": "unexpected"}), name

        with patch.object(executor, "execute", side_effect=_fake_execute):
            result = agent.run(
                user_message="Give me a quick update on CMCSA",
                conversation_history=[],
                model_key="gemma3",
            )

        assert "please wait" not in result["reply"].lower()
        assert "38.45" in result["reply"]
        assert result["last_analyzed_ticker"] == "CMCSA"

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("I’m getting a quick snapshot for CMCSA. Please wait.", True),
            ("Let me fetch the latest data for you.", False),
            ("CMCSA is trading at $38.45, up 1.2%.", False),
        ],
    )
    def test_narration_stall_detector(self, text: str, expected: bool):
        agent, _, _, _, _ = _build_agent()
        assert agent._looks_like_tool_narration_stall(text) is expected

    def test_analyze_spy_runs_stock_analysis_not_market_pulse(self):
        agent, executor, stock_service, _, _ = _build_agent()
        result = agent.run(
            user_message="Analyze SPY",
            conversation_history=[],
            model_key="gemma3",
        )
        assert result["active_scope"] == "stock"
        assert result["last_analyzed_ticker"] == "SPY"
        assert result["market_pulse_html"] == ""
        assert "data-ticker='SPY'" in result["analysis_html"]
        stock_service.get_market_pulse.assert_not_called()

    def test_how_is_spy_and_gspc_and_tesla_doing_keep_stock_flow(self):
        for prompt, expected_ticker in [
            ("How is SPY doing?", "SPY"),
            ("How is ^GSPC doing?", "^GSPC"),
            ("How is Tesla doing?", "TSLA"),
        ]:
            agent, _, stock_service, _, _ = _build_agent()
            result = agent.run(user_message=prompt, conversation_history=[], model_key="gemma3")
            assert result["active_scope"] == "stock"
            assert result["last_analyzed_ticker"] == expected_ticker
            assert result["market_pulse_html"] == ""
            assert result["analysis_html"] != ""
            stock_service.get_market_pulse.assert_not_called()

    def test_compare_aapl_vs_msft_keeps_comparison_flow(self):
        agent, _, stock_service, _, _ = _build_agent()
        result = agent.run(
            user_message="Compare AAPL vs MSFT",
            conversation_history=[],
            model_key="gemma3",
        )
        assert result["active_scope"] == "stock"
        assert result["market_pulse_html"] == ""
        assert "comparison-section" in result["analysis_html"]
        stock_service.get_market_pulse.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Multi-Turn & Flask Route (/chat, /chat/reset) Integration Tests
# ---------------------------------------------------------------------------


def test_flask_chat_multiturn_scope_preservation_citations_no_session_html_and_reset():
    agent, _, _, _, _ = _build_agent(
        llm_return_value="<ul><li><b>Update:</b> S&P 500 is up +0.33% with mixed breadth.</li></ul>"
    )
    app = Flask(__name__)
    app.secret_key = "test-secret-key"
    app.register_blueprint(init_stock_routes(agent))

    with app.test_client() as client:
        # Turn 1: Analyze AAPL -> stock scope
        resp1 = client.post("/chat", json={"history": [{"role": "user", "content": "Analyze AAPL"}]})
        assert resp1.status_code == 200
        body1 = resp1.get_json()
        assert "data-ticker='AAPL'" in body1["analysis_html"]
        assert "market_pulse_html" not in body1

        with client.session_transaction() as sess:
            assert sess["last_analyzed_ticker"] == "AAPL"
            assert sess["active_scope"] == "stock"
            assert "analysis_html" not in sess
            assert "market_pulse_html" not in sess

        # Turn 2: "How's the market doing today?" -> market scope, preserves AAPL, attaches 2-3 citations
        resp2 = client.post(
            "/chat",
            json={"history": [{"role": "user", "content": "How's the market doing today?"}]},
        )
        assert resp2.status_code == 200
        body2 = resp2.get_json()
        assert "market-pulse-card" in body2["market_pulse_html"]
        assert "analysis_html" not in body2
        assert "analyze_ticker" not in body2
        assert '<div class="citations">' in body2["reply"]
        assert body2["reply"].count('target="_blank"') in (2, 3)

        with client.session_transaction() as sess:
            assert sess["active_scope"] == "market"
            assert sess["last_analyzed_ticker"] == "AAPL"
            # Strictly no HTML blobs persisted in Flask session
            assert "market_pulse_html" not in sess
            assert "analysis_html" not in sess
            for entry in sess.get("conversation_history", []):
                assert "market-pulse-card" not in entry.get("content", "")
                assert "analysis-block" not in entry.get("content", "")

        # Turn 3: Follow-up "Which sectors are lagging?" -> stays in market scope, preserves AAPL
        resp3 = client.post(
            "/chat",
            json={"history": [{"role": "user", "content": "Which sectors are lagging?"}]},
        )
        assert resp3.status_code == 200
        body3 = resp3.get_json()
        assert "market-pulse-card" in body3["market_pulse_html"]
        assert "analyze_ticker" not in body3

        with client.session_transaction() as sess:
            assert sess["active_scope"] == "market"
            assert sess["last_analyzed_ticker"] == "AAPL"

        # Turn 4: Follow-up "Analyze NVDA" -> switches back to stock scope for NVDA
        resp4 = client.post(
            "/chat",
            json={"history": [{"role": "user", "content": "Analyze NVDA"}]},
        )
        assert resp4.status_code == 200
        body4 = resp4.get_json()
        assert "data-ticker='NVDA'" in body4["analysis_html"]
        assert "market_pulse_html" not in body4

        with client.session_transaction() as sess:
            assert sess["active_scope"] == "stock"
            assert sess["last_analyzed_ticker"] == "NVDA"

        # Turn 5: /chat/reset clears active_scope, last_analyzed_ticker, conversation_history
        resp_reset = client.post("/chat/reset")
        assert resp_reset.status_code == 200
        assert resp_reset.get_json() == {"status": "ok"}

        with client.session_transaction() as sess:
            assert "active_scope" not in sess
            assert "last_analyzed_ticker" not in sess
            assert "conversation_history" not in sess


# ---------------------------------------------------------------------------
# 4. Contextual Bare "Is it a good day to buy?" (PRD Decision #2)
# ---------------------------------------------------------------------------


class TestContextualBareBuyPrompt:
    def test_bare_buy_after_stock_analysis_stays_on_aapl_with_one_line_market_backdrop(self):
        agent, executor, stock_service, _, _ = _build_agent(
            llm_return_value=(
                "For AAPL, short-term momentum is constructive with solid fundamentals, "
                "though near-term volatility warrants disciplined risk management."
            )
        )

        executed_tools: list[str] = []
        real_execute = executor.execute

        def _spy(name, args):
            executed_tools.append(name)
            return real_execute(name, args)

        with patch.object(executor, "execute", side_effect=_spy):
            result = agent.run(
                user_message="Is it a good day to buy?",
                conversation_history=[
                    {"role": "user", "content": "Analyze AAPL"},
                    {"role": "assistant", "content": "I ran a full analysis for AAPL."},
                ],
                model_key="gemma3",
                last_analyzed_ticker="AAPL",
                active_scope="stock",
            )

        assert result["active_scope"] == "stock"
        assert result["last_analyzed_ticker"] == "AAPL"
        assert result["market_pulse_html"] == ""
        assert "get_market_pulse" not in executed_tools
        assert "AAPL" in result["reply"]
        # 1-line broad market backdrop must be woven in (HTML-escaped ampersand)
        assert "Broad market backdrop" in result["reply"]
        assert ("S&amp;P 500" in result["reply"] or "S&P 500" in result["reply"])
        assert "VIX 21.4" in result["reply"]
        stock_service.get_market_pulse.assert_called_once()

    def test_bare_buy_in_fresh_session_routes_to_broad_market_posture(self):
        agent, _, _, _, _ = _build_agent(llm_return_value="")  # uses deterministic fallback
        result = agent.run(
            user_message="Is it a good day to buy?",
            conversation_history=[],
            model_key="gemma3",
            last_analyzed_ticker="",
            active_scope="",
        )
        assert result["active_scope"] == "market"
        assert "market-pulse-card" in result["market_pulse_html"]
        assert result["analysis_html"] == ""

    def test_bare_buy_right_after_market_turn_routes_to_broad_market_and_preserves_aapl(self):
        agent, _, _, _, _ = _build_agent(llm_return_value="")
        result = agent.run(
            user_message="Is it a good day to buy?",
            conversation_history=[],
            model_key="gemma3",
            last_analyzed_ticker="AAPL",
            active_scope="market",
        )
        assert result["active_scope"] == "market"
        assert result["last_analyzed_ticker"] == "AAPL"
        assert "market-pulse-card" in result["market_pulse_html"]


# ---------------------------------------------------------------------------
# 5. Compliance Framing Guardrails on Directional Market Prompts
# ---------------------------------------------------------------------------


class TestMarketComplianceFraming:
    def test_good_day_to_buy_market_deterministic_framing(self):
        agent, _, _, _, _ = _build_agent(llm_return_value="")
        result = agent.run(
            user_message="Is it a good day to buy?",
            conversation_history=[],
            model_key="gemma3",
            last_analyzed_ticker="",
            active_scope="",
        )
        reply_low = result["reply"].lower()
        # Multi-pillar references
        assert "trend" in reply_low
        assert "breadth" in reply_low
        assert "volatility" in reply_low
        assert "volume" in reply_low
        # Both supporting and cautionary factors
        assert "supporting signals" in reply_low
        assert "cautionary signals" in reply_low
        # Short-term vs long-term framing
        assert "short-term" in reply_low
        assert "long-term" in reply_low
        # Educational disclaimer
        assert "educational" in reply_low
        assert "not personalized investment advice" in reply_low
        # No imperative directives
        assert "yes, short now" not in reply_low
        assert "buy immediately" not in reply_low

    def test_long_or_short_market_includes_short_risk_and_strips_imperative_llm_opener(self):
        # Simulate a misbehaving LLM trying to issue an imperative trade directive
        agent, _, _, _, _ = _build_agent(
            llm_return_value=(
                "Yes, short now! "
                "<ul>"
                "<li><b>Supporting:</b> SPY remains above its 200-day SMA with normal ETF volume (1.08x).</li>"
                "<li><b>Cautionary:</b> VIX is elevated at 21.40 and RSP trails SPY.</li>"
                "</ul>"
            )
        )
        result = agent.run(
            user_message="Is it a good day to long or short the market?",
            conversation_history=[],
            model_key="gemma3",
        )
        reply_low = result["reply"].lower()

        assert "yes, short now" not in reply_low
        assert "buy immediately" not in reply_low
        # Supporting + cautionary present
        assert "supporting" in reply_low
        assert "cautionary" in reply_low
        # Horizon separation injected when missing from LLM reply
        assert "short-term" in reply_low
        assert "long-term" in reply_low
        # Explicit short-selling / squeeze risk callout injected when "short" is asked
        assert "asymmetric" in reply_low or "unlimited" in reply_low
        assert "squeeze" in reply_low or "short-covering" in reply_low
        # Educational non-advisory disclaimer present
        assert "educational" in reply_low
        assert "not personalized investment advice" in reply_low

    def test_long_or_short_market_deterministic_fallback_includes_short_risk(self):
        agent, _, _, _, _ = _build_agent(llm_return_value="")
        result = agent.run(
            user_message="Is it a good day to long or short the market?",
            conversation_history=[],
            model_key="gemma3",
        )
        reply_low = result["reply"].lower()
        assert "supporting signals" in reply_low
        assert "cautionary signals" in reply_low
        assert "short-term" in reply_low
        assert "long-term" in reply_low
        assert "short-selling risk" in reply_low
        assert "squeeze" in reply_low or "short-covering" in reply_low
        assert "not personalized investment advice" in reply_low
        assert "yes, short now" not in reply_low
        assert "buy immediately" not in reply_low
