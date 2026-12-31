"""Unit & regression tests for Step 4 Technical Setup UI, chart level overlays,
detail tab rendering, XSS safety, fail-open compatibility, and frontend contracts.

100% isolated fixtures — zero live network calls.
"""

from __future__ import annotations

import copy
import html
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
for _p in (str(ROOT), str(WEB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.analysis.technical import analyze_technical
from core.models.price import Candle
from services.formatting_service import TECHNICAL_LEVELS_DISCLAIMER, FormattingService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _trading_dates(count: int, start: date = date(2025, 1, 2)) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_uptrend_with_pullback_and_resistance(n: int = 300) -> list[Candle]:
    """Uptrend that pulls back modestly from a recent swing high so both support and
    resistance levels, all 4 MAs, and invalidation level are populated."""
    days = _trading_dates(n)
    pattern = (0.0052, 0.0044, -0.0045, 0.0050, -0.0012)
    candles: list[Candle] = []
    price = 100.0
    for idx, day in enumerate(days):
        if n - 12 <= idx < n - 6:
            ret = 0.012  # build clear recent swing high above current close
        elif idx >= n - 6:
            ret = -0.005  # controlled pullback so resistance sits above and support below
        else:
            ret = pattern[idx % len(pattern)]
        prev = price
        price = prev * (1.0 + ret)
        open_p = prev + 0.3 * (price - prev)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=open_p,
                high=max(open_p, price) * 1.006,
                low=min(open_p, price) * 0.994,
                close=price,
                volume=1_800_000 if ret >= 0 else 1_100_000,
            )
        )
    return candles


def _make_spy_candles(n: int = 300) -> list[Candle]:
    days = _trading_dates(n)
    candles: list[Candle] = []
    price = 500.0
    for idx, day in enumerate(days):
        ret = 0.00035 + 0.0004 * math.sin(idx / 7.0)
        prev = price
        price = prev * (1.0 + ret)
        candles.append(
            Candle(
                timestamp=datetime(day.year, day.month, day.day, 16, 0),
                open=prev,
                high=max(prev, price) * 1.003,
                low=min(prev, price) * 0.997,
                close=price,
                volume=50_000_000,
            )
        )
    return candles


def _make_analysis(
    *,
    ticker: str = "AAPL",
    company_name: str = "Apple Inc.",
    technical_report=None,
    price_history: dict | None = None,
) -> SimpleNamespace:
    if price_history is None:
        price_history = {
            "dates": [f"2026-02-{day:02d}" for day in range(1, 21)],
            "prices": [200.0 + day * 0.8 for day in range(20)],
        }
    return SimpleNamespace(
        ticker=ticker,
        company_name=company_name,
        company_description="Designs consumer electronics and software.",
        quote={
            "status": "ok",
            "data": {"symbol": ticker, "price": 215.2, "currency": "USD", "name": company_name},
        },
        recommendations={
            "short_term": {
                "label": "BUY",
                "summary": "Technical: Steady near-term momentum | Sentiment: Positive headlines",
                "score": 74.0,
            },
            "medium_term": {
                "label": "BUY",
                "summary": "Fundamental: Healthy margins | Technical: Above rising 50-day SMA | Sentiment: Constructive",
                "score": 78.0,
            },
            "long_term": {
                "label": "STRONG BUY",
                "summary": "Fundamental: Durable cash flow | Technical: Bullish primary trend",
                "score": 82.0,
            },
        },
        news={"news": [{"headline": "Apple reports quarter", "url": "https://example.com/aapl"}]},
        price_history=price_history,
        ownership={"institutional": "60.5%", "retail": "39.4%", "insider": "0.1%"},
        insiders=[],
        dividends=[],
        peers=[],
        technical_report=technical_report,
    )


def _extract_initial_chart_payload(rendered_html: str) -> dict:
    match = re.search(r'data-initial-chart="([^"]+)"', rendered_html)
    assert match is not None, "Expected data-initial-chart attribute in rendered HTML"
    return json.loads(html.unescape(match.group(1)))


# ---------------------------------------------------------------------------
# 1. Full Technical Setup strip, detail tab, chart payload & toggle button
# ---------------------------------------------------------------------------


