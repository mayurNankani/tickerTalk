"""Tests for chat analysis scoring, labels, missing-data handling and wording.

No network calls or model loads: yfinance, news and FinBERT are faked.
"""

import json
import math
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "web")))

from application.use_cases.run_stock_analysis import StockAnalysisUseCase
from services.agent_service import AgentService
from services.agent_tools import ToolExecutor
from services.formatting_service import FormattingService
from src.agent_improved import (
    FUNDAMENTALS_MISSING,
    NOT_ENOUGH_DATA,
    SHORT_HISTORY_NOTE,
    TECHNICALS_MISSING,
    StockAnalysisAgentImproved,
    build_horizon_summaries,
    horizon_label,
)
from src.tools.base import ResultStatus, ToolResult, is_finite
from src.tools.fundamental_analysis import FundamentalAnalysis
from src.tools.sentiment_analysis import SentimentAnalyzer
from src.tools.technical_analysis import TechnicalAnalysis


def _agent() -> StockAnalysisAgentImproved:
    return StockAnalysisAgentImproved.__new__(StockAnalysisAgentImproved)


def _fundamental(data):
    return _agent().get_fundamental_recommendation(data)


def _technical(data):
    return _agent().get_technical_recommendation(data)


def _component(score=60, summary="margins are stable", has_data=True):
    return {
        "label": "BUY",
        "summary": summary,
        "score": score,
        "confidence": 50,
        "has_data": has_data,
    }


def _agent_with(fundamental, technical, sentiment):
    agent = _agent()
    agent.analyze_stock = lambda ticker: {"fundamental_analysis": {}, "technical_analysis": {}}
    agent.get_fundamental_recommendation = lambda data: fundamental
    agent.get_technical_recommendation = lambda data: technical
    agent._get_sentiment_recommendation = lambda ticker: sentiment
    return agent


def _use_case_result(fundamental, technical, sentiment):
    market = MagicMock(spec=["get_quote"])
    market.get_quote.return_value = SimpleNamespace(name="Test Co", price=10.0, currency="USD")
    legacy = MagicMock()
    legacy.get_recommendation.return_value = {
        "fundamental": fundamental,
        "technical": technical,
        "sentiment": sentiment,
    }
    use_case = StockAnalysisUseCase(
        market_data=market,
        news_adapter=MagicMock(),
        sentiment_adapter=MagicMock(),
        company_lookup=MagicMock(),
        legacy_agent=legacy,
    )
    use_case.resolve_symbol = lambda query: "TEST"
    return use_case.run("TEST")


def _service_analysis(fundamental, technical, sentiment):
    """Run the real use case output through StockAnalysisService."""
    unified = _use_case_result(fundamental, technical, sentiment)
    with (
        patch("services.stock_service.StockAnalysisUseCase"),
        patch("services.stock_service.YahooFinanceAdapter"),
        patch("services.stock_service.FinnhubNewsAdapter"),
        patch("services.stock_service.FinbertSentimentAdapter"),
        patch("services.stock_service.YahooCompanyLookupAdapter"),
    ):
        from services.stock_service import StockAnalysisService

        service = StockAnalysisService(repository=MagicMock())
    service.use_case.run.return_value = unified
    return service.get_analysis("TEST", "Test Co")


# ---------------------------------------------------------------- debt-to-equity


@pytest.mark.parametrize("raw, ratio, score", [(18.74, 0.1874, 100.0), (152.4, 1.524, 59.6)])
def test_debt_to_equity_is_converted_from_percent_once(raw, ratio, score):
    metrics = FundamentalAnalysis()._extract_metrics({"debtToEquity": raw})
    assert metrics["debt_to_equity"] == pytest.approx(ratio)
    result = _fundamental({"debt_to_equity": metrics["debt_to_equity"]})
    assert result["score"] == score


