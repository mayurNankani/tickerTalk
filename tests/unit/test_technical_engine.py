"""Unit & regression tests for the pure daily technical analysis engine.

All fixtures are 100% synthetic and deterministic — zero live network calls.
"""

from __future__ import annotations

import ast
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from core.analysis.technical import (
    NOT_ENOUGH_DATA,
    CleanBar,
    TechnicalReport,
    analyze_technical,
    resolve_sector_etf,
    to_brief_dict,
    to_legacy_technical_dict,
)
from core.analysis.technical.indicators import clean_candles, relative_strength
from core.models.price import Candle

TECH_PKG_DIR = Path(__file__).resolve().parents[2] / "core" / "analysis" / "technical"

FORBIDDEN_IMPORTS = frozenset(
    {
        "yfinance",
        "pandas",
        "numpy",
        "ta",
        "requests",
        "urllib",
        "urllib3",
        "httpx",
        "aiohttp",
        "http",
        "curl_cffi",
        "finnhub",
    }
)


# ---------------------------------------------------------------------------
# Deterministic candle builders
# ---------------------------------------------------------------------------


def _trading_dates(count: int, start: date = date(2025, 1, 2)) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _bars_from_closes(
    closes: list[float],
    *,
    start: date = date(2025, 1, 2),
    spread: float = 0.006,
    volumes: list[float] | None = None,
) -> list[Candle]:
    days = _trading_dates(len(closes), start=start)
    candles: list[Candle] = []
    for idx, (day, close) in enumerate(zip(days, closes, strict=True)):
        prev_close = closes[idx - 1] if idx > 0 else close
        open_p = prev_close + 0.3 * (close - prev_close)
        hi = max(open_p, close) * (1.0 + spread)
        lo = min(open_p, close) * (1.0 - spread)
        if volumes is not None:
            vol = int(volumes[idx])
        else:
            vol = 1_500_000 if close >= prev_close else 1_100_000
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=open_p,
                high=hi,
                low=lo,
                close=close,
                volume=vol,
            )
        )
    return candles


def _make_clean_uptrend_candles(
    n: int = 300, *, start: date = date(2025, 1, 2)
) -> list[Candle]:
    """Steady uptrend with healthy pullbacks so RSI sits ~65-74, ADX > 25, and not stretched."""
    closes: list[float] = []
    volumes: list[float] = []
    price = 100.0
    # 5-bar repeating step: net +0.9% per week with realistic red days -> RSI ~68, dist < 2 ATR
    step_pattern = (0.0050, 0.0042, -0.0045, 0.0052, -0.0010)
    for i in range(n):
        ret = step_pattern[i % len(step_pattern)]
        price *= 1.0 + ret
        closes.append(price)
        volumes.append(1_800_000.0 if ret >= 0 else 1_000_000.0)
    return _bars_from_closes(closes, start=start, spread=0.0055, volumes=volumes)


def _make_spy_gentle_uptrend(
    n: int = 300, *, start: date = date(2025, 1, 2)
) -> list[Candle]:
    """Modest SPY uptrend (~8% annualized) so strong uptrend beats SPY on RS."""
    closes: list[float] = []
    price = 500.0
    for i in range(n):
        ret = 0.00035 + 0.0004 * math.sin(i / 7.0)
        price *= 1.0 + ret
        closes.append(price)
    return _bars_from_closes(closes, start=start, spread=0.004)


def _make_extended_uptrend_candles(
    n: int = 300, *, start: date = date(2025, 1, 2)
) -> list[Candle]:
    """Clean uptrend followed by a sharp 6-bar parabolic surge (>2 ATR above SMA20)."""
    base = _make_clean_uptrend_candles(n=n - 6, start=start)
    closes = [float(c.close) for c in base]
    volumes = [float(c.volume or 1_500_000) for c in base]
    price = closes[-1]
    for _ in range(6):
        price *= 1.028
        closes.append(price)
        volumes.append(2_400_000.0)
    return _bars_from_closes(closes, start=start, spread=0.0045, volumes=volumes)