def test_format_analysis_html_with_real_technical_report_renders_strip_tabs_and_chart_levels():
    candles = _make_uptrend_with_pullback_and_resistance(300)
    spy = _make_spy_candles(300)
    last_day = candles[-1].timestamp.date()

    report = analyze_technical(
        candles,
        symbol="AAPL",
        spy_candles=spy,
        sector="Technology",
        next_earnings_date=(last_day + timedelta(days=4)).isoformat(),
    )
    assert report.has_data is True
    assert report.levels.supports and report.levels.resistances
    assert report.levels.invalidation_level is not None

    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=report.to_dict())
    rendered = FormattingService().format_analysis_html(analysis)

    # Top-level wrapper & scannable Technical Setup strip
    assert "data-ticker='AAPL'" in rendered
    assert '<section class="tech-setup-strip"' in rendered
    assert 'class="tech-regime-badge ' in rendered
    assert html.escape(report.setup_label, quote=True) in rendered
    assert 'class="tech-rs-pill ' in rendered
    assert "vs SPY" in rendered
    assert '<p class="tech-takeaway">' in rendered

    # All 4 level tiles: support, resistance, invalidation, expected range (with descriptive titles)
    assert "tile-support" in rendered and ">Support</span>" in rendered and 'title="Nearest support' in rendered
    assert "tile-resistance" in rendered and ">Resistance</span>" in rendered and 'title="Nearest resistance' in rendered
    assert "tile-invalidation" in rendered and ">Invalidation</span>" in rendered and 'title="Structure invalidation' in rendered
    assert "tile-expected" in rendered and ">Expected Range</span>" in rendered and 'title="Expected range (ATR)' in rendered
    assert f"${report.levels.supports[0].price:,.2f}" in rendered
    assert f"${report.levels.resistances[0].price:,.2f}" in rendered
    assert f"${report.levels.invalidation_level.price:,.2f}" in rendered

    # Zero stop-loss wording anywhere in the rendered card
    lowered = rendered.lower()
    assert "stop-loss" not in lowered
    assert "stop loss" not in lowered
    assert "stoploss" not in lowered

    # Collapsible Technical detail tab + all inner sections + educational disclaimer
    assert 'role="tab"' in rendered and ">Technical</button>" in rendered
    assert "<div class='tech-detail-panel'>" in rendered
    assert "Support &amp; Resistance Levels" in rendered
    assert "tech-levels-table" in rendered
    assert "Moving Averages" in rendered
    assert "tech-ma-table" in rendered
    for ma_name in ("SMA20", "EMA20", "SMA50", "SMA200"):
        assert f"<strong>{ma_name}</strong>" in rendered
    assert "Horizon Technical Breakdown" in rendered
    assert "1W Short" in rendered
    assert "3M Medium" in rendered
    assert "6\u201312M Long" in rendered
    assert "Key Technical Drivers" in rendered
    assert "Bullish Drivers" in rendered
    assert "Bearish Drivers" in rendered
    assert html.escape(TECHNICAL_LEVELS_DISCLAIMER, quote=True) in rendered

    # Embedded chart levels payload + accessible toggle-levels button
    chart_payload = _extract_initial_chart_payload(rendered)
    assert "levels" in chart_payload
    levels_map = chart_payload["levels"]
    assert levels_map["support"] == pytest.approx(report.levels.supports[0].price, abs=1e-4)
    assert levels_map["resistance"] == pytest.approx(report.levels.resistances[0].price, abs=1e-4)
    assert levels_map["invalidation"] == pytest.approx(report.levels.invalidation_level.price, abs=1e-4)
    assert levels_map["sma50"] == pytest.approx(report.levels.moving_averages["SMA50"].value, abs=1e-4)
    assert levels_map["sma200"] == pytest.approx(report.levels.moving_averages["SMA200"].value, abs=1e-4)

    assert 'data-action="toggle-levels"' in rendered
    assert 'aria-pressed="false"' in rendered
    assert 'class="levels-toggle-btn"' in rendered


