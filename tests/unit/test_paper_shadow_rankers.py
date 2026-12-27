"""Unit & regression tests for TickerTradeLab shadow rankers, T-1 daily context
provider, engine/worker shadow isolation, and offline evaluators.

100% isolated mocks/fixtures — zero live network calls.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from adapters.paper_trading.daily_context import (
    PreMarketDailyContextProvider,
    filter_prior_day_candles,
)
from adapters.paper_trading.sqlite_repository import PaperTradingRepository
from application.paper_trading.engine import PaperTradingEngine
from application.paper_trading.worker import PaperTradingWorker
from core.models.price import Candle, PriceHistory
from core.paper_trading import constants as c
from core.paper_trading.features import FEATURE_SCHEMA_VERSION, Features
from core.paper_trading.ranking import RuleRanker
from core.paper_trading.shadow_rankers import (
    BalancedMomentumPullbackRanker,
    DailyContextOverlayShadowRanker,
    DailyContextSnapshot,
    VwapDistanceOverVolatilityRanker,
    VwapPullbackContrastRanker,
    daily_context_multiplier,
    default_shadow_rankers,
)
from scripts import evaluate_paper_shadow_rankers as shadow_eval
from scripts import evaluate_technical_signals as tech_eval

NY = ZoneInfo("America/New_York")


# ---------------------------------------------------------------------------
# Helpers & fixtures
# ---------------------------------------------------------------------------


def _make_feature(
    symbol: str,
    *,
    session_date: str = "2026-12-21",
    close: float = 100.0,
    return_30m: float = 0.008,
    vwap_distance: float | None = 0.003,
    volatility: float = 0.001,
) -> Features:
    vwap = close / (1.0 + vwap_distance) if vwap_distance is not None else None
    return Features(
        schema_version=FEATURE_SCHEMA_VERSION,
        symbol=symbol,
        session_date=session_date,
        last_bar_at=f"{session_date}T10:00:00-05:00",
        close=close,
        return_30m=return_30m,
        vwap=vwap,
        vwap_distance=vwap_distance,
        volatility=volatility,
        vwap_coverage=1.0,
        window_missing_minutes=0,
        window_max_consecutive_missing=0,
        anchor_offset_minutes=0,
        minutes_since_open=30,
    )


def _trading_dates_before(end_exclusive: date, count: int) -> list[date]:
    days: list[date] = []
    cur = end_exclusive - timedelta(days=1)
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_daily_uptrend_candles(
    end_exclusive: date,
    count: int = 260,
    *,
    start_price: float = 100.0,
    step_pattern: tuple[float, ...] = (0.005, 0.004, 0.003, -0.0035, 0.0045),
) -> list[Candle]:
    days = _trading_dates_before(end_exclusive, count)
    candles: list[Candle] = []
    price = start_price
    for idx, day in enumerate(days):
        ret = step_pattern[idx % len(step_pattern)]
        prev = price
        price = prev * (1.0 + ret)
        open_p = prev + 0.3 * (price - prev)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0, tzinfo=NY),
                open=open_p,
                high=max(open_p, price) * 1.004,
                low=min(open_p, price) * 0.996,
                close=price,
                volume=1_500_000,
            )
        )
    return candles


def _make_spy_prior_candles(end_exclusive: date, count: int = 260) -> list[Candle]:
    return _make_daily_uptrend_candles(
        end_exclusive,
        count,
        start_price=500.0,
        step_pattern=(0.0005, 0.0003, -0.0002, 0.0004, 0.0002),
    )


def _minute_bar(at: datetime, price: float, volume: float = 100.0) -> dict:
    return {
        "timestamp": at.isoformat(),
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "volume": volume,
        "trade_value": volume * price,
    }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# 1. All 3 intraday shadow rankers + DailyContextOverlayShadowRanker
# ---------------------------------------------------------------------------


def _all_rankers_with_context():
    ctx = {
        "AAA": DailyContextSnapshot("AAA", "2026-12-18", "uptrend", rs_spy_3m=0.06, atr_pct=0.02),
        "BBB": DailyContextSnapshot("BBB", "2026-12-18", "neutral", rs_spy_3m=0.0, atr_pct=0.02),
        "CCC": DailyContextSnapshot(
            "CCC", "2026-12-18", "downtrend", rs_spy_3m=-0.05, atr_pct=0.06, earnings_soon=True
        ),
    }
    return [
        VwapDistanceOverVolatilityRanker(),
        BalancedMomentumPullbackRanker(),
        VwapPullbackContrastRanker(),
        DailyContextOverlayShadowRanker(ctx),
    ]


def test_default_shadow_rankers_ids_and_schema_versions():
    without_ctx = default_shadow_rankers()
    assert [r.ranker_id for r in without_ctx] == [
        "shadow-vwap-over-vol-v1",
        "shadow-balanced-mom-vwap-v1",
        "shadow-vwap-pullback-contrast-v1",
    ]

    with_ctx = default_shadow_rankers(daily_context_provider={})
    assert [r.ranker_id for r in with_ctx] == [
        "shadow-vwap-over-vol-v1",
        "shadow-balanced-mom-vwap-v1",
        "shadow-vwap-pullback-contrast-v1",
        "shadow-daily-context-mom-v1",
    ]
    for r in with_ctx:
        assert r.feature_schema_version == FEATURE_SCHEMA_VERSION


@pytest.mark.parametrize("ranker", _all_rankers_with_context(), ids=lambda r: r.ranker_id)
def test_shadow_rankers_determinism_order_invariance_and_edge_rows(ranker):
    rows = [
        _make_feature("AAA", return_30m=0.010, vwap_distance=0.003, volatility=0.0010),
        _make_feature("BBB", return_30m=0.008, vwap_distance=0.012, volatility=0.0012),
        _make_feature("CCC", return_30m=-0.004, vwap_distance=-0.002, volatility=0.0018),
    ]

    # Determinism
    s1 = ranker.score(rows)
    s2 = ranker.score(rows)
    assert s1 == s2

    # Order invariance (reversed & rotated)
    rev = ranker.score(list(reversed(rows)))
    rot = ranker.score([rows[1], rows[2], rows[0]])
    assert set(s1) == set(rev) == set(rot) == {"AAA", "BBB", "CCC"}
    for sym in s1:
        assert s1[sym] == pytest.approx(rev[sym], abs=1e-12)
        assert s1[sym] == pytest.approx(rot[sym], abs=1e-12)
        assert math.isfinite(s1[sym])

    # Empty-row safety
    assert dict(ranker.score([])) == {}

    # Single-row safety
    single = ranker.score([rows[0]])
    assert list(single.keys()) == ["AAA"]
    assert math.isfinite(single["AAA"])

    # Invalid / missing vwap_distance & NaN rows are safely skipped
    bad_rows = [
        _make_feature("NONE_VWAP", vwap_distance=None),
        _make_feature("NAN_VWAP", vwap_distance=float("nan")),
        rows[0],
    ]
    cleaned = ranker.score(bad_rows)
    assert "AAA" in cleaned
    if ranker.ranker_id != "shadow-daily-context-mom-v1":
        assert "NONE_VWAP" not in cleaned
        assert "NAN_VWAP" not in cleaned


def test_shadow_rankers_expected_contrast_ordering():
    # Equal momentum & volatility, but CHASE is heavily overextended above VWAP
    # expected_vol = 0.001 * sqrt(30) ≈ 0.00548 -> 1.5x threshold ≈ 0.00822
    pullback = _make_feature("PULLBACK", return_30m=0.010, vwap_distance=0.003, volatility=0.001)
    chase = _make_feature("CHASE", return_30m=0.010, vwap_distance=0.025, volatility=0.001)
    weak = _make_feature("WEAK", return_30m=-0.005, vwap_distance=-0.004, volatility=0.002)

    # 1. VwapDistanceOverVolatilityRanker favors larger normalized VWAP distance
    vwap_vol_scores = VwapDistanceOverVolatilityRanker().score([pullback, chase, weak])
    assert vwap_vol_scores["CHASE"] > vwap_vol_scores["PULLBACK"] > vwap_vol_scores["WEAK"]

    # 2. BalancedMomentumPullbackRanker penalizes overextended CHASE below disciplined PULLBACK
    balanced_scores = BalancedMomentumPullbackRanker().score([pullback, chase, weak])
    assert balanced_scores["PULLBACK"] > balanced_scores["CHASE"]

    # 3. VwapPullbackContrastRanker favors smooth positive momentum modestly above VWAP
    contrast_scores = VwapPullbackContrastRanker().score([pullback, chase, weak])
    assert contrast_scores["PULLBACK"] > contrast_scores["CHASE"]
    assert contrast_scores["PULLBACK"] > contrast_scores["WEAK"]

    # 4. DailyContextOverlayShadowRanker boosts uptrend+RS and penalizes downtrend+highATR+earnings
    up_ctx = DailyContextSnapshot("UP", "2026-12-18", "uptrend", rs_spy_3m=0.06, atr_pct=0.02)
    dn_ctx = DailyContextSnapshot(
        "DN", "2026-12-18", "downtrend", rs_spy_3m=-0.06, atr_pct=0.07, earnings_soon=True
    )
    row_up = _make_feature("UP", return_30m=0.010, vwap_distance=0.003, volatility=0.001)
    row_dn = _make_feature("DN", return_30m=0.010, vwap_distance=0.003, volatility=0.001)
    overlay = DailyContextOverlayShadowRanker({"UP": up_ctx, "DN": dn_ctx})
    overlay_scores = overlay.score([row_up, row_dn])
    base_scores = RuleRanker().score([row_up, row_dn])
    assert base_scores["UP"] == pytest.approx(base_scores["DN"])
    assert overlay_scores["UP"] > base_scores["UP"]
    assert overlay_scores["DN"] < base_scores["DN"]

    # Monotonicity preserved for negative base scores too (higher multiplier => less negative)
    neg_up = _make_feature("UP", return_30m=-0.010, vwap_distance=-0.003, volatility=0.001)
    neg_dn = _make_feature("DN", return_30m=-0.010, vwap_distance=-0.003, volatility=0.001)
    neg_scores = overlay.score([neg_up, neg_dn])
    assert neg_scores["UP"] > neg_scores["DN"]


# ---------------------------------------------------------------------------
# 2. Strict T-1 anti-leakage tests
# ---------------------------------------------------------------------------


def test_daily_context_overlay_strict_t_minus_1_anti_leakage():
    session = "2026-12-21"
    row = _make_feature("AAPL", session_date=session, return_30m=0.01, vwap_distance=0.003, volatility=0.001)
    base_score = RuleRanker().score([row])["AAPL"]

    same_day = DailyContextSnapshot("AAPL", "2026-12-21", "uptrend", rs_spy_3m=0.08, earnings_soon=True)
    future_day = DailyContextSnapshot("AAPL", "2026-12-22", "uptrend", rs_spy_3m=0.08)
    wrong_sym = DailyContextSnapshot("MSFT", "2026-12-18", "uptrend", rs_spy_3m=0.08)
    bad_date = DailyContextSnapshot("AAPL", "not-a-date", "uptrend")
    prior_day = DailyContextSnapshot("AAPL", "2026-12-18", "uptrend", rs_spy_3m=0.05)

    for bad_snap in (None, same_day, future_day, wrong_sym, bad_date):
        assert daily_context_multiplier(bad_snap, symbol="AAPL", session_date=session) == 1.0
        overlay = DailyContextOverlayShadowRanker({"AAPL": bad_snap} if bad_snap else {})
        assert overlay.score([row])["AAPL"] == pytest.approx(base_score)

    prior_mult = daily_context_multiplier(prior_day, symbol="AAPL", session_date=session)
    assert prior_mult > 1.0
    assert DailyContextOverlayShadowRanker({"AAPL": prior_day}).score([row])["AAPL"] == pytest.approx(
        base_score * prior_mult
    )


def test_premarket_provider_drops_same_day_ny_utc_midnight_and_future_bars():
    session_day = date(2026, 12, 21)
    prior_bars = _make_daily_uptrend_candles(session_day, count=260)
    spy_prior = _make_spy_prior_candles(session_day, count=260)

    # Same-day NY bar, same-day UTC-midnight bar (which is Dec 20 19:00 NY!), and future bar
    leaked_bars = [
        Candle(datetime(2026, 12, 21, 16, 0, tzinfo=NY), 500.0, 510.0, 490.0, 505.0, 9_000_000),
        Candle(datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc), 10.0, 12.0, 9.0, 10.5, 9_000_000),
        Candle(datetime(2026, 12, 22, 16, 0, tzinfo=NY), 1.0, 2.0, 0.5, 1.0, 9_000_000),
    ]

    filtered = filter_prior_day_candles(prior_bars + leaked_bars, session_day)
    assert len(filtered) == len(prior_bars)
    assert all(b.day < session_day for b in filtered)
    assert filtered[-1].day == prior_bars[-1].timestamp.date()

    # Provider with ONLY same-day/future bars produces empty snapshot -> neutral 1.0 fallback
    market_only_leaked = MagicMock()
    market_only_leaked.get_price_history.return_value = PriceHistory("AAPL", leaked_bars)
    prov_leaked = PreMarketDailyContextProvider(
        market_only_leaked, ["AAPL"], clock=lambda: datetime(2026, 12, 21, 9, 0, tzinfo=NY)
    )
    assert dict(prov_leaked.refresh(session_day)) == {}
    row = _make_feature("AAPL", session_date="2026-12-21")
    assert DailyContextOverlayShadowRanker(prov_leaked).score([row]) == RuleRanker().score([row])

    # Provider with prior + extreme leaked bars yields bit-identical snapshot to clean prior bars
    market_clean = MagicMock()
    market_clean.get_price_history.side_effect = lambda sym, period="1y": PriceHistory(
        sym, spy_prior if sym == "SPY" else prior_bars
    )
    market_dirty = MagicMock()
    market_dirty.get_price_history.side_effect = lambda sym, period="1y": PriceHistory(
        sym, (spy_prior + leaked_bars) if sym == "SPY" else (prior_bars + leaked_bars)
    )

    snap_clean = PreMarketDailyContextProvider(market_clean, ["AAPL"]).refresh(session_day)["AAPL"]
    snap_dirty = PreMarketDailyContextProvider(market_dirty, ["AAPL"]).refresh(session_day)["AAPL"]
    assert snap_clean == snap_dirty
    assert date.fromisoformat(snap_dirty.as_of_date) < session_day


# ---------------------------------------------------------------------------
# 3. PreMarketDailyContextProvider cache, disk reload, tamper rejection, fail-open
# ---------------------------------------------------------------------------


def test_premarket_provider_once_per_session_cache_and_atomic_disk_reload(tmp_path):
    session_day = date(2026, 12, 21)
    cache_file = tmp_path / "daily_ctx.json"
    aapl_bars = _make_daily_uptrend_candles(session_day, count=260)
    spy_bars = _make_spy_prior_candles(session_day, count=260)

    market = MagicMock()
    market.get_price_history.side_effect = lambda sym, period="1y": PriceHistory(
        sym, spy_bars if sym == "SPY" else aapl_bars
    )

    clock = lambda: datetime(2026, 12, 21, 10, 0, tzinfo=NY)
    provider = PreMarketDailyContextProvider(
        market,
        ["AAPL", "aapl"],  # duplicate normalization
        cache_path=cache_file,
        clock=clock,
    )

    first = provider.refresh(session_day)
    second = provider.refresh(session_day)
    via_call = provider()

    assert "AAPL" in first
    assert first["AAPL"].trend_regime == "uptrend"
    assert first == second == via_call
    # Only 2 calls total: SPY + AAPL (never re-fetched on second refresh or __call__)
    assert market.get_price_history.call_count == 2
    assert cache_file.exists()

    # Reload in a fresh provider instance with an exploding adapter -> zero network calls
    exploding_market = MagicMock()
    exploding_market.get_price_history.side_effect = AssertionError("Should not hit adapter!")
    reloaded_provider = PreMarketDailyContextProvider(
        exploding_market, ["AAPL"], cache_path=cache_file, clock=clock
    )
    reloaded = reloaded_provider.snapshots_for(session_day)
    assert reloaded["AAPL"] == first["AAPL"]
    assert reloaded_provider.refresh(session_day)["AAPL"] == first["AAPL"]
    exploding_market.get_price_history.assert_not_called()


def test_premarket_provider_rejects_tampered_future_cache_entries(tmp_path):
    session_day = date(2026, 12, 21)
    cache_file = tmp_path / "tampered.json"
    cache_file.write_text(
        json.dumps(
            {
                "session_date": "2026-12-21",
                "snapshots": {
                    "VALID": {
                        "symbol": "VALID",
                        "as_of_date": "2026-12-18",
                        "trend_regime": "uptrend",
                        "rs_spy_3m": 0.05,
                        "atr_pct": 0.02,
                        "earnings_soon": False,
                    },
                    "SAME_DAY": {
                        "symbol": "SAME_DAY",
                        "as_of_date": "2026-12-21",
                        "trend_regime": "uptrend",
                        "rs_spy_3m": 0.10,
                        "atr_pct": 0.02,
                        "earnings_soon": False,
                    },
                    "FUTURE": {
                        "symbol": "FUTURE",
                        "as_of_date": "2026-12-22",
                        "trend_regime": "downtrend",
                        "rs_spy_3m": -0.10,
                        "atr_pct": 0.02,
                        "earnings_soon": True,
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    provider = PreMarketDailyContextProvider(
        MagicMock(),
        ["VALID", "SAME_DAY", "FUTURE"],
        cache_path=cache_file,
        clock=lambda: datetime(2026, 12, 21, 9, 30, tzinfo=NY),
    )
    loaded = provider.snapshots_for(session_day)
    assert list(loaded.keys()) == ["VALID"]
    assert "SAME_DAY" not in loaded
    assert "FUTURE" not in loaded


def test_premarket_provider_fails_open_on_adapter_benchmark_and_earnings_errors():
    session_day = date(2026, 12, 21)
    good_bars = _make_daily_uptrend_candles(session_day, count=260)
    short_bars = _make_daily_uptrend_candles(session_day, count=15)

    def _fake_history(sym: str, period: str = "1y") -> PriceHistory:
        if sym in ("SPY", "BROKEN"):
            raise RuntimeError(f"Network down for {sym}")
        if sym == "SHORT":
            return PriceHistory(sym, short_bars)
        return PriceHistory(sym, good_bars)

    market = MagicMock()
    market.get_price_history.side_effect = _fake_history
    earnings = MagicMock(side_effect=RuntimeError("Earnings API failed"))

    provider = PreMarketDailyContextProvider(
        market,
        ["BROKEN", "SHORT", "GOOD"],
        earnings_date_provider=earnings,
    )
    snaps = provider.refresh(session_day)

    assert list(snaps.keys()) == ["GOOD"]
    assert snaps["GOOD"].trend_regime == "uptrend"
    assert snaps["GOOD"].rs_spy_3m is None  # SPY failed open
    assert snaps["GOOD"].earnings_soon is False  # earnings lookup failed open


# ---------------------------------------------------------------------------
# 4. Shadow-ranker isolation inside PaperTradingEngine & PaperTradingWorker
# ---------------------------------------------------------------------------


class _RaisingShadowRanker:
    ranker_id = "shadow-raising-test-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows):
        raise RuntimeError("Adversarial shadow ranker exploded!")


class _InvertedShadowRanker:
    ranker_id = "shadow-inverted-test-v1"
    feature_schema_version = FEATURE_SCHEMA_VERSION

    def score(self, rows):
        base = RuleRanker().score(rows)
        return {sym: -val * 100.0 for sym, val in base.items()}


def _setup_paper_repo(db_path: Path, clock_box: list[datetime]) -> PaperTradingRepository:
    repo = PaperTradingRepository(str(db_path), clock=lambda: clock_box[0])
    for symbol in repo.list_active_symbols():
        if symbol not in {"AAPL", "MSFT"}:
            repo.remove_symbol(symbol)
    # Seed an active frozen_cohort row so we can assert modified stays 0
    with repo._connect() as db:
        db.execute(
            """INSERT OR REPLACE INTO frozen_cohort
               (id, start_at, start_equity, strategy_version, universe_json,
                initial_positions_json, modified, modified_reason)
               VALUES (1, ?, ?, ?, ?, ?, 0, NULL)""",
            (
                "2026-12-14T09:30:00-05:00",
                1000.0,
                c.STRATEGY_VERSION,
                json.dumps(["AAPL", "MSFT"]),
                json.dumps([]),
            ),
        )
    return repo


def _feed_opening_bars(repo: PaperTradingRepository, opening: datetime) -> None:
    for minute in range(31):
        ts = opening + timedelta(minutes=minute)
        repo.store_bar("AAPL", _minute_bar(ts, 100.0 + minute * 0.08))
        repo.store_bar("MSFT", _minute_bar(ts, 100.0 + minute * 0.05))


def test_shadow_rankers_never_alter_live_orders_rankings_guardrails_or_cohort(tmp_path):
    opening = datetime(2026, 12, 21, 9, 30, tzinfo=NY)
    clock_base = [opening]
    clock_adv = [opening]

    repo_base = _setup_paper_repo(tmp_path / "base.sqlite3", clock_base)
    repo_adv = _setup_paper_repo(tmp_path / "adv.sqlite3", clock_adv)

    engine_base = PaperTradingEngine(repo_base, shadow_rankers=())
    engine_adv = PaperTradingEngine(
        repo_adv,
        shadow_rankers=(
            _RaisingShadowRanker(),
            _InvertedShadowRanker(),
            *default_shadow_rankers(),
        ),
    )
    engine_base.start()
    engine_adv.start()

    _feed_opening_bars(repo_base, opening)
    _feed_opening_bars(repo_adv, opening)

    check_time = opening.replace(hour=10, minute=1, second=8)
    clock_base[0] = check_time
    clock_adv[0] = check_time

    assert engine_base.run_cycle(check_time) is True
    assert engine_adv.run_cycle(check_time) is True

    # 1. Exact same pending EntryDecision orders
    orders_base = repo_base.pending_orders()
    orders_adv = repo_adv.pending_orders()
    assert len(orders_base) == 2
    assert [(o["symbol"], o["side"], o["code"]) for o in orders_base] == [
        (o["symbol"], o["side"], o["code"]) for o in orders_adv
    ]
    assert [o["symbol"] for o in orders_adv] == ["AAPL", "MSFT"]

    # 2. Exact same RuleRanker signals, strategy_version, risk guardrails, and frozen_cohort
    with repo_base._connect() as db_b, repo_adv._connect() as db_a:
        sig_cols = "symbol, rank, score, qualifies, selected, flags_json"
        sigs_base = [dict(r) for r in db_b.execute(f"SELECT {sig_cols} FROM check_signals ORDER BY symbol")]
        sigs_adv = [dict(r) for r in db_a.execute(f"SELECT {sig_cols} FROM check_signals ORDER BY symbol")]
        assert sigs_base == sigs_adv

        cyc_b = dict(db_b.execute("SELECT ranker_id, strategy_version, status FROM cycles").fetchone())
        cyc_a = dict(db_a.execute("SELECT ranker_id, strategy_version, status FROM cycles").fetchone())
        assert cyc_b == cyc_a
        assert cyc_a["ranker_id"] == RuleRanker.ranker_id
        assert cyc_a["strategy_version"] == c.STRATEGY_VERSION

        cohort_a = db_a.execute("SELECT modified, modified_reason FROM frozen_cohort WHERE id=1").fetchone()
        assert cohort_a["modified"] == 0
        assert cohort_a["modified_reason"] is None

        # Shadow scores were recorded for inverted + default shadow rankers despite raising ranker
        recorded_shadow_ids = {
            row["ranker_id"]
            for row in db_a.execute("SELECT DISTINCT ranker_id FROM shadow_scores")
        }
        assert "shadow-inverted-test-v1" in recorded_shadow_ids
        assert "shadow-vwap-over-vol-v1" in recorded_shadow_ids
        assert "shadow-balanced-mom-vwap-v1" in recorded_shadow_ids
        assert "shadow-vwap-pullback-contrast-v1" in recorded_shadow_ids

    assert repo_base.get_snapshot()["risk_guardrails"] == repo_adv.get_snapshot()["risk_guardrails"]


def test_paper_trading_worker_wires_shadow_rankers_without_affecting_orders(tmp_path):
    opening = datetime(2026, 12, 21, 9, 30, tzinfo=NY)
    clock = [opening]
    repo = _setup_paper_repo(tmp_path / "worker.sqlite3", clock)

    default_worker = PaperTradingWorker(repo, api_key="test-key")
    assert [r.ranker_id for r in default_worker.engine.shadow_rankers] == [
        "shadow-vwap-over-vol-v1",
        "shadow-balanced-mom-vwap-v1",
        "shadow-vwap-pullback-contrast-v1",
    ]

    adv_worker = PaperTradingWorker(
        repo,
        api_key="test-key",
        shadow_rankers=(_RaisingShadowRanker(), _InvertedShadowRanker()),
    )
    adv_worker.engine.start()
    _feed_opening_bars(repo, opening)
    clock[0] = opening.replace(hour=10, minute=1, second=8)
    adv_worker.process_once()

    assert [o["symbol"] for o in repo.pending_orders()] == ["AAPL", "MSFT"]
    with repo._connect() as db:
        cohort = db.execute("SELECT modified FROM frozen_cohort WHERE id=1").fetchone()
        assert cohort["modified"] == 0


# ---------------------------------------------------------------------------
# 5. Offline evaluator tests (shadow rankers SQLite + synthetic technical audit)
# ---------------------------------------------------------------------------


def test_evaluate_paper_shadow_rankers_readonly_sha256_json_and_readiness(tmp_path, capsys):
    db_path = tmp_path / "eval_shadow.sqlite3"
    opening = datetime(2026, 12, 21, 9, 30, tzinfo=NY)
    clock = [opening]
    repo = _setup_paper_repo(db_path, clock)
    engine = PaperTradingEngine(repo, shadow_rankers=default_shadow_rankers())
    engine.start()

    _feed_opening_bars(repo, opening)
    check_time = opening.replace(hour=10, minute=1, second=8)
    clock[0] = check_time
    assert engine.run_cycle(check_time) is True

    # Resolve 15m outcomes: AAPL & MSFT observed at 10:15; leave 30m missing for MSFT
    t_15m = opening.replace(hour=10, minute=15, second=0)
    repo.store_bar("AAPL", _minute_bar(t_15m, 105.0))
    repo.store_bar("MSFT", _minute_bar(t_15m, 102.0))
    repo.resolve_outcomes(t_15m, t_15m + timedelta(minutes=1))

    # Resolve 30m: AAPL observed, MSFT missing (expired past target without bar)
    t_30m = opening.replace(hour=10, minute=30, second=0)
    repo.store_bar("AAPL", _minute_bar(t_30m, 106.0))
    repo.resolve_outcomes(t_30m + timedelta(minutes=1), t_30m + timedelta(minutes=2))

    with repo._connect() as db:
        db.execute("INSERT OR IGNORE INTO complete_trading_days(day) VALUES ('2026-12-21')")
        # Ensure we have both observed and missing statuses present in outcomes table
        statuses = {r["status"] for r in db.execute("SELECT DISTINCT status FROM outcomes")}
        assert "observed" in statuses
        assert "missing" in statuses

    sha_before = _sha256_file(db_path)

    exit_code = shadow_eval.main(["--db", str(db_path), "--json"])
    assert exit_code == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)

    sha_after = _sha256_file(db_path)
    assert sha_after == sha_before, "Read-only evaluator must never mutate SQLite DB bytes"

    # Readiness gate should be NOT_READY on tiny 1-day sample
    assert parsed["readiness"]["gate_passed"] is False
    assert parsed["readiness"]["status"] == "NOT_READY"
    assert parsed["dataset"]["evaluated_cycles"] == 1
    assert RuleRanker.ranker_id in parsed["rankers"]
    assert "shadow-vwap-over-vol-v1" in parsed["rankers"]
    assert "shadow-balanced-mom-vwap-v1" in parsed["rankers"]
    assert "shadow-vwap-pullback-contrast-v1" in parsed["rankers"]

    # 15m has 2 observed outcomes; 30m has 1 observed and 1 missing outcome
    live_15m = parsed["rankers"][RuleRanker.ranker_id]["horizons"]["15m"]
    live_30m = parsed["rankers"][RuleRanker.ranker_id]["horizons"]["30m"]
    assert live_15m["observed_outcomes"] == 2
    assert live_15m["complete_cycles"] == 1
    assert live_30m["observed_outcomes"] == 1
    assert live_30m["missing_outcomes"] == 1
    assert live_30m["missing_outcome_rate"] == pytest.approx(0.5)

    # Human-readable table formatter also works cleanly
    table_text = shadow_eval.format_report(parsed)
    assert "READINESS GATE: NOT READY" in table_text
    assert RuleRanker.ranker_id in table_text


def test_evaluate_technical_signals_synthetic_zero_lookahead_and_self_cancel_reduction(capsys):
    exit_code = tech_eval.main(["--synthetic", "--json"])
    assert exit_code == 0

    captured = capsys.readouterr()
    report = json.loads(captured.out)

    assert report["mode"] == "synthetic"
    assert report["zero_lookahead_verified"] is True

    sc = report["self_cancellation"]
    legacy = sc["legacy_ta"]
    new_headline = sc["new_headline"]
    new_medium = sc["new_medium"]

    assert legacy["uptrend_observations"] > 0
    assert legacy["falling_knife_observations"] > 0

    # New pure daily technical engine dramatically reduces self-cancellation vs legacy TA
    assert new_headline["overall_self_cancel_rate"] < legacy["overall_self_cancel_rate"]
    assert new_medium["overall_self_cancel_rate"] < legacy["overall_self_cancel_rate"]
    assert new_headline["uptrend_self_cancel_rate"] < legacy["uptrend_self_cancel_rate"]
    assert new_headline["falling_knife_self_cancel_rate"] < legacy["falling_knife_self_cancel_rate"]
    assert new_headline["falling_knife_false_buy_rate"] == 0.0