def _make_falling_knife_candles(
    n: int = 300, *, start: date = date(2025, 1, 2)
) -> list[Candle]:
    """Sustained downtrend ending with capitulation drop (RSI < 30, below lower BB, ADX > 25)."""
    closes: list[float] = []
    volumes: list[float] = []
    price = 250.0
    step_pattern = (-0.0055, -0.0040, 0.0030, -0.0050, -0.0045)
    for i in range(n - 12):
        ret = step_pattern[i % len(step_pattern)]
        price *= 1.0 + ret
        closes.append(price)
        volumes.append(2_000_000.0 if ret < 0 else 1_000_000.0)
    # Capitulation leg pushes RSI well below 30 and final flush closes below lower Bollinger Band
    for _ in range(10):
        price *= 0.985
        closes.append(price)
        volumes.append(2_800_000.0)
    for ret in (-0.045, -0.055):
        price *= 1.0 + ret
        closes.append(price)
        volumes.append(4_200_000.0)
    return _bars_from_closes(closes, start=start, spread=0.005, volumes=volumes)


def _make_range_candles(
    n: int = 300,
    *,
    phase_end: float,
    start: date = date(2025, 1, 2),
) -> list[Candle]:
    """Flat-MA choppy sideways channel with ADX < 20 ending at ``phase_end`` radians.

    ``sin(phase_end) == -1`` ends near channel support; ``+1`` ends near channel resistance.
    """
    period = 14.0
    omega = 2.0 * math.pi / period
    phase0 = phase_end - omega * (n - 1)
    closes = [
        100.0 + 3.5 * math.sin(phase0 + omega * i) + 0.8 * math.sin(1.7 * i)
        for i in range(n)
    ]
    volumes = [1_200_000.0] * n
    return _bars_from_closes(closes, start=start, spread=0.015, volumes=volumes)