def test_risk_badges_capped_at_4_and_hostile_strings_xss_escaped():
    candles = _make_uptrend_with_pullback_and_resistance(300)
    spy = _make_spy_candles(300)
    report_dict = analyze_technical(candles, symbol="AAPL", spy_candles=spy).to_dict()

    xss = '<script>alert("xss")</script><img src=x onerror="evil()">'
    mutated = copy.deepcopy(report_dict)
    mutated["setup_label"] = f"Uptrend {xss}"
    mutated["takeaway"] = f"Takeaway {xss}"
    mutated["bullish_drivers"] = [f"Bull {xss}"]
    mutated["bearish_drivers"] = [f"Bear {xss}"]
    mutated["data_notes"] = [f"Note {xss}"]
    mutated["indicators"]["rs_spy"]["benchmark"] = f"SPY{xss}"
    mutated["levels"]["supports"][0]["label"] = f"Floor {xss}"
    mutated["horizons"]["short"]["summary"] = f"Short {xss}"
    mutated["regime"]["risk_flags"] = [
        {"code": f"flag_{i}", "severity": "warning", "label": f"Flag {i} {xss}", "detail": f"Detail {i} {xss}"}
        for i in range(6)
    ]

    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=mutated)
    rendered = FormattingService().format_analysis_html(analysis)

    # Risk badges strictly capped at 4
    badge_matches = re.findall(r'class="tech-risk-badge ', rendered)
    assert len(badge_matches) == 4
    assert "Flag 0" in rendered and "Flag 3" in rendered
    assert "Flag 4" not in rendered and "Flag 5" not in rendered

    # Raw hostile HTML tags must NEVER appear unescaped
    assert "<script>" not in rendered
    assert 'onerror="evil()"' not in rendered
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in rendered


# ---------------------------------------------------------------------------
# 2. Backward compatibility & fail-open behavior
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_report",
    [
        None,
        {},
        {"has_data": False, "score": 50.0, "label": "N/A"},
        "not-a-dict",
        {
            "has_data": True,
            "setup_label": None,
            "regime": "bad-regime",
            "indicators": None,
            "levels": {
                "supports": [{"price": float("nan"), "label": "bad"}],
                "resistances": [{"price": -10.0, "label": "neg"}, "oops"],
                "invalidation_level": {"price": "not-a-num"},
                "moving_averages": {"SMA50": {"value": float("inf")}, "SMA200": None},
            },
            "horizons": {"short": "broken"},
            "bullish_drivers": [None, 123],
            "bearish_drivers": "broken",
        },
    ],
    ids=["none", "empty_dict", "has_data_false", "non_dict", "malformed_partial"],
)
def test_backward_compatible_and_fail_open_on_missing_or_malformed_technical_report(bad_report):
    analysis = _make_analysis(ticker="MSFT", company_name="Microsoft Corp.", technical_report=bad_report)
    rendered = FormattingService().format_analysis_html(analysis)

    # Core card always renders cleanly
    assert "data-ticker='MSFT'" in rendered
    assert "Microsoft Corp." in rendered
    assert "chart-container" in rendered

    # No valid positive finite levels exist -> chart payload must omit "levels" & toggle button
    chart_payload = _extract_initial_chart_payload(rendered)
    assert "levels" not in chart_payload
    assert 'data-action="toggle-levels"' not in rendered

    if not (isinstance(bad_report, dict) and bad_report.get("has_data")):
        assert "tech-setup-strip" not in rendered
        assert "tech-detail-panel" not in rendered


# ---------------------------------------------------------------------------
# 3. Frontend JS / CSS static contract checks
# ---------------------------------------------------------------------------


def test_frontend_js_and_css_technical_contracts():
    main_js = "\n".join(
        (ROOT / "web" / "js" / name).read_text(encoding="utf-8")
        for name in ("chart-levels.js", "chart-renderer.js", "analysis-charts.js", "analysis-cards.js")
    )
    style_css = "\n".join(
        (ROOT / "web" / "styles" / name).read_text(encoding="utf-8")
        for name in ("analysis-card-layout.css", "analysis-card-controls.css", "technical.css")
    )

    # JS chart level overlay handlers
    assert "window.toggleChartLevels" in main_js
    assert "function buildLevelOverlayDatasets" in main_js
    assert 'data-action="toggle-levels"' in main_js or "toggle-levels" in main_js

    # CSS classes for Technical Setup strip, level tiles, risk badges, detail panel & Levels button
    for selector in (
        ".tech-setup-strip",
        ".levels-toggle-btn",
        ".tech-levels-grid",
        ".tech-regime-badge",
        ".tech-rs-pill",
        ".tech-risk-badge",
        ".tech-patterns-row",
        ".tech-patterns-label",
        ".tech-pattern-badge",
        ".tech-pattern-badge.is-bullish",
        ".tech-pattern-badge.is-bearish",
        ".tech-pattern-badge.is-neutral",
        ".tech-patterns-detail-list",
        ".tech-detail-panel",
        ".stock-header-price",
        ".stock-header-price.price-up",
        ".stock-header-price.price-down",
    ):
        assert selector in style_css, f"Expected CSS selector {selector} in web/style.css"


