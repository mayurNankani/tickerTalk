"""Pure deterministic unit tests for the US Market Pulse domain layer.

Covers:
- AST purity (no external I/O or third-party imports in core market pulse modules)
- US NYSE market holiday calendar & session state classification
- Intraday U-curve volume pacing & 20-day completed baseline exclusion
- 4-pillar market regime synthesis & VIX >= 28 stress override
- Strict JSON serialization safety (allow_nan=False)
"""

from __future__ import annotations

import ast
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from core.analysis.market_pulse import (
    EARLY_SESSION_CAVEAT,
    ET,
    assemble_market_pulse_report,
    build_composite_volume_summary,
    build_index_quote_snapshot,
    build_sector_breadth_snapshot,
    build_volatility_rates_snapshot,
    classify_rvol_band,
    classify_us_market_session,
    classify_vix_band,
    compute_benchmark_volume_snapshot,
    intraday_volume_pace_fraction,
    is_us_trading_day,
    previous_us_trading_day,
    synthesize_market_regime_posture,
    us_market_holidays,
)
from core.analysis.technical.indicators import SECTOR_ETF_MAP
from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    CompositeVolumeSummary,
    IndexQuoteSnapshot,
    MarketHeadline,
    MarketPulseReport,
    MarketSessionInfo,
    SectorBreadthSnapshot,
    SectorPerformance,
    VolatilityRatesSnapshot,
)
from core.models.price import Candle


FORBIDDEN_IMPORTS = {
    "yfinance",
    "requests",
    "pandas",
    "numpy",
    "flask",
    "finnhub",
    "ddgs",
    "duckduckgo_search",
}


def _make_daily_candles(
    end_day: date,
    count: int,
    *,
    start_price: float = 500.0,
    step: float = 0.5,
    volume: float = 100_000_000.0,
    include_end_day: bool = True,
) -> list[Candle]:
    """Generate deterministic trading-day candles ending on (or before) end_day."""
    days: list[date] = []
    cursor = end_day if include_end_day else (end_day - timedelta(days=1))
    while len(days) < count:
        if is_us_trading_day(cursor):
            days.append(cursor)
        cursor -= timedelta(days=1)
    days.reverse()

    candles: list[Candle] = []
    for i, day in enumerate(days):
        close = round(start_price + i * step, 2)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0, tzinfo=ET),
                open=round(close - 0.5, 2),
                high=round(close + 1.5, 2),
                low=round(close - 1.5, 2),
                close=close,
                volume=volume,
            )
        )
    return candles


def _make_sector_performances(green_count: int) -> list[SectorPerformance]:
    """Create all 11 SPDR sectors with exactly ``green_count`` advancing."""
    items: list[SectorPerformance] = []
    for idx, (sector_name, sym) in enumerate(SECTOR_ETF_MAP.items()):
        chg = round(1.8 - idx * 0.15, 2) if idx < green_count else round(-0.4 - (idx - green_count) * 0.2, 2)
        items.append(SectorPerformance(symbol=sym, sector=sector_name, price=100.0, change_pct=chg))
    return items


# ---------------------------------------------------------------------------
# 1. AST Purity Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel_path",
    [
        "core/models/market_pulse.py",
        "core/analysis/market_pulse/__init__.py",
        "core/analysis/market_pulse/session.py",
        "core/analysis/market_pulse/volume.py",
        "core/analysis/market_pulse/snapshots.py",
        "core/analysis/market_pulse/regime.py",
        "core/analysis/market_pulse/assembler.py",
    ],
)
def test_domain_modules_have_zero_forbidden_imports(rel_path: str):
    file_path = ROOT_DIR / rel_path
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    violations = imported_roots & FORBIDDEN_IMPORTS
    assert not violations, f"{rel_path} imported forbidden libraries: {sorted(violations)}"


# ---------------------------------------------------------------------------
# 2. US Session State & NYSE Holiday Tests
# ---------------------------------------------------------------------------