@pytest.mark.parametrize("raw", [-50, None, float("nan"), float("inf"), "Infinity", "n/a"])
def test_unusable_debt_to_equity_is_excluded(raw):
    metrics = FundamentalAnalysis()._extract_metrics({"debtToEquity": raw})
    assert metrics["debt_to_equity"] is None
    result = _fundamental({"debt_to_equity": metrics["debt_to_equity"]})
    assert result["has_data"] is False


def test_debt_to_equity_displays_as_multiple():
    assert "Low debt-to-equity (0.19x)" in _fundamental({"debt_to_equity": 0.1874})["summary"]
    agent = _agent()
    agent.fundamental_analyzer = MagicMock()
    agent.fundamental_analyzer.analyze.return_value = {"debt_to_equity": 0.1874}
    agent.technical_analyzer = MagicMock()
    agent.technical_analyzer.analyze.return_value = {}
    assert agent.analyze_stock("TEST")["fundamental_summary"][0].startswith(
        "debt_to_equity: 0.19x"
    )


# ---------------------------------------------------------------- horizon labels


@pytest.mark.parametrize(
    "score, label",
    [(70, "BUY"), (69.99, "HOLD"), (40, "HOLD"), (39.99, "SELL"), (10, "SELL")],
)
def test_horizon_labels_follow_engine(score, label):
    assert horizon_label(score) == label
    component = _component(score)

    analysis = _service_analysis(component, component, component)
    agent_recs = _agent_with(component, component, component).get_recommendation("TEST")
    for term in ("short_term", "medium_term", "long_term"):
        # Weighted sums of the same score can differ from it by float error at the boundary
        expected = {label} if score not in (69.99, 39.99) else {label, horizon_label(score + 0.01)}
        assert analysis.recommendations[term]["label"] in expected
        assert agent_recs[term]["label"] in expected
        assert "STRONG" not in analysis.recommendations[term]["label"]


def test_strong_sell_uses_sell_badge():
    badge = FormattingService.heatmap("STRONG SELL")
    assert "badge-sell" in badge and "▼▼" in badge
    fallback = FormattingService().build_analysis_fallback_html(
        {"recommendations": {"short_term": {"label": "STRONG SELL"}}}, "TEST"
    )
    assert "badge-sell'>▼▼ STRONG SELL" in fallback


# ---------------------------------------------------------------- missing / zero indicators


def _history(rows, trailing_nan=0):
    close = np.linspace(100, 130, rows)
    frame = pd.DataFrame(
        {"High": close + 1, "Low": close - 1, "Close": close, "Volume": np.full(rows, 1000.0)}
    )
    if trailing_nan:
        blank = pd.DataFrame(
            {"High": np.nan, "Low": np.nan, "Close": np.nan, "Volume": 0.0},
            index=range(rows, rows + trailing_nan),
        )
        frame = pd.concat([frame, blank])
    return frame


def _analyze_history(frame):
    with patch("src.tools.technical_analysis.yf.Ticker") as ticker:
        ticker.return_value.history.return_value = frame
        return TechnicalAnalysis().analyze("TEST")


def test_nan_rows_are_dropped_and_short_history_has_no_sma200():
    data = _analyze_history(_history(60, trailing_nan=1)).data
    assert data["current_price"] == pytest.approx(130)
    assert data["above_sma_20"] is True
    assert data["above_sma_50"] is True
    assert data["above_sma_200"] is None


def test_nan_rows_do_not_count_toward_minimum_history():
    assert _analyze_history(_history(49, trailing_nan=5)).status == ResultStatus.NO_DATA


def test_missing_sma200_is_not_counted_as_below():
    base = {"above_sma_20": True, "above_sma_50": True}
    missing = _technical({**base, "above_sma_200": None})
    below = _technical({**base, "above_sma_200": False})

    assert "SMA200" not in missing["summary"]
    assert SHORT_HISTORY_NOTE in missing["summary"]
    assert missing["score"] > below["score"]
    assert missing["confidence"] < below["confidence"]


