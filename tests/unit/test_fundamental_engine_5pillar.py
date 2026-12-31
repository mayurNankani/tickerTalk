"""Unit tests for the pure 5-pillar fundamental analysis engine and Fundamentals UI tab."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "web")):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.analysis.fundamental import (
    PILLAR_ORDER,
    analyze_fundamental,
    normalize_sector,
    to_legacy_fundamental_dict,
)
from models import StockAnalysis
from services.formatting_service import FormattingService
from src.scoring.fundamental import get_sector_weights, score_fundamental


def test_normalize_sector_maps_all_11_gics_sectors():
    expected = {
        "Technology": "Technology",
        "Communication Services": "Communication Services",
        "Consumer Cyclical": "Consumer Cyclical",
        "Consumer Defensive": "Consumer Defensive",
        "Healthcare": "Healthcare",
        "Financial Services": "Financial Services",
        "Industrials": "Industrials",
        "Energy": "Energy",
        "Utilities": "Utilities",
        "Real Estate": "Real Estate",
        "Basic Materials": "Basic Materials",
        "Financial": "Financial Services",
        "Materials": "Basic Materials",
    }
    for raw, canonical in expected.items():
        assert normalize_sector(raw) == canonical


def test_get_sector_weights_respects_sector_field():
    tech_w = get_sector_weights({"sector": "Technology"})
    fin_w = get_sector_weights({"sector": "Financial Services"})
    energy_w = get_sector_weights({"sector": "Energy"})
    assert tech_w["growth"] > energy_w["growth"]
    assert fin_w["profitability"] > tech_w["profitability"]
    assert abs(sum(tech_w.values()) - 1.0) < 1e-6


def test_financials_profile_scores_bank_fairly_without_liquidity_penalty():
    jpm_data = {
        "sector": "Financial Services",
        "pe_ratio": 12.5,
        "forward_pe": 11.8,
        "price_to_book": 1.6,
        "return_on_equity": 0.16,
        "return_on_assets": 0.013,
        "profit_margins": 0.31,
        "operating_margins": 0.38,
        "revenue_growth": 0.09,
        "earnings_growth": 0.12,
        "debt_to_equity": 2.4,  # Structurally high for banks
        "current_ratio": None,
        "quick_ratio": None,
    }
    report = analyze_fundamental(jpm_data, symbol="JPM")
    assert report.has_data is True
    assert report.profile_type == "financials"
    assert report.score >= 65.0
    # Industrial liquidity ratios should be skipped for financials
    bs_keys = {m.key for m in report.pillars["balance_sheet"].metrics}
    assert "current_ratio" not in bs_keys
    assert "quick_ratio" not in bs_keys


def test_consumer_defensive_thin_margin_retailer_not_unfairly_penalized():
    cost_like = {
        "sector": "Consumer Defensive",
        "pe_ratio": 24.0,
        "forward_pe": 21.5,
        "enterprise_to_ebitda": 14.5,
        "profit_margins": 0.035,
        "operating_margins": 0.045,
        "gross_margins": 0.13,
        "return_on_equity": 0.28,
        "return_on_assets": 0.10,
        "revenue_growth": 0.07,
        "earnings_growth": 0.11,
        "market_cap": 200e9,
        "free_cash_flow": 7.5e9,
        "total_revenue": 220e9,
        "net_income": 7.0e9,
        "total_cash": 12e9,
        "total_debt": 8e9,
        "ebitda": 11e9,
    }
    report = analyze_fundamental(cost_like, symbol="COST")
    assert report.canonical_sector == "Consumer Defensive"
    assert report.score >= 60.0
    assert report.pillars["cash_flow"].has_data is True
    assert report.pillars["cash_flow"].score >= 60.0


def test_unprofitable_growth_flagged_and_capped_no_silent_inflation():
    unprofitable = {
        "sector": "Technology",
        "pe_ratio": -25.0,
        "price_to_sales": 14.0,
        "enterprise_to_revenue": 13.5,
        "revenue_growth": 0.28,
        "profit_margins": -0.18,
        "operating_margins": -0.15,
        "gross_margins": 0.72,
        "free_cash_flow": -250e6,
        "operating_cash_flow": -180e6,
        "total_revenue": 1.2e9,
        "market_cap": 16e9,
    }
    report = analyze_fundamental(unprofitable, symbol="LOSS")
    assert report.profile_type == "unprofitable_growth"
    assert report.score <= 66.0
    assert report.horizons["long"].score <= 58.0
    flag_codes = {f.code for f in report.risk_flags}
    assert "unprofitable" in flag_codes
    assert "negative_fcf" in flag_codes


def test_buyback_negative_equity_flagged_as_low_severity_and_excludes_distorted_roe():
    mcd_like = {
        "sector": "Consumer Cyclical",
        "pe_ratio": 22.0,
        "forward_pe": 20.0,
        "price_to_book": -18.0,
        "book_value": -8.5,
        "operating_margins": 0.44,
        "profit_margins": 0.32,
        "return_on_equity": -1.4,
        "return_on_assets": 0.14,
        "free_cash_flow": 7e9,
        "market_cap": 190e9,
        "total_revenue": 25e9,
        "net_income": 8e9,
    }
    report = analyze_fundamental(mcd_like, symbol="MCD")
    neg_eq = [f for f in report.risk_flags if f.code == "negative_equity"]
    assert len(neg_eq) == 1
    assert neg_eq[0].severity == "low"
    prof_keys = {m.key for m in report.pillars["profitability"].metrics}
    assert "return_on_equity" not in prof_keys


def test_continuity_no_step_cliffs_across_pe_boundaries():
    base = {
        "sector": "Industrials",
        "operating_margins": 0.15,
        "revenue_growth": 0.08,
        "debt_to_equity": 0.7,
    }
    for boundary in (10.0, 15.0, 20.0, 30.0):
        s_low = analyze_fundamental({**base, "pe_ratio": boundary - 0.05}).score
        s_high = analyze_fundamental({**base, "pe_ratio": boundary + 0.05}).score
        assert abs(s_low - s_high) <= 1.5, f"Cliff detected at P/E={boundary}: {s_low} vs {s_high}"


def test_zero_margin_preserved_and_percentages_formatted_cleanly():
    data = {
        "sector": "Industrials",
        "operating_margins": 0.0,
        "revenue_growth": 0.1523,
        "pe_ratio": 18.0,
    }
    report = analyze_fundamental(data, symbol="ZERO")
    op_metrics = [m for m in report.pillars["profitability"].metrics if m.key == "operating_margins"]
    assert len(op_metrics) == 1
    assert op_metrics[0].formatted_value == "0.0%"
    assert "15.2%" in report.summary
    assert "0.1523" not in report.summary


def test_distinct_medium_and_long_horizon_fundamental_subscores():
    # High growth + rich valuation, weaker balance sheet -> medium > long
    data = {
        "sector": "Technology",
        "forward_pe": 38.0,
        "revenue_growth": 0.32,
        "earnings_growth": 0.40,
        "earnings_quarterly_growth": 0.45,
        "operating_margins": 0.12,
        "free_cash_flow": 50e6,
        "total_revenue": 2e9,
        "market_cap": 30e9,
        "total_cash": 100e6,
        "total_debt": 1.2e9,
        "ebitda": 250e6,
    }
    report = analyze_fundamental(data, symbol="GROW")
    assert set(report.pillars.keys()) == set(PILLAR_ORDER)
    assert report.horizons["medium"].score != report.horizons["long"].score
    assert report.horizons["medium"].score > report.horizons["long"].score


def test_fundamentals_detail_tab_and_horizon_score_strip_render_in_card_html():
    fund_dict = score_fundamental(
        {
            "sector": "Technology",
            "pe_ratio": 24.0,
            "forward_pe": 21.0,
            "enterprise_to_ebitda": 16.0,
            "operating_margins": 0.30,
            "gross_margins": 0.65,
            "profit_margins": 0.25,
            "return_on_equity": 0.35,
            "return_on_assets": 0.18,
            "revenue_growth": 0.14,
            "earnings_growth": 0.18,
            "free_cash_flow": 90e9,
            "market_cap": 2800e9,
            "total_revenue": 380e9,
            "net_income": 95e9,
            "total_cash": 60e9,
            "total_debt": 90e9,
            "ebitda": 130e9,
        },
        symbol="AAPL",
    )
    analysis = StockAnalysis(
        ticker="AAPL",
        company_name="Apple Inc.",
        quote={"price": 210.0, "currency": "USD", "name": "Apple Inc."},
        recommendations={
            "fundamental": fund_dict,
            "fundamental_report": fund_dict["fundamental_report"],
            "short_term": {
                "label": "BUY",
                "summary": "Technical: Uptrend",
                "score": 76.2,
                "confidence": 84.0,
                "effective_weights": {"technical": 1.0},
                "sub_scores": {"technical": 76.2, "sentiment": None},
            },
            "medium_term": {
                "label": "BUY",
                "summary": "Fundamentals: Strong FCF | Technical: Uptrend",
                "score": 74.5,
                "confidence": 88.0,
                "effective_weights": {"fundamental": 0.6111, "technical": 0.3889},
                "sub_scores": {"fundamental": 78.0, "technical": 69.0, "sentiment": None},
            },
            "long_term": {
                "label": "BUY",
                "summary": "Fundamentals: Strong margins",
                "score": 79.1,
                "confidence": 90.0,
                "effective_weights": {"fundamental": 0.8, "technical": 0.2},
                "sub_scores": {"fundamental": 81.0, "technical": 71.5},
            },
        },
        news={},
        price_history={},
        fundamental_report=fund_dict["fundamental_report"],
    )
    rendered = FormattingService().format_analysis_html(analysis)
    assert "data-ticker='AAPL'" in rendered
    assert "Fundamentals</button>" in rendered
    assert "5-Pillar Fundamental Breakdown" in rendered
    assert "horizon-btn-score" in rendered
    assert "horizon-score-strip" in rendered
    assert "Sentiment N/A (re-normalized)" in rendered