class TestUSMarketSessionAndHolidays:
    def test_regular_session(self):
        # Wednesday, July 8, 2026 at 10:30 AM ET
        now = datetime(2026, 7, 8, 10, 30, tzinfo=ET)
        info = classify_us_market_session(now)
        assert info.state == "regular"
        assert info.is_open is True
        assert info.label == "Market Open"
        assert info.last_completed_session_date == "2026-07-07"
        assert "10:30 AM ET" in info.as_of_et

    def test_pre_market_session(self):
        now = datetime(2026, 7, 8, 8, 15, tzinfo=ET)
        info = classify_us_market_session(now)
        assert info.state == "pre_market"
        assert info.is_open is False
        assert info.label == "Pre-Market"
        assert info.last_completed_session_date == "2026-07-07"

    def test_after_hours_session(self):
        now = datetime(2026, 7, 8, 17, 15, tzinfo=ET)
        info = classify_us_market_session(now)
        assert info.state == "after_hours"
        assert info.is_open is False
        assert info.label == "After-Hours"
        assert info.last_completed_session_date == "2026-07-08"

    def test_overnight_closed_before_premarket_and_after_extended(self):
        early = classify_us_market_session(datetime(2026, 7, 8, 2, 30, tzinfo=ET))
        assert early.state == "closed"
        assert early.is_open is False
        assert early.last_completed_session_date == "2026-07-07"

        late = classify_us_market_session(datetime(2026, 7, 8, 21, 0, tzinfo=ET))
        assert late.state == "closed"
        assert late.is_open is False
        assert late.last_completed_session_date == "2026-07-08"

    def test_weekend_closed_points_to_friday(self):
        # Saturday & Sunday July 11-12, 2026 -> last session Friday July 10, 2026
        sat = classify_us_market_session(datetime(2026, 7, 11, 12, 0, tzinfo=ET))
        sun = classify_us_market_session(datetime(2026, 7, 12, 15, 0, tzinfo=ET))
        assert sat.state == "closed"
        assert sat.is_open is False
        assert sat.last_completed_session_date == "2026-07-10"
        assert sun.state == "closed"
        assert sun.last_completed_session_date == "2026-07-10"

    def test_good_friday_closed(self):
        # 2026 Easter is April 5 -> Good Friday is April 3, 2026
        good_friday = date(2026, 4, 3)
        assert good_friday in us_market_holidays(2026)
        assert is_us_trading_day(good_friday) is False

        info = classify_us_market_session(datetime(2026, 4, 3, 11, 0, tzinfo=ET))
        assert info.state == "closed"
        assert info.is_open is False
        assert info.last_completed_session_date == "2026-04-02"

    def test_juneteenth_holiday_and_observation(self):
        # 2026-06-19 is Friday -> directly observed
        assert date(2026, 6, 19) in us_market_holidays(2026)
        assert is_us_trading_day(date(2026, 6, 19)) is False
        info = classify_us_market_session(datetime(2026, 6, 19, 10, 30, tzinfo=ET))
        assert info.state == "closed"
        assert info.last_completed_session_date == "2026-06-18"

        # 2027-06-19 is Saturday -> observed Friday 2027-06-18
        assert date(2027, 6, 18) in us_market_holidays(2027)
        assert is_us_trading_day(date(2027, 6, 18)) is False

    def test_observed_independence_day_and_new_years(self):
        # July 4, 2026 is Saturday -> observed Friday July 3, 2026
        assert date(2026, 7, 3) in us_market_holidays(2026)
        assert is_us_trading_day(date(2026, 7, 3)) is False
        jul3 = classify_us_market_session(datetime(2026, 7, 3, 11, 0, tzinfo=ET))
        assert jul3.state == "closed"
        assert jul3.last_completed_session_date == "2026-07-02"

        # Monday after holiday weekend (July 6, 2026) -> previous trading day is Thursday July 2
        assert previous_us_trading_day(date(2026, 7, 6)) == date(2026, 7, 2)

        # Jan 1, 2023 is Sunday -> observed Monday Jan 2, 2023
        assert date(2023, 1, 2) in us_market_holidays(2023)
        assert is_us_trading_day(date(2023, 1, 2)) is False

        # Jan 1, 2028 is Saturday -> observed Friday Dec 31, 2027
        assert date(2027, 12, 31) in us_market_holidays(2027)
        assert is_us_trading_day(date(2027, 12, 31)) is False