def test_short_history_note_is_shown_for_long_horizon_only():
    technical = _technical({"above_sma_20": True, "above_sma_200": None})
    summaries = build_horizon_summaries(_component(), technical, _component())

    assert SHORT_HISTORY_NOTE in summaries["long"]
    assert SHORT_HISTORY_NOTE not in summaries["short"]
    assert SHORT_HISTORY_NOTE not in summaries["medium"]


def test_zero_stochastic_is_counted():
    result = _technical({"stoch_k": 0.0, "stoch_d": 0.0})
    assert result["has_data"] is True
    assert result["confidence"] == pytest.approx(100 / 9, abs=0.1)
    assert "Stochastic oversold" in result["summary"]


def test_non_finite_indicators_are_excluded_from_score_and_coverage():
    alone = _technical({"rsi": 50})
    with_nans = _technical(
        {
            "rsi": 50,
            "stoch_k": math.nan,
            "stoch_d": 10,
            "mfi": math.nan,
            "macd_hist": math.nan,
            "current_price": 100,
            "adx": math.nan,
            "bb_upper": math.nan,
            "bb_lower": math.nan,
            "bb_width": math.nan,
        }
    )
    assert (with_nans["score"], with_nans["confidence"]) == (alone["score"], alone["confidence"])


def test_is_finite():
    assert is_finite(0) and is_finite(np.float32(0))
    assert not any(is_finite(v) for v in (None, math.nan, math.inf, True, "1"))


def test_indicator_context_prints_na_not_nan():
    data = {
        key: math.nan
        for key in (
            "current_price price_change rsi stoch_k stoch_d macd macd_signal macd_hist adx "
            "adx_positive adx_negative bb_upper bb_middle bb_lower sma_20 sma_50 sma_200 ema_20 "
            "obv mfi"
        ).split()
    }
    with patch("src.tools.technical_analysis.TechnicalAnalysis") as analyzer:
        analyzer.return_value.analyze.return_value = SimpleNamespace(data=data)
        context = AgentService._build_indicator_context(
            None, "macd rsi stoch adx bollinger sma obv mfi", "TEST"
        )
    values = context.split("\n[Use these")[0]
    assert "nan" not in values.lower()
    assert "$N/A" not in values
    assert "Status: N/A" in values
    assert "MFI: N/A" in values


def test_indicator_context_describes_macd_position():
    data = {"current_price": 10.0, "macd": 1.0, "macd_signal": 0.5, "macd_hist": 0.5, "mfi": 0.0}
    with patch("src.tools.technical_analysis.TechnicalAnalysis") as analyzer:
        analyzer.return_value.analyze.return_value = SimpleNamespace(data=data)
        context = AgentService._build_indicator_context(None, "macd mfi", "TEST")
    assert "Status: MACD above its signal line" in context
    assert "MFI: 0.00" in context


# ---------------------------------------------------------------- MACD / RSI / Bollinger


@pytest.mark.parametrize("hist", [1.5, -1.5])
def test_macd_score_does_not_depend_on_share_price_level(hist):
    low = _technical({"macd_hist": hist, "current_price": 100})
    high = _technical({"macd_hist": hist * 10, "current_price": 1000})
    assert low["score"] == high["score"]
    assert low["score"] == (75.0 if hist > 0 else 25.0)
    side = "above" if hist > 0 else "below"
    assert low["summary"] == f"MACD {side} its signal line"


def test_macd_flat_and_invalid():
    assert _technical({"macd_hist": 0, "current_price": 100})["score"] == 50.0
    for price in (0, -1, None, math.nan):
        assert _technical({"macd_hist": 1, "current_price": price})["has_data"] is False


@pytest.mark.parametrize("rsi, score", [(30, 80.0), (29.9, 80.1), (15, 90.0), (0, 100.0)])
def test_rsi_oversold_is_continuous(rsi, score):
    assert _technical({"rsi": rsi})["score"] == score