def _walk_strings(obj) -> list[str]:
    """Collect all string values recursively from a nested JSON-like structure."""
    found: list[str] = []
    if isinstance(obj, str):
        found.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                found.append(k)
            found.extend(_walk_strings(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found.extend(_walk_strings(item))
    return found


# ---------------------------------------------------------------------------
# 1. Purity tests
# ---------------------------------------------------------------------------


def test_technical_package_has_no_forbidden_imports():
    """core/analysis/technical/ must remain pure stdlib + core.* only."""
    py_files = sorted(TECH_PKG_DIR.rglob("*.py"))
    assert py_files, f"No Python files found under {TECH_PKG_DIR}"

    violations: list[str] = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_IMPORTS:
                        violations.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in FORBIDDEN_IMPORTS:
                    violations.append(f"{path.name}: from {node.module} import ...")

    assert violations == [], f"Forbidden imports detected in technical package: {violations}"


# ---------------------------------------------------------------------------
# 2. Archetype & anti-self-cancellation tests
# ---------------------------------------------------------------------------


def test_clean_strong_uptrend_scores_bullish_without_self_cancellation():
    candles = _make_clean_uptrend_candles(300)
    spy = _make_spy_gentle_uptrend(300)

    report = analyze_technical(candles, symbol="AAPL", spy_candles=spy, sector="Technology")

    assert report.has_data is True
    assert report.regime.trend_regime == "uptrend"
    assert report.regime.extension_state != "stretched_high"
    assert report.indicators.rsi_14 is not None
    assert 65.0 <= report.indicators.rsi_14 <= 74.0
    assert report.indicators.adx.adx is not None
    assert report.indicators.adx.adx > 25.0
    assert report.indicators.adx.plus_di is not None and report.indicators.adx.minus_di is not None
    assert report.indicators.adx.plus_di > report.indicators.adx.minus_di
    assert report.indicators.rs_spy is not None
    assert report.indicators.rs_spy.rs_3m is not None and report.indicators.rs_spy.rs_3m > 0.0

    # Medium & long strongly bullish; headline clearly bullish (no oscillator cancellation)
    assert report.horizons["medium"].score >= 70.0
    assert report.horizons["long"].score >= 70.0
    assert report.score >= 70.0
    assert report.label in ("BUY", "STRONG BUY")


def test_uptrend_extended_flags_extension_and_moderates_short_only():
    spy = _make_spy_gentle_uptrend(300)
    clean_report = analyze_technical(_make_clean_uptrend_candles(300), symbol="NVDA", spy_candles=spy)
    ext_report = analyze_technical(_make_extended_uptrend_candles(300), symbol="NVDA", spy_candles=spy)

    ma20 = ext_report.levels.moving_averages["SMA20"]
    assert ma20.distance_atr is not None and ma20.distance_atr > 2.0
    assert ext_report.regime.trend_regime == "uptrend"
    assert ext_report.regime.extension_state == "stretched_high"

    flag_codes = {f.code for f in ext_report.regime.risk_flags}
    assert "extended_above_ma" in flag_codes

    # Short horizon is moderated relative to clean uptrend; medium & long stay bullish
    assert ext_report.horizons["short"].score < clean_report.horizons["short"].score
    assert ext_report.horizons["medium"].score >= 65.0
    assert ext_report.horizons["long"].score >= 70.0
    assert ext_report.horizons["medium"].label in ("BUY", "STRONG BUY")
    assert ext_report.horizons["long"].label in ("BUY", "STRONG BUY")


def test_falling_knife_never_rescued_to_hold():
    spy = _make_spy_gentle_uptrend(300)
    report = analyze_technical(_make_falling_knife_candles(300), symbol="KNFE", spy_candles=spy)

    ind = report.indicators
    assert report.has_data is True
    assert report.regime.trend_regime == "downtrend"
    assert ind.close is not None
    assert ind.sma_20 is not None and ind.close < ind.sma_20
    assert ind.sma_50 is not None and ind.close < ind.sma_50
    assert ind.sma_200 is not None and ind.close < ind.sma_200
    assert ind.adx.adx is not None and ind.adx.adx > 25.0
    assert ind.adx.minus_di is not None and ind.adx.plus_di is not None
    assert ind.adx.minus_di > ind.adx.plus_di
    assert ind.rsi_14 is not None and ind.rsi_14 < 30.0
    assert ind.bollinger.lower is not None and ind.close < ind.bollinger.lower

    flag_codes = {f.code for f in report.regime.risk_flags}
    assert "falling_knife" in flag_codes

    # All three horizons firmly bearish — never rescued to HOLD by oversold RSI/BB!
    assert report.horizons["short"].score < 35.0
    assert report.horizons["medium"].score < 35.0
    assert report.horizons["long"].score < 35.0
    assert report.score < 35.0
    assert report.label in ("SELL", "STRONG SELL")
    for h in ("short", "medium", "long"):
        assert report.horizons[h].label in ("SELL", "STRONG SELL")


def test_range_bound_near_support_outscores_near_resistance_on_short_horizon():
    near_support = analyze_technical(
        _make_range_candles(300, phase_end=-math.pi / 2.0),
        symbol="RNG",
    )
    near_resistance = analyze_technical(
        _make_range_candles(300, phase_end=math.pi / 2.0),
        symbol="RNG",
    )

    assert near_support.regime.trend_regime == "range"
    assert near_resistance.regime.trend_regime == "range"
    assert near_support.indicators.adx.adx is not None and near_support.indicators.adx.adx < 20.0
    assert near_resistance.indicators.adx.adx is not None and near_resistance.indicators.adx.adx < 20.0

    # Short-term score near support should be substantially higher than near resistance
    assert near_support.horizons["short"].score - near_resistance.horizons["short"].score >= 15.0
    assert near_support.horizons["short"].score > 58.0
    assert near_resistance.horizons["short"].score < 42.0


def test_mirror_bull_bear_symmetry_and_no_golden_cross_spike():
    """Exact log-mirrored bull & bear paths score symmetrically with smooth MA crossovers."""
    n = 320
    # First 150 bars drift down, then 170 bars rise -> guarantees an exact SMA50/SMA200 crossover
    log_path: list[float] = []
    val = 0.0
    for i in range(n):
        step = -0.0012 if i < 150 else 0.0018
        val += step
        log_path.append(val + 0.012 * math.sin(i / 8.0))
    days = _trading_dates(n)

    def _build_symmetric_bars(sign: float) -> list[Candle]:
        bars: list[Candle] = []
        closes = [100.0 * math.exp(sign * x) for x in log_path]
        for idx, (day, c) in enumerate(zip(days, closes, strict=True)):
            prev_c = closes[idx - 1] if idx > 0 else c
            o = math.sqrt(prev_c * c)  # geometric midpoint preserves exact mirror symmetry
            hi = max(o, c) * math.exp(0.006)
            lo = min(o, c) * math.exp(-0.006)
            bars.append(
                Candle(
                    timestamp=datetime(day.year, day.month, day.day, 16, 0),
                    open=o,
                    high=hi,
                    low=lo,
                    close=c,
                    volume=1_000_000,
                )
            )
        return bars

    bull_bars = _build_symmetric_bars(+1.0)
    bear_bars = _build_symmetric_bars(-1.0)

    bull = analyze_technical(bull_bars, symbol="BULL")
    bear = analyze_technical(bear_bars, symbol="BEAR")

    assert bull.regime.trend_regime == "uptrend"
    assert bear.regime.trend_regime == "downtrend"
    # Medium and long scores should mirror around 50 (sum ≈ 100)
    assert abs((bull.horizons["medium"].score + bear.horizons["medium"].score) - 100.0) <= 6.0
    assert abs((bull.horizons["long"].score + bear.horizons["long"].score) - 100.0) <= 6.0
    assert abs((bull.score + bear.score) - 100.0) <= 6.0

    # Verify smoothness across SMA50/SMA200 crossing (no 1-bar asymmetric golden-cross spike)
    cross_idx: int | None = None
    bull_closes = [float(b.close) for b in bull_bars]
    for i in range(201, n):
        prev_50 = sum(bull_closes[i - 51 : i - 1]) / 50.0
        prev_200 = sum(bull_closes[i - 201 : i - 1]) / 200.0
        cur_50 = sum(bull_closes[i - 50 : i]) / 50.0
        cur_200 = sum(bull_closes[i - 200 : i]) / 200.0
        if prev_50 <= prev_200 and cur_50 > cur_200:
            cross_idx = i
            break

    assert cross_idx is not None, "Expected test path to contain a 50/200 SMA crossover"
    pre_cross = analyze_technical(bull_bars[:cross_idx], symbol="BULL")
    at_cross = analyze_technical(bull_bars[: cross_idx + 1], symbol="BULL")
    post_cross = analyze_technical(bull_bars[: cross_idx + 2], symbol="BULL")

    # 1-bar jump across the exact crossover bar must stay modest (no legacy +4 golden-cross spike)
    assert abs(at_cross.horizons["long"].score - pre_cross.horizons["long"].score) < 3.0
    assert abs(post_cross.horizons["long"].score - at_cross.horizons["long"].score) < 3.0


# ---------------------------------------------------------------------------
# 3. Short-history & earnings-proximity tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bar_count", [0, 12, 49])
def test_insufficient_history_under_50_bars_returns_unrated_na(bar_count: int):
    candles = _make_clean_uptrend_candles(bar_count) if bar_count > 0 else []
    report = analyze_technical(candles, symbol="IPO")

    assert report.has_data is False
    assert report.bar_count == bar_count
    assert report.score == 50.0
    assert report.label == "N/A"
    assert report.confidence == 0.0
    for h in ("short", "medium", "long"):
        assert report.horizons[h].score == 50.0
        assert report.horizons[h].label == "N/A"
        assert report.horizons[h].summary == NOT_ENOUGH_DATA

    flag_codes = {f.code for f in report.regime.risk_flags}
    assert "short_history" in flag_codes


def test_100_bar_history_rates_without_sma200_and_emits_short_history_flag():
    candles = _make_clean_uptrend_candles(100)
    report = analyze_technical(candles, symbol="NEWCO")

    assert report.has_data is True
    assert report.bar_count == 100
    assert report.indicators.sma_50 is not None
    assert report.indicators.sma_200 is None
    assert report.label != "N/A"

    short_flags = [f for f in report.regime.risk_flags if f.code == "short_history"]
    assert len(short_flags) == 1
    assert short_flags[0].severity == "info"
    assert any("200-day SMA" in note for note in report.data_notes)


def test_earnings_soon_within_5_days_flags_and_moderates_short_term():
    candles = _make_clean_uptrend_candles(300)
    spy = _make_spy_gentle_uptrend(300)
    last_day = candles[-1].timestamp.date()

    base = analyze_technical(candles, symbol="EARN", spy_candles=spy, next_earnings_date=None)
    soon = analyze_technical(
        candles,
        symbol="EARN",
        spy_candles=spy,
        next_earnings_date=(last_day + timedelta(days=5)).isoformat(),
    )
    far = analyze_technical(
        candles,
        symbol="EARN",
        spy_candles=spy,
        next_earnings_date=(last_day + timedelta(days=20)).isoformat(),
    )
    past = analyze_technical(
        candles,
        symbol="EARN",
        spy_candles=spy,
        next_earnings_date=(last_day - timedelta(days=1)).isoformat(),
    )

    assert "earnings_soon" in {f.code for f in soon.regime.risk_flags}
    assert "earnings_soon" not in {f.code for f in base.regime.risk_flags}
    assert "earnings_soon" not in {f.code for f in far.regime.risk_flags}
    assert "earnings_soon" not in {f.code for f in past.regime.risk_flags}

    # Short score pulled modestly toward neutral (50 + 0.8 * (base - 50))
    expected_short = round(50.0 + (base.horizons["short"].score - 50.0) * 0.80, 2)
    assert soon.horizons["short"].score == pytest.approx(expected_short, abs=0.02)
    assert soon.horizons["short"].score < base.horizons["short"].score
    # Medium & long unaffected by short-term earnings gap risk
    assert soon.horizons["medium"].score == base.horizons["medium"].score
    assert soon.horizons["long"].score == base.horizons["long"].score


# ---------------------------------------------------------------------------
# 4. Dirty inputs, holiday alignment, JSON serialization & compliance wording
# ---------------------------------------------------------------------------


def test_dirty_unsorted_tz_mixed_candles_and_spy_holiday_gap_alignment():
    ny_tz = ZoneInfo("America/New_York")
    base = _make_clean_uptrend_candles(280)

    # Mix naive, UTC, and NY tz-aware timestamps, duplicate a day, and inject dirty rows
    dirty: list[Candle] = []
    for idx, c in enumerate(base):
        if idx % 3 == 0:
            ts = c.timestamp.replace(tzinfo=timezone.utc)
        elif idx % 3 == 1:
            ts = c.timestamp.replace(tzinfo=ny_tz)
        else:
            ts = c.timestamp  # naive
        # Occasionally invert high/low or pass negative volume to test sanitization
        dirty.append(
            Candle(
                timestamp=ts,
                open=None if idx % 17 == 0 else c.open,
                high=c.low * 0.5 if idx % 19 == 0 else c.high,
                low=c.high * 2.0 if idx % 23 == 0 else c.low,
                close=c.close,
                volume=-500 if idx % 29 == 0 else c.volume,
            )
        )

    # Duplicate same-day candle with earlier timestamp (later timestamp should win)
    first_c = base[10]
    dirty.append(
        Candle(
            timestamp=datetime(first_c.timestamp.year, first_c.timestamp.month, first_c.timestamp.day, 9, 30),
            open=1.0,
            high=2.0,
            low=0.5,
            close=1.5,
            volume=100,
        )
    )
    # Invalid rows that must be dropped cleanly
    bad_day = date(2026, 6, 1)
    dirty.extend(
        [
            Candle(timestamp=datetime(bad_day.year, bad_day.month, bad_day.day), open=10, high=11, low=9, close=float("nan"), volume=100),
            Candle(timestamp=datetime(bad_day.year, bad_day.month, bad_day.day + 1), open=10, high=11, low=9, close=float("inf"), volume=100),
            Candle(timestamp=datetime(bad_day.year, bad_day.month, bad_day.day + 2), open=10, high=11, low=9, close=0.0, volume=100),
            Candle(timestamp=datetime(bad_day.year, bad_day.month, bad_day.day + 3), open=10, high=11, low=9, close=-5.0, volume=100),
            Candle(timestamp=datetime(bad_day.year, bad_day.month, bad_day.day + 4), open=10, high=11, low=9, close=None, volume=100),
        ]
    )
    # Reverse order so sorting is genuinely tested
    dirty.reverse()

    cleaned = clean_candles(dirty)
    assert len(cleaned) == len(base)
    assert [b.day for b in cleaned] == sorted(b.day for b in cleaned)
    for b in cleaned:
        assert math.isfinite(b.close) and b.close > 0.0
        assert b.high >= max(b.open, b.close) >= min(b.open, b.close) >= b.low > 0.0
        if b.volume is not None:
            assert b.volume >= 0.0
    # Later timestamp on duplicated day won over 09:30 dummy close=1.5
    assert cleaned[10].close == pytest.approx(base[10].close)

    # SPY holiday gaps: remove 5 interior SPY days and add 3 non-overlapping weekend/extra days
    spy_full = _make_spy_gentle_uptrend(280)
    removed_indices = {50, 90, 140, 200, 250}
    spy_with_gaps = [c for idx, c in enumerate(spy_full) if idx not in removed_indices]
    # Add extra calendar days not in target series
    spy_with_gaps.append(
        Candle(timestamp=datetime(2024, 12, 20, 16, 0), open=490, high=492, low=488, close=491, volume=1000)
    )

    rs = relative_strength(cleaned, spy_with_gaps, benchmark_symbol="SPY")
    assert rs is not None
    assert rs.aligned_bars == len(base) - len(removed_indices)
    assert rs.rs_1m is not None and rs.rs_3m is not None and rs.rs_6m is not None

    # Full pipeline succeeds and serializes strictly to valid JSON (no NaN/Inf)
    report = analyze_technical(
        dirty,
        symbol="DIRTY",
        spy_candles=spy_with_gaps,
        sector="Technology",
    )
    assert report.has_data is True
    assert report.indicators.sector_etf == resolve_sector_etf("Technology") == "XLK"

    for payload in (
        report.to_dict(),
        to_brief_dict(report),
        to_legacy_technical_dict(report),
    ):
        dumped = json.dumps(payload, allow_nan=False)
        round_tripped = json.loads(dumped)
        assert isinstance(round_tripped, dict)


def test_zero_stop_loss_wording_across_all_archetypes():
    """No level, label, driver, flag, or takeaway may contain 'stop-loss' / 'stop loss' wording."""
    spy = _make_spy_gentle_uptrend(300)
    archetype_reports: list[TechnicalReport] = [
        analyze_technical(_make_clean_uptrend_candles(300), symbol="UP", spy_candles=spy),
        analyze_technical(_make_extended_uptrend_candles(300), symbol="EXT", spy_candles=spy),
        analyze_technical(_make_falling_knife_candles(300), symbol="DN", spy_candles=spy),
        analyze_technical(_make_range_candles(300, phase_end=-1.4), symbol="RNG", spy_candles=spy),
        analyze_technical(_make_clean_uptrend_candles(20), symbol="SHORT"),
    ]

    for report in archetype_reports:
        for payload in (report.to_dict(), to_brief_dict(report), to_legacy_technical_dict(report)):
            all_text = " ".join(_walk_strings(payload)).lower()
            assert "stop-loss" not in all_text
            assert "stop loss" not in all_text
            assert "stoploss" not in all_text
        if report.has_data and report.levels.invalidation_level is not None:
            assert "invalidation" in report.levels.invalidation_level.label.lower()