# ---------------------------------------------------------------------------
# 3. Intraday U-Curve Paced RVOL Tests
# ---------------------------------------------------------------------------


class TestIntradayVolumePacing:
    def test_10am_et_16pct_volume_paces_to_1x_normal_not_light(self):
        # Wednesday, July 8, 2026 at 10:00 AM ET -> pace fraction is exactly 0.16
        now = datetime(2026, 7, 8, 10, 0, tzinfo=ET)
        assert intraday_volume_pace_fraction(now) == pytest.approx(0.16, abs=1e-6)

        session = classify_us_market_session(now)
        candles = _make_daily_candles(
            date(2026, 7, 8),
            25,
            start_price=540.0,
            step=0.2,
            volume=100_000_000.0,
            include_end_day=False,
        )

        snap = compute_benchmark_volume_snapshot(
            "SPY",
            candles,
            session,
            now=now,
            live_price=548.0,
            live_prev_close=544.8,
            live_volume=16_000_000.0,  # 16% of 100M 20d avg at 10:00 AM ET
        )
        assert snap.avg_20d_completed_volume == pytest.approx(100_000_000.0)
        assert snap.raw_rvol == pytest.approx(0.16, abs=0.01)
        assert snap.paced_rvol == pytest.approx(1.0, abs=0.02)
        assert snap.band == "Normal"
        assert snap.band != "Light"

    def test_todays_in_progress_bar_is_excluded_from_20d_baseline(self):
        now = datetime(2026, 7, 8, 11, 0, tzinfo=ET)  # pace fraction 0.33
        session = classify_us_market_session(now)

        completed = _make_daily_candles(
            date(2026, 7, 8),
            20,
            start_price=500.0,
            step=0.1,
            volume=80_000_000.0,
            include_end_day=False,
        )
        # Append today's in-progress bar with an extreme volume outlier; it MUST be excluded from the 20d avg
        today_bar = Candle(
            timestamp=datetime(2026, 7, 8, 11, 0, tzinfo=ET),
            open=503.0,
            high=505.0,
            low=502.0,
            close=504.0,
            volume=26_400_000.0,  # 33% of 80M
        )
        candles = completed + [today_bar]

        snap = compute_benchmark_volume_snapshot(
            "SPY",
            candles,
            session,
            now=now,
            live_price=504.0,
            live_prev_close=501.9,
            live_volume=None,  # falls back to today's bar for current_volume only
        )
        assert snap.avg_20d_completed_volume == pytest.approx(80_000_000.0)
        assert snap.current_volume == pytest.approx(26_400_000.0)
        assert snap.paced_rvol == pytest.approx(1.0, abs=0.02)

    def test_first_15_minutes_0935_et_returns_early_session_with_caveat(self):
        now = datetime(2026, 7, 8, 9, 35, tzinfo=ET)
        session = classify_us_market_session(now)
        candles = _make_daily_candles(
            date(2026, 7, 8), 22, volume=100_000_000.0, include_end_day=False
        )

        snap = compute_benchmark_volume_snapshot(
            "SPY",
            candles,
            session,
            now=now,
            live_price=545.0,
            live_prev_close=544.0,
            live_volume=4_500_000.0,
        )
        assert snap.paced_rvol is None
        assert snap.raw_rvol == pytest.approx(0.04, abs=0.01)
        assert snap.band == "Early session"
        assert snap.caveat == EARLY_SESSION_CAVEAT
        assert "9:45" in (snap.caveat or "")

        composite = build_composite_volume_summary([snap], session)
        assert composite.composite_paced_rvol is None
        assert composite.band == "Early session"
        assert composite.caveat == EARLY_SESSION_CAVEAT

    def test_closed_weekend_and_after_hours_use_unpaced_final_rvol_with_exact_date(self):
        # Weekend: Saturday July 11, 2026 -> last completed session Friday July 10, 2026
        sat_now = datetime(2026, 7, 11, 14, 0, tzinfo=ET)
        sat_session = classify_us_market_session(sat_now)
        prior_20 = _make_daily_candles(
            date(2026, 7, 10), 20, volume=100_000_000.0, include_end_day=False
        )
        friday_bar = Candle(
            timestamp=datetime(2026, 7, 10, 16, 0, tzinfo=ET),
            open=550.0,
            high=555.0,
            low=549.0,
            close=554.0,
            volume=140_000_000.0,  # 1.40x Elevated
        )
        weekend_snap = compute_benchmark_volume_snapshot(
            "SPY", prior_20 + [friday_bar], sat_session, now=sat_now
        )
        assert weekend_snap.paced_rvol == pytest.approx(1.40)
        assert weekend_snap.raw_rvol == pytest.approx(1.40)
        assert weekend_snap.pace_fraction == pytest.approx(1.0)
        assert weekend_snap.band == "Elevated"
        assert "2026-07-10" in (weekend_snap.caveat or "")

        # After-hours: Wednesday July 8, 2026 at 17:30 ET -> final regular session 2026-07-08
        ah_now = datetime(2026, 7, 8, 17, 30, tzinfo=ET)
        ah_session = classify_us_market_session(ah_now)
        prior_ah = _make_daily_candles(
            date(2026, 7, 8), 20, volume=100_000_000.0, include_end_day=False
        )
        wed_bar = Candle(
            timestamp=datetime(2026, 7, 8, 16, 0, tzinfo=ET),
            open=545.0,
            high=548.0,
            low=544.0,
            close=547.0,
            volume=65_000_000.0,  # 0.65x Light
        )
        ah_snap = compute_benchmark_volume_snapshot(
            "SPY", prior_ah + [wed_bar], ah_session, now=ah_now
        )
        assert ah_snap.paced_rvol == pytest.approx(0.65)
        assert ah_snap.raw_rvol == pytest.approx(0.65)
        assert ah_snap.band == "Light"
        assert "2026-07-08" in (ah_snap.caveat or "")

    def test_pre_market_uses_prior_completed_session_rvol_with_caveat(self):
        pre_now = datetime(2026, 7, 8, 7, 45, tzinfo=ET)
        pre_session = classify_us_market_session(pre_now)
        prior_20 = _make_daily_candles(
            date(2026, 7, 7), 20, volume=100_000_000.0, include_end_day=False
        )
        tue_bar = Candle(
            timestamp=datetime(2026, 7, 7, 16, 0, tzinfo=ET),
            open=540.0,
            high=544.0,
            low=539.0,
            close=543.0,
            volume=175_000_000.0,  # 1.75x Heavy
        )
        snap = compute_benchmark_volume_snapshot(
            "SPY", prior_20 + [tue_bar], pre_session, now=pre_now
        )
        assert snap.paced_rvol == pytest.approx(1.75)
        assert snap.raw_rvol == pytest.approx(1.75)
        assert snap.band == "Heavy"
        assert snap.caveat is not None
        assert "pre-market" in snap.caveat.lower()
        assert "2026-07-07" in snap.caveat

    @pytest.mark.parametrize(
        "rvol,expected",
        [
            (None, "Unavailable"),
            (0.0, "Unavailable"),
            (-1.0, "Unavailable"),
            (float("nan"), "Unavailable"),
            (0.40, "Light"),
            (0.74, "Light"),
            (0.75, "Normal"),
            (1.00, "Normal"),
            (1.25, "Normal"),
            (1.26, "Elevated"),
            (1.60, "Elevated"),
            (1.61, "Heavy"),
            (2.40, "Heavy"),
        ],
    )
    def test_rvol_band_thresholds(self, rvol, expected: str):
        assert classify_rvol_band(rvol) == expected


