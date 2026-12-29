"""Unit tests for multi-horizon home-page Buy recommendations."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

from flask import Flask

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
WEB_DIR = os.path.join(ROOT_DIR, "web")
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
if WEB_DIR not in sys.path:
    sys.path.insert(0, WEB_DIR)

from core.analysis.buy_recommendations import (  # noqa: E402
    BuyRecommendationCandidate,
    build_horizon_buy_recommendations,
    build_horizon_sell_recommendations,
)
from core.analysis.recommendation_engine import (  # noqa: E402
    ComponentScores,
    compute_weighted_score,
)
from routes.api_routes import init_api_routes  # noqa: E402
from services.stock import buy_recommendations as recs_svc  # noqa: E402


def _make_candidate(
    symbol: str,
    *,
    price: float = 100.0,
    change_percent: float = 1.25,
    fundamental: float = 50.0,
    fundamental_has_data: bool = True,
    technical: float = 50.0,
    technical_has_data: bool = True,
    sentiment: float = 50.0,
    sentiment_has_data: bool = True,
    horizon_tech_scores: dict | None = None,
) -> BuyRecommendationCandidate:
    return BuyRecommendationCandidate(
        symbol=symbol,
        name=f"{symbol} Corp",
        price=price,
        change_percent=change_percent,
        fundamental_score=fundamental,
        fundamental_has_data=fundamental_has_data,
        fundamental_summary=f"{symbol} strong margins",
        technical_score=technical,
        technical_has_data=technical_has_data,
        technical_summary=f"{symbol} bullish trend",
        horizon_tech_scores=horizon_tech_scores or {},
        sentiment_score=sentiment,
        sentiment_has_data=sentiment_has_data,
        sentiment_summary=f"{symbol} positive news",
    )


def test_build_horizon_buy_recommendations_uses_engine_weights_and_buy_threshold():
    # Short: 0.80*T + 0.20*S -> 0.80*80 + 0.20*75 = 79.0 (BUY)
    # Medium: 0.55*F + 0.35*T + 0.10*S -> 0.55*40 + 0.35*80 + 0.10*75 = 57.5 (HOLD)
    # Long: 0.80*F + 0.20*T -> 0.80*40 + 0.20*80 = 48.0 (HOLD)
    short_only = _make_candidate("MOM", fundamental=40.0, technical=80.0, sentiment=75.0)

    # Long: 0.80*85 + 0.20*60 = 80.0 (BUY)
    # Medium: 0.55*85 + 0.35*60 + 0.10*60 = 73.75 (BUY)
    # Short: 0.80*60 + 0.20*60 = 60.0 (HOLD)
    long_and_med = _make_candidate("VAL", fundamental=85.0, technical=60.0, sentiment=60.0)

    # Borderline HOLD across all horizons (69.9 < 70.0) — must NEVER be included
    hold_only = _make_candidate("HLD", fundamental=69.0, technical=69.0, sentiment=69.0)

    res = build_horizon_buy_recommendations([short_only, long_and_med, hold_only])

    assert [item["symbol"] for item in res["short"]] == ["MOM"]
    assert [item["symbol"] for item in res["medium"]] == ["VAL"]
    assert [item["symbol"] for item in res["long"]] == ["VAL"]

    expected_short = round(
        compute_weighted_score("short", ComponentScores(40.0, 80.0, 75.0)), 1
    )
    assert res["short"][0]["score"] == expected_short
    assert res["short"][0]["rating"] == "buy"
    assert res["short"][0]["sub_scores"] == {"technical": 80, "sentiment": 75}
    assert res["medium"][0]["sub_scores"] == {"fundamental": 85, "technical": 60, "sentiment": 60}
    assert res["long"][0]["sub_scores"] == {"fundamental": 85, "technical": 60}


def test_never_backfills_empty_horizon_and_caps_at_four():
    candidates = [
        _make_candidate(f"S{i}", fundamental=50.0, technical=75.0 + i, sentiment=80.0)
        for i in range(6)
    ]
    res = build_horizon_buy_recommendations(candidates, max_per_horizon=4)

    # 6 qualify for short -> capped at top 4 in descending score order
    assert [item["symbol"] for item in res["short"]] == ["S5", "S4", "S3", "S2"]
    # None qualify for long (0.80*50 + 0.20*80 = 56 < 70) -> honest empty list
    assert res["long"] == []


def test_respects_horizon_data_coverage_and_horizon_tech_scores():
    # Missing fundamental data -> excluded from medium & long, allowed in short
    no_fund = _make_candidate(
        "TECH",
        fundamental=95.0,
        fundamental_has_data=False,
        technical=50.0,
        technical_has_data=True,
        sentiment=80.0,
        horizon_tech_scores={"short": 85.0, "medium": 50.0, "long": 50.0},
    )
    res = build_horizon_buy_recommendations([no_fund])

    assert [item["symbol"] for item in res["short"]] == ["TECH"]
    assert res["short"][0]["score"] == 84.0
    assert res["medium"] == []
    assert res["long"] == []


def test_build_horizon_sell_recommendations_threshold_and_lowest_score_first():
    # Short sell: 0.80*20 + 0.20*30 = 22.0 (< 40 -> sell)
    # Long sell: 0.80*25 + 0.20*20 = 24.0 (< 40 -> sell)
    weakest = _make_candidate("WEAK", fundamental=25.0, technical=20.0, sentiment=30.0)
    # Short sell: 0.80*35 + 0.20*35 = 35.0 (< 40 -> sell)
    # Long hold: 0.80*55 + 0.20*35 = 51.0 (hold -> excluded)
    mild_sell = _make_candidate("MILD", fundamental=55.0, technical=35.0, sentiment=35.0)
    # Borderline hold: 40.0 (>= 40 -> hold, must never appear in sell)
    hold = _make_candidate("HLD", fundamental=40.0, technical=40.0, sentiment=40.0)

    res = build_horizon_sell_recommendations([mild_sell, hold, weakest])

    assert [item["symbol"] for item in res["short"]] == ["WEAK", "MILD"]
    assert res["short"][0]["rating"] == "sell"
    assert res["short"][0]["score"] < res["short"][1]["score"]
    assert [item["symbol"] for item in res["long"]] == ["WEAK"]


def test_api_endpoint_warming_ready_stale_and_unavailable():
    recs_svc.reset_buy_recommendations_state()
    mock_stock_service = MagicMock()

    app = Flask(__name__)
    app.register_blueprint(init_api_routes(mock_stock_service))
    client = app.test_client()

    # 1. Cold cache returns warming immediately without blocking
    with patch.object(recs_svc, "trigger_async_refresh", return_value=True) as mock_trigger:
        resp = client.get("/api/buy-recommendations")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["status"] == "warming"
        assert body["counts"] == {"short": 0, "medium": 0, "long": 0}
        assert "disclaimer" in body
        mock_trigger.assert_called_once()

    # 2. Warm cache returns ready snapshot
    ready_payload = {
        "status": "ready",
        "horizons": {
            "short": [{"symbol": "NVDA", "score": 82.0, "rating": "buy"}],
            "medium": [],
            "long": [{"symbol": "MSFT", "score": 78.5, "rating": "buy"}],
        },
        "counts": {"short": 1, "medium": 0, "long": 1},
        "universe_size": 28,
        "evaluated_count": 28,
        "timestamp": "2026-12-29T19:40:00Z",
        "stale": False,
        "disclaimer": "Rule-based signals, not backtested and not personalized investment advice.",
    }
    with patch.object(recs_svc, "compute_buy_recommendations", return_value=ready_payload):
        assert recs_svc.warm_buy_recommendations_cache(mock_stock_service) is True

    resp = client.get("/api/buy-recommendations")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ready"
    assert body["stale"] is False
    assert body["counts"] == {"short": 1, "medium": 0, "long": 1}

    # 3. Expired cache + failed refresh serves last-known-good snapshot marked stale=True
    recs_svc.buy_recommendations_cache.clear()
    with patch.object(recs_svc, "trigger_async_refresh", return_value=True):
        resp = client.get("/api/buy-recommendations")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["status"] == "ready"
        assert body["stale"] is True
        assert body["horizons"]["short"][0]["symbol"] == "NVDA"

    # 4. Cold cache after recent failed refresh returns unavailable
    recs_svc.reset_buy_recommendations_state()
    with patch.object(
        recs_svc,
        "compute_buy_recommendations",
        return_value=recs_svc._empty_payload("unavailable"),
    ):
        assert recs_svc.warm_buy_recommendations_cache(mock_stock_service) is False

    resp = client.get("/api/buy-recommendations")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "unavailable"

    recs_svc.reset_buy_recommendations_state()