# ---------------------------------------------------------------------------
# 4. Header current price (replaces medium-term badge, green/red vs yesterday)
# ---------------------------------------------------------------------------


def _extract_header_html(rendered: str) -> str:
    match = re.search(r"<div class='stock-card-header'>(.*?)</div>\s*(?:<p class='stock-company-desc'|<div class='stock-company-desc-wrap'|<div class='rec-section-wrap'|<div class='analysis-main-split')", rendered, re.DOTALL)
    assert match is not None
    return match.group(1)


def test_header_shows_current_price_green_when_up_and_replaces_medium_term_badge():
    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=None)
    # Flat quote payload (exact shape emitted by StockAnalysisUseCase.run)
    analysis.quote = {
        "price": 205.50,
        "currency": "USD",
        "name": "Apple Inc.",
        "previous_close": 200.00,
        "change": 5.50,
        "change_pct": 2.75,
    }
    rendered = FormattingService().format_analysis_html(analysis)
    header_html = _extract_header_html(rendered)

    assert "badge-" not in header_html
    assert "stock-header-price price-up" in header_html
    assert "$205.50" in header_html
    assert "+$5.50 (+2.75%)" in header_html
    assert "Prev close: $200.00" in header_html


def test_header_shows_current_price_red_when_down_via_technical_report_fallback():
    analysis = _make_analysis(ticker="NVDA", company_name="NVIDIA", technical_report={
        "has_data": True,
        "indicators": {"close": 120.0, "price_change_1d_pct": -2.5},
        "regime": {"trend_regime": "downtrend"},
        "levels": {},
    })
    analysis.quote = {"price": 120.0, "currency": "USD", "name": "NVIDIA"}
    rendered = FormattingService().format_analysis_html(analysis)
    header_html = _extract_header_html(rendered)

    assert "badge-" not in header_html
    assert "stock-header-price price-down" in header_html
    assert "$120.00" in header_html
    assert "(-2.50%)" in header_html


def test_header_shows_flat_price_when_equal_to_yesterday_and_uses_price_history_fallback():
    analysis = _make_analysis(ticker="MSFT", company_name="Microsoft", technical_report=None)
    analysis.quote = {"status": "ok", "data": {"price": 400.0, "currency": "USD", "name": "Microsoft"}}
    analysis.price_history = {"dates": ["2026-01-01", "2026-01-02"], "prices": [400.0, 400.0]}
    rendered = FormattingService().format_analysis_html(analysis)
    header_html = _extract_header_html(rendered)

    assert "stock-header-price price-flat" in header_html
    assert "$400.00" in header_html
    assert "0.00%" in header_html


# ---------------------------------------------------------------------------
# 5. Observational chart & price-action pattern tags
# ---------------------------------------------------------------------------