# ---------------------------------------------------------------------------
# 4. 4-Pillar Regime Posture Tests
# ---------------------------------------------------------------------------


class TestMarketRegimePosture:
    def test_constructive_risk_on_posture(self):
        # Rising SPY above SMA50 and SMA200
        spy_candles = _make_daily_candles(
            date(2026, 7, 8), 220, start_price=420.0, step=0.6, volume=90_000_000.0
        )
        vix_candles = _make_daily_candles(
            date(2026, 7, 8), 25, start_price=14.5, step=-0.02, volume=0.0
        )
        indices = [
            build_index_quote_snapshot("^GSPC", "S&P 500", price=5600.0, prev_close=5540.0),
            build_index_quote_snapshot("^IXIC", "Nasdaq", price=18200.0, prev_close=17950.0),
            build_index_quote_snapshot("^DJI", "Dow Jones", price=41200.0, prev_close=40900.0),
            build_index_quote_snapshot("^RUT", "Russell 2000", price=2220.0, prev_close=2190.0),
        ]
        components = [
            BenchmarkVolumeSnapshot(
                symbol=sym,
                price=500.0,
                change_pct=1.1,
                paced_rvol=1.3,
                raw_rvol=1.3,
                band="Elevated",
                above_sma20=True,
                above_sma50=True,
                above_sma200=True,
            )
            for sym in ("SPY", "QQQ", "IWM")
        ]
        session = classify_us_market_session(datetime(2026, 7, 8, 12, 0, tzinfo=ET))
        vol = build_composite_volume_summary(components, session)
        vr = build_volatility_rates_snapshot(
            vix_level=14.0, vix_prev_close=14.8, tnx_yield_pct=4.15, tnx_prev_close=4.20
        )
        breadth = build_sector_breadth_snapshot(
            _make_sector_performances(green_count=9), rsp_change_pct=1.4, spy_change_pct=1.0
        )

        posture = synthesize_market_regime_posture(
            spy_candles=spy_candles,
            vix_candles=vix_candles,
            indices=[i for i in indices if i is not None],
            volume=vol,
            volatility_rates=vr,
            sector_breadth=breadth,
        )
        assert posture.regime_code == "risk_on"
        assert posture.regime_label == "Constructive / Risk-On"
        assert posture.pill_label == "Risk-On"
        assert len(posture.supporting_signals) >= 1
        assert len(posture.cautionary_signals) >= 1

    def test_mixed_cautious_posture(self):
        # Flat/sideways SPY around SMA50, VIX 22 (Elevated), light volume, split sectors (5/11)
        spy_candles = _make_daily_candles(
            date(2026, 7, 8), 220, start_price=500.0, step=0.05, volume=90_000_000.0
        )
        vix_candles = _make_daily_candles(
            date(2026, 7, 8), 25, start_price=22.0, step=0.0, volume=0.0
        )
        indices = [
            build_index_quote_snapshot("^GSPC", "S&P 500", price=5500.0, prev_close=5505.0),
            build_index_quote_snapshot("^IXIC", "Nasdaq", price=17900.0, prev_close=17860.0),
        ]
        components = [
            BenchmarkVolumeSnapshot(
                symbol="SPY",
                price=550.0,
                change_pct=-0.09,
                paced_rvol=0.65,
                raw_rvol=0.65,
                band="Light",
                above_sma20=False,
                above_sma50=True,
                above_sma200=True,
            ),
            BenchmarkVolumeSnapshot(
                symbol="QQQ",
                price=470.0,
                change_pct=0.22,
                paced_rvol=0.68,
                raw_rvol=0.68,
                band="Light",
                above_sma20=True,
                above_sma50=False,
                above_sma200=True,
            ),
            BenchmarkVolumeSnapshot(
                symbol="IWM",
                price=205.0,
                change_pct=-0.35,
                paced_rvol=0.62,
                raw_rvol=0.62,
                band="Light",
                above_sma20=False,
                above_sma50=False,
                above_sma200=False,
            ),
        ]
        session = classify_us_market_session(datetime(2026, 7, 8, 12, 0, tzinfo=ET))
        vol = build_composite_volume_summary(components, session)
        vr = build_volatility_rates_snapshot(
            vix_level=22.0, vix_prev_close=21.2, tnx_yield_pct=4.35, tnx_prev_close=4.32
        )
        breadth = build_sector_breadth_snapshot(
            _make_sector_performances(green_count=5), rsp_change_pct=-0.1, spy_change_pct=-0.05
        )

        posture = synthesize_market_regime_posture(
            spy_candles=spy_candles,
            vix_candles=vix_candles,
            indices=[i for i in indices if i is not None],
            volume=vol,
            volatility_rates=vr,
            sector_breadth=breadth,
        )
        assert posture.regime_code == "cautious"
        assert posture.regime_label == "Mixed / Cautious"
        assert posture.pill_label == "Cautious"
        assert len(posture.supporting_signals) >= 1
        assert len(posture.cautionary_signals) >= 1

    def test_defensive_risk_off_posture(self):
        # Falling SPY below SMA50 & SMA200, 2/11 sectors green, VIX 29, heavy down volume
        spy_candles = _make_daily_candles(
            date(2026, 7, 8), 220, start_price=600.0, step=-0.6, volume=110_000_000.0
        )
        vix_candles = _make_daily_candles(
            date(2026, 7, 8), 25, start_price=28.0, step=0.05, volume=0.0
        )
        indices = [
            build_index_quote_snapshot("^GSPC", "S&P 500", price=5100.0, prev_close=5220.0),
            build_index_quote_snapshot("^IXIC", "Nasdaq", price=16100.0, prev_close=16600.0),
            build_index_quote_snapshot("^DJI", "Dow Jones", price=38500.0, prev_close=39200.0),
            build_index_quote_snapshot("^RUT", "Russell 2000", price=1920.0, prev_close=1990.0),
        ]
        components = [
            BenchmarkVolumeSnapshot(
                symbol=sym,
                price=450.0,
                change_pct=-2.2,
                paced_rvol=1.85,
                raw_rvol=1.85,
                band="Heavy",
                above_sma20=False,
                above_sma50=False,
                above_sma200=False,
            )
            for sym in ("SPY", "QQQ", "IWM")
        ]
        session = classify_us_market_session(datetime(2026, 7, 8, 12, 0, tzinfo=ET))
        vol = build_composite_volume_summary(components, session)
        vr = build_volatility_rates_snapshot(
            vix_level=29.0, vix_prev_close=25.5, tnx_yield_pct=4.70, tnx_prev_close=4.58
        )
        breadth = build_sector_breadth_snapshot(
            _make_sector_performances(green_count=2), rsp_change_pct=-2.5, spy_change_pct=-2.1
        )

        posture = synthesize_market_regime_posture(
            spy_candles=spy_candles,
            vix_candles=vix_candles,
            indices=[i for i in indices if i is not None],
            volume=vol,
            volatility_rates=vr,
            sector_breadth=breadth,
        )
        assert posture.regime_code == "risk_off"
        assert posture.regime_label == "Defensive / Risk-Off"
        assert posture.pill_label == "Risk-Off"
        assert len(posture.supporting_signals) >= 1
        assert len(posture.cautionary_signals) >= 1

    def test_vix_28_or_higher_overrides_constructive_trend_to_risk_off(self):
        spy_candles = _make_daily_candles(
            date(2026, 7, 8), 220, start_price=420.0, step=0.6, volume=90_000_000.0
        )
        indices = [
            build_index_quote_snapshot("^GSPC", "S&P 500", price=5600.0, prev_close=5550.0),
        ]
        vr = build_volatility_rates_snapshot(vix_level=28.0, vix_prev_close=24.0)
        assert vr.vix_band == "High / Stress"

        breadth = build_sector_breadth_snapshot(_make_sector_performances(green_count=9))

        posture = synthesize_market_regime_posture(
            spy_candles=spy_candles,
            indices=[i for i in indices if i is not None],
            volatility_rates=vr,
            sector_breadth=breadth,
        )
        assert posture.regime_code == "risk_off"
        assert posture.regime_label == "Defensive / Risk-Off"
        assert len(posture.supporting_signals) >= 1
        assert len(posture.cautionary_signals) >= 1