@pytest.mark.parametrize(
    "price, width, score",
    [
        (80, 0.05, 100.0),
        (80, 0.15, 92.5),
        (80, 0.25, 85.0),
        (120, 0.25, 15.0),  # volatility pulls an overbought reading up toward neutral
        (100, 0.25, 50.0),
    ],
)
def test_bollinger_volatility_pulls_toward_neutral(price, width, score):
    data = {"current_price": price, "bb_upper": 110, "bb_lower": 90, "bb_width": width}
    assert _technical(data)["score"] == score


# ---------------------------------------------------------------- no data is not HOLD


def test_components_without_data_are_marked():
    fundamental = _fundamental({})
    technical = _technical({})
    assert (fundamental["has_data"], fundamental["label"], fundamental["summary"]) == (
        False,
        "N/A",
        FUNDAMENTALS_MISSING,
    )
    assert (technical["has_data"], technical["label"], technical["summary"]) == (
        False,
        "N/A",
        TECHNICALS_MISSING,
    )


def test_components_that_raise_are_marked_without_leaking_errors():
    assert _fundamental({"pe_ratio": "bad"})["has_data"] is False
    technical = _technical(None)
    assert technical["has_data"] is False
    assert technical["summary"] == TECHNICALS_MISSING


@pytest.mark.parametrize(
    "has_fundamental, has_technical, unrated",
    [
        (True, False, {"short"}),
        (False, True, {"medium", "long"}),
        (False, False, {"short", "medium", "long"}),
    ],
)
def test_unrated_horizons_show_na_in_card_and_json(has_fundamental, has_technical, unrated):
    fundamental = _component() if has_fundamental else _fundamental({})
    technical = _component(summary="Price above SMA50") if has_technical else _technical({})
    sentiment = _component(summary="No usable recent news", has_data=False)

    analysis = _service_analysis(fundamental, technical, sentiment)
    agent_recs = _agent_with(fundamental, technical, sentiment).get_recommendation("TEST")

    for horizon in ("short", "medium", "long"):
        for recs in (analysis.recommendations, agent_recs):
            term = recs[f"{horizon}_term"]
            if horizon in unrated:
                assert term["label"] == "N/A"
                assert term["score"] is None
                assert term["summary"].endswith(f": {NOT_ENOUGH_DATA}")
                assert FormattingService._parse_summary_sections(term["summary"]) != {
                    "fundamental": "",
                    "technical": "",
                    "sentiment": "",
                }
            else:
                assert term["label"] in ("BUY", "HOLD", "SELL")

    json.dumps(analysis.recommendations, allow_nan=False)
    card = FormattingService().format_analysis_html(analysis)
    assert "badge-na" in card
    assert NOT_ENOUGH_DATA in card


def test_na_fundamental_summary_is_shown_under_fundamental_heading():
    html = FormattingService()._format_recommendations(
        {"medium_term": {"label": "N/A", "summary": f"Fundamentals: {NOT_ENOUGH_DATA}"}}
    )
    assert "reason-preview-fundamental" in html
    assert "reason-preview-technical" not in html
    assert "Fundamentals:" not in html


def test_missing_technical_note_survives_reason_filters():
    summaries = build_horizon_summaries(_component(), _technical({}), _component())
    assert f"Technical: {TECHNICALS_MISSING}" in summaries["medium"]
    assert f"Technical: {TECHNICALS_MISSING}" in summaries["long"]


# ---------------------------------------------------------------- sentiment


def _probs(positive=0.0, negative=0.0, neutral=0.0):
    return {
        "label": "x",
        "probabilities": {"positive": positive, "negative": negative, "neutral": neutral},
    }


def _sentiment(articles, readings, status=ResultStatus.SUCCESS, error=None):
    agent = _agent()
    agent.sentiment_analyzer = SentimentAnalyzer.__new__(SentimentAnalyzer)
    agent.sentiment_analyzer.analyze_text = lambda text: readings[text]
    agent.news_agent = MagicMock()
    agent.news_agent.fetch.return_value = ToolResult(
        status=status, data={"news": articles}, error=error
    )
    with patch.object(
        SentimentAnalyzer, "model_available", new_callable=PropertyMock, return_value=True
    ):
        return agent._get_sentiment_recommendation("TEST")


