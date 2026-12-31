"""Unit tests for recommendation engine upgrades, home-page parity, universe & diversification."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.analysis.buy_recommendations import (
    DEFAULT_BUY_CANDIDATES,
    BuyRecommendationCandidate,
    build_horizon_buy_recommendations,
    build_horizon_watchlist_recommendations,
)
from core.analysis.recommendation_engine import (
    ComponentScores,
    apply_confidence_shrinkage,
    compute_weighted_score,
    evaluate_horizon_recommendation,
    get_effective_weights,
    has_horizon_data,
)


def test_missing_sentiment_weight_renormalization():
    scores_no_sent = ComponentScores(
        fundamental=80.0,
        technical=74.0,
        sentiment=50.0,
        sentiment_has_data=False,
    )
    short_w = get_effective_weights("short", scores_no_sent)
    assert short_w["technical"] == 1.0
    assert short_w["sentiment"] == 0.0
    # Without neutral-50 drag, short score stays 74.0 (BUY) instead of 69.2 (HOLD)
    assert round(compute_weighted_score("short", scores_no_sent), 2) == 74.0

    med_w = get_effective_weights("medium", scores_no_sent)
    assert abs(med_w["fundamental"] - (0.55 / 0.90)) < 1e-6
    assert abs(med_w["technical"] - (0.35 / 0.90)) < 1e-6
    assert med_w["sentiment"] == 0.0


def test_low_confidence_shrinkage_dampens_thin_profiles_but_preserves_full_confidence():
    assert apply_confidence_shrinkage(84.0, None) == 84.0
    assert apply_confidence_shrinkage(84.0, 100.0) == 84.0
    # At 20% confidence, 84.0 shrinks toward 50.0: 50 + 34 * 0.60 = 70.4; at 10% -> 68.7 (< BUY)
    assert round(apply_confidence_shrinkage(84.0, 10.0), 2) == 68.7

    thin_scores = ComponentScores(
        fundamental=82.0,
        technical=75.0,
        sentiment=50.0,
        sentiment_has_data=False,
        fundamental_confidence=15.0,
        technical_confidence=80.0,
    )
    evaluated = evaluate_horizon_recommendation("long", thin_scores)
    assert evaluated["rating"] == "hold"
    assert evaluated["score"] < 70.0


def test_risk_guardrails_cap_buy_at_hold():
    strong_scores = ComponentScores(
        fundamental=82.0,
        technical=84.0,
        sentiment=75.0,
        fundamental_confidence=90.0,
        technical_confidence=90.0,
        sentiment_confidence=80.0,
    )
    short_eval = evaluate_horizon_recommendation(
        "short", strong_scores, risk_flags=["earnings_soon"]
    )
    assert short_eval["raw_rating"] == "buy"
    assert short_eval["rating"] == "hold"
    assert short_eval["guardrail"] is not None

    long_eval = evaluate_horizon_recommendation(
        "long", strong_scores, risk_flags=["severe_fundamental_distress"]
    )
    assert long_eval["raw_rating"] == "buy"
    assert long_eval["rating"] == "hold"
    assert long_eval["guardrail"] is not None


def test_unified_has_horizon_data_medium_requires_both():
    assert has_horizon_data("short", fundamental_has_data=False, technical_has_data=True) is True
    assert has_horizon_data("medium", fundamental_has_data=True, technical_has_data=False) is False
    assert has_horizon_data("medium", fundamental_has_data=True, technical_has_data=True) is True
    assert has_horizon_data("long", fundamental_has_data=True, technical_has_data=False) is True


def test_default_buy_candidates_expanded_to_55_unique_stocks():
    assert len(DEFAULT_BUY_CANDIDATES) == 55
    assert len(set(DEFAULT_BUY_CANDIDATES)) == 55
    # Verify newly added sectors (Utilities, Real Estate, Basic Materials) are represented
    for sym in ("NEE", "PLD", "LIN", "JPM", "XOM"):
        assert sym in DEFAULT_BUY_CANDIDATES


def test_sector_diversification_caps_top4_at_two_per_sector():
    candidates = [
        BuyRecommendationCandidate(
            symbol=f"TECH{i}",
            name=f"Tech Corp {i}",
            price=100.0,
            change_percent=1.2,
            fundamental_score=90.0 - i,
            fundamental_has_data=True,
            technical_score=88.0 - i,
            technical_has_data=True,
            sector="Technology",
        )
        for i in range(4)
    ] + [
        BuyRecommendationCandidate(
            symbol="JPM",
            name="JPMorgan",
            price=200.0,
            change_percent=0.8,
            fundamental_score=80.0,
            fundamental_has_data=True,
            technical_score=78.0,
            technical_has_data=True,
            sector="Financial Services",
        ),
        BuyRecommendationCandidate(
            symbol="LLY",
            name="Eli Lilly",
            price=800.0,
            change_percent=1.5,
            fundamental_score=79.0,
            fundamental_has_data=True,
            technical_score=77.0,
            technical_has_data=True,
            sector="Healthcare",
        ),
    ]
    buys = build_horizon_buy_recommendations(candidates, max_per_horizon=4)
    short_sectors = [item["sector"] for item in buys["short"]]
    assert len(short_sectors) == 4
    assert short_sectors.count("Technology") == 2
    assert "Financial Services" in short_sectors
    assert "Healthcare" in short_sectors


def test_watchlist_fallback_surfaces_near_threshold_setups():
    cand = BuyRecommendationCandidate(
        symbol="WATCH",
        name="Watchlist Co",
        price=55.0,
        change_percent=0.4,
        fundamental_score=65.0,
        fundamental_has_data=True,
        technical_score=66.0,
        technical_has_data=True,
        sector="Industrials",
    )
    buys = build_horizon_buy_recommendations([cand])
    watch = build_horizon_watchlist_recommendations([cand])
    assert buys["medium"] == []
    assert len(watch["medium"]) == 1
    assert watch["medium"][0]["symbol"] == "WATCH"
    assert watch["medium"][0]["rating"] == "watchlist"


def test_homepage_and_individual_engine_parity_across_all_horizons():
    """Given identical inputs, home-page ranking and evaluate_horizon_recommendation match 1:1."""
    cand = BuyRecommendationCandidate(
        symbol="MSFT",
        name="Microsoft",
        price=420.0,
        change_percent=0.9,
        fundamental_score=78.0,
        fundamental_has_data=True,
        fundamental_confidence=90.0,
        horizon_fund_scores={"medium": 76.0, "long": 82.0},
        technical_score=74.0,
        technical_has_data=True,
        technical_confidence=85.0,
        horizon_tech_scores={"short": 75.0, "medium": 72.0, "long": 70.0},
        sentiment_score=50.0,
        sentiment_has_data=False,
        sector="Technology",
    )
    buys = build_horizon_buy_recommendations([cand])
    for horizon in ("short", "medium", "long"):
        expected = evaluate_horizon_recommendation(
            horizon,
            ComponentScores(
                fundamental=cand.horizon_fund_scores.get(horizon, cand.fundamental_score),
                technical=cand.horizon_tech_scores[horizon],
                sentiment=50.0,
                fundamental_has_data=True,
                technical_has_data=True,
                sentiment_has_data=False,
                fundamental_confidence=90.0,
                technical_confidence=85.0,
            ),
        )
        assert len(buys[horizon]) == 1
        assert buys[horizon][0]["score"] == round(expected["score"], 1)
        assert buys[horizon][0]["rating"] == expected["rating"]
        assert buys[horizon][0]["effective_weights"] == expected["effective_weights"]