# ---------------------------------------------------------------------------
# 5. JSON Serialization Safety & Validation Tests
# ---------------------------------------------------------------------------


def test_to_dict_sanitizes_nan_and_inf_for_strict_json():
    session = MarketSessionInfo(
        state="regular",
        label="Market Open",
        is_open=True,
        as_of_et="Jul 8, 2026 · 10:30 AM ET",
        last_completed_session_date="2026-07-07",
    )
    report = MarketPulseReport(
        available=True,
        session=session,
        indices=[
            IndexQuoteSnapshot(
                symbol="^GSPC",
                name="S&P 500",
                price=float("nan"),
                change_abs=float("inf"),
                change_pct=float("-inf"),
                range_position=float("nan"),
            )
        ],
        volume=CompositeVolumeSummary(
            composite_paced_rvol=float("nan"),
            composite_raw_rvol=float("inf"),
            band="Normal",
            components=[
                BenchmarkVolumeSnapshot(
                    symbol="SPY",
                    price=float("nan"),
                    paced_rvol=float("-inf"),
                )
            ],
        ),
        volatility_rates=VolatilityRatesSnapshot(
            vix_level=float("nan"),
            tnx_yield_pct=float("inf"),
            tnx_change_bps=float("-inf"),
        ),
        sector_breadth=SectorBreadthSnapshot(
            advancing_count=6,
            total_count=11,
            rsp_spy_spread_pct=float("nan"),
        ),
        headlines=[
            MarketHeadline(
                headline="Markets hold steady",
                url="https://example.com/market-news",
                source="Reuters",
            )
        ],
    )

    payload = report.to_dict()
    serialized = json.dumps(payload, allow_nan=False)
    roundtripped = json.loads(serialized)

    assert roundtripped["indices"][0]["price"] is None
    assert roundtripped["indices"][0]["change_abs"] is None
    assert roundtripped["indices"][0]["change_pct"] is None
    assert roundtripped["volume"]["composite_paced_rvol"] is None
    assert roundtripped["volume"]["components"][0]["paced_rvol"] is None
    assert roundtripped["volatility_rates"]["vix_level"] is None
    assert roundtripped["volatility_rates"]["tnx_yield_pct"] is None
    assert roundtripped["sector_breadth"]["rsp_spy_spread_pct"] is None