def test_sentiment_summary_counts_and_no_split_characters():
    readings = {
        "p": _probs(positive=0.6, neutral=0.4),
        "n": _probs(negative=0.6, neutral=0.4),
        "u": _probs(neutral=1),
    }
    articles = [{"headline": h} for h in ("p", "p", "n", "u", "u")]
    result = _sentiment(articles, readings)
    assert result["summary"] == "Neutral news (2 positive / 1 negative / 2 neutral of 5 articles)"
    assert result["has_data"] is True
    assert FormattingService._split_reason_items(result["summary"]) == [result["summary"]]


def test_unavailable_readings_are_discarded_and_the_rest_used_at_full_weight():
    readings = {"good": _probs(positive=1), "bad": _probs()}
    for article in ({"headline": "good", "summary": "bad"}, {"headline": "bad", "summary": "good"}):
        result = _sentiment([article, {"headline": "bad", "summary": "bad"}], readings)
        assert result["score"] == 100.0
        assert result["article_count"] == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"articles": [{"headline": "bad", "summary": "bad"}]},
        {"articles": []},
        {"articles": [], "status": ResultStatus.NO_DATA, "error": "No news articles found"},
    ],
)
def test_no_usable_articles(kwargs):
    result = _sentiment(readings={"bad": _probs()}, **kwargs)
    assert result["summary"] == "No usable recent news"
    assert (result["score"], result["confidence"], result["has_data"]) == (50, 0, False)


def test_sentiment_analysis_error():
    result = _sentiment([{"headline": "missing"}], readings={})
    assert result["summary"] == "Sentiment unavailable (analysis error)"
    assert (result["label"], result["has_data"]) == ("NEUTRAL", False)


# ---------------------------------------------------------------- wording


def test_crossover_and_news_wording():
    technical = _technical(
        {"sma_20_cross_50": True, "sma_50_cross_200": True, "above_sma_200": True}
    )
    summaries = build_horizon_summaries(_component(), technical, _component(summary="Neutral"))

    assert "News tone (past 7 days): Neutral" in summaries["short"]
    assert "SMA20 crossed above SMA50 on latest bar" in summaries["short"]
    assert "Golden cross: SMA50 crossed above SMA200 on latest bar" in summaries["long"]
    assert "SMA20 crossed" not in summaries["long"]


def test_tooltips_keep_acronym_capitals():
    html = FormattingService.add_tooltips("MACD above its signal line with RSI and Adx")
    assert ">MACD</span>" in html
    assert ">RSI</span>" in html
    assert ">Adx</span>" in html


def test_card_risk_note_has_disclaimer():
    disclaimer = "Rule-based signals, not backtested and not personalized investment advice."
    fmt = FormattingService()
    assert disclaimer in fmt._format_recommendations({})
    assert disclaimer in fmt.build_analysis_fallback_html({}, "TEST")


# ---------------------------------------------------------------- snapshot


@pytest.mark.parametrize("trailing, forward", [(25.0, 20.0), (None, 20.0)])
def test_snapshot_keeps_trailing_and_forward_pe_apart(trailing, forward):
    with patch("yfinance.Ticker") as ticker:
        ticker.return_value.info = {"trailingPE": trailing, "forwardPE": forward}
        ticker.return_value.fast_info = SimpleNamespace(
            last_price=1.0, year_high=2.0, year_low=0.5, three_month_average_volume=1000.0
        )
        repo = MagicMock()
        repo.get_ownership_breakdown.return_value = {}
        payload, _ = ToolExecutor(repo, MagicMock())._get_stock_snapshot({"ticker": "test"})
    data = json.loads(payload)
    assert (data["trailing_pe"], data["forward_pe"]) == (trailing, forward)
    assert data["avg_volume_3m"] == 1000.0
    assert "pe_ratio" not in data and "volume" not in data