def test_patterns_render_in_strip_capped_at_4_and_in_detail_tab_with_semantic_classes():
    candles = _make_uptrend_with_pullback_and_resistance(300)
    spy = _make_spy_candles(300)
    report_dict = analyze_technical(candles, symbol="AAPL", spy_candles=spy).to_dict()
    report_dict["patterns"] = [
        {
            "code": "bull_flag",
            "name": "Bull Flag",
            "bias": "bullish",
            "category": "continuation",
            "strength": "confirmed",
            "detail": "Tight 1.2 ATR pullback on light volume after impulse rally.",
            "reference_level": 212.5,
        },
        {
            "code": "acute_capitulation",
            "name": "Acute Capitulation",
            "bias": "bearish",
            "category": "risk",
            "strength": "emerging",
            "detail": "Wide 2.6 ATR down bar on 2.4x average volume.",
            "reference_level": 198.25,
        },
        {
            "code": "volatility_squeeze",
            "name": "Volatility Squeeze",
            "bias": "neutral",
            "category": "volatility",
            "strength": "confirmed",
            "detail": "Bollinger width compressed to 12th percentile.",
            "reference_level": None,
        },
        {
            "code": "volume_breakout",
            "name": "Volume Breakout",
            "bias": "bullish",
            "category": "breakout",
            "strength": "confirmed",
            "detail": "Close above 20-day high on 1.9x relative volume.",
            "reference_level": 220.0,
        },
        {
            "code": "bull_trap",
            "name": "Bull Trap",
            "bias": "bearish",
            "category": "reversal",
            "strength": "emerging",
            "detail": "Failed breakout above prior swing high.",
            "reference_level": 225.75,
        },
    ]

    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=report_dict)
    rendered = FormattingService().format_analysis_html(analysis)

    # Strip section: PATTERNS label + capped at 4 badges
    strip_match = re.search(
        r'<section class="tech-setup-strip"[^>]*>(.*?)</section>', rendered, re.DOTALL
    )
    assert strip_match is not None
    strip_html = strip_match.group(1)
    assert '<div class="tech-patterns-row"' in strip_html
    assert '<span class="tech-patterns-label">PATTERNS</span>' in strip_html
    strip_badges = re.findall(r'class="tech-pattern-badge (is-bullish|is-bearish|is-neutral)"', strip_html)
    assert strip_badges == ["is-bullish", "is-bearish", "is-neutral", "is-bullish"]
    assert "Bull Flag" in strip_html
    assert "Acute Capitulation" in strip_html
    assert "&middot; Emerging" in strip_html
    assert "Volatility Squeeze" in strip_html
    assert "Volume Breakout" in strip_html
    assert "Bull Trap" not in strip_html  # 5th pattern omitted from strip
    assert 'title="Tight 1.2 ATR pullback on light volume after impulse rally."' in strip_html

    # Detail tab: Detected Patterns subsection lists all 5 patterns with details & reference levels
    detail_match = re.search(r"<div class='tech-detail-panel'>(.*)", rendered, re.DOTALL)
    assert detail_match is not None
    detail_html = detail_match.group(1)
    assert "Detected Patterns" in detail_html
    assert "<ul class='tech-patterns-detail-list'>" in detail_html
    detail_badges = re.findall(r'class="tech-pattern-badge (is-bullish|is-bearish|is-neutral)"', detail_html)
    assert detail_badges == ["is-bullish", "is-bearish", "is-neutral", "is-bullish", "is-bearish"]
    assert "Bull Trap" in detail_html
    assert "Ref $212.50" in detail_html
    assert "Ref $198.25" in detail_html
    assert "Ref $220.00" in detail_html
    assert "Ref $225.75" in detail_html
    assert "Bollinger width compressed to 12th percentile." in detail_html


def test_patterns_xss_escaped_in_name_detail_and_bias():
    candles = _make_uptrend_with_pullback_and_resistance(300)
    spy = _make_spy_candles(300)
    report_dict = analyze_technical(candles, symbol="AAPL", spy_candles=spy).to_dict()
    xss = '<script>alert("xss")</script><img src=x onerror="evil()">'
    report_dict["patterns"] = [
        {
            "code": "evil",
            "name": f'Trap " {xss}',
            "bias": f'bullish" onclick="evil()',
            "category": "risk",
            "strength": "emerging",
            "detail": f'Detail " {xss}',
            "reference_level": 150.0,
        }
    ]

    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=report_dict)
    rendered = FormattingService().format_analysis_html(analysis)

    assert "<script>" not in rendered
    assert 'onerror="evil()"' not in rendered
    assert 'onclick="evil()"' not in rendered
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in rendered
    # Unknown/hostile bias safely falls back to is-neutral
    assert 'class="tech-pattern-badge is-neutral"' in rendered


@pytest.mark.parametrize(
    "bad_patterns",
    [
        None,
        [],
        "not-a-list",
        42,
        [None, "bad", {}, {"name": "   "}, {"name": 123}],
    ],
    ids=["none", "empty", "string", "int", "malformed_entries"],
)
def test_patterns_missing_empty_or_malformed_fail_open(bad_patterns):
    candles = _make_uptrend_with_pullback_and_resistance(300)
    spy = _make_spy_candles(300)
    report_dict = analyze_technical(candles, symbol="AAPL", spy_candles=spy).to_dict()
    if bad_patterns is None:
        report_dict.pop("patterns", None)
    else:
        report_dict["patterns"] = bad_patterns

    analysis = _make_analysis(ticker="AAPL", company_name="Apple Inc.", technical_report=report_dict)
    rendered = FormattingService().format_analysis_html(analysis)

    assert '<section class="tech-setup-strip"' in rendered
    assert "<div class='tech-detail-panel'>" in rendered
    assert "tech-patterns-row" not in rendered
    assert "tech-patterns-detail-list" not in rendered
    assert "Detected Patterns" not in rendered