def test_volatility_rates_validates_tnx_bounds_and_vix_bands():
    assert classify_vix_band(12.5) == "Low"
    assert classify_vix_band(17.5) == "Normal"
    assert classify_vix_band(24.0) == "Elevated"
    assert classify_vix_band(30.0) == "High / Stress"
    assert classify_vix_band(None) == "Unavailable"

    invalid_high = build_volatility_rates_snapshot(tnx_yield_pct=42.5, tnx_prev_close=41.8)
    assert invalid_high.tnx_yield_pct is None
    assert invalid_high.tnx_change_bps is None

    invalid_zero = build_volatility_rates_snapshot(tnx_yield_pct=0.0, tnx_prev_close=4.2)
    assert invalid_zero.tnx_yield_pct is None

    valid = build_volatility_rates_snapshot(tnx_yield_pct=4.32, tnx_prev_close=4.27)
    assert valid.tnx_yield_pct == pytest.approx(4.32)
    assert valid.tnx_change_bps == pytest.approx(5.0)


def test_assemble_market_pulse_report_handles_total_failure_and_one_line_backdrop():
    now = datetime(2026, 7, 8, 10, 30, tzinfo=ET)
    empty_report = assemble_market_pulse_report(
        candles_by_symbol={},
        live_quotes={},
        movers={},
        headlines=[],
        now=now,
    )
    assert empty_report.available is False
    assert empty_report.to_one_line_backdrop() == ""
    assert json.dumps(empty_report.to_dict(), allow_nan=False)

    spy_bars = _make_daily_candles(date(2026, 7, 8), 25, volume=100_000_000.0, include_end_day=False)
    live = {
        "^GSPC": {"price": 5600.0, "prev_close": 5560.0},
        "^IXIC": {"price": 18200.0, "prev_close": 18050.0},
        "^VIX": {"price": 15.2, "prev_close": 15.8},
        "SPY": {"price": 560.0, "prev_close": 556.0, "volume": 25_000_000.0},
    }
    ok_report = assemble_market_pulse_report(
        candles_by_symbol={"SPY": spy_bars},
        live_quotes=live,
        now=now,
    )
    assert ok_report.available is True
    backdrop = ok_report.to_one_line_backdrop()
    assert "S&P 500" in backdrop
    assert "VIX 15.2" in backdrop
    assert json.dumps(ok_report.to_dict(), allow_nan=False)
