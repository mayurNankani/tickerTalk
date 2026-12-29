"""Unit & frontend-contract tests for Market Pulse HTML formatting.

Covers:
- Full MarketPulseReport & .to_dict() rendering
- Partial / missing subsections (no 'None' leaks)
- Unavailable / None returns ""
- XSS escaping of all dynamic text fields
- DOM isolation contract (no data-ticker, analysis-block, or stock-card)
- Frontend asset contracts in web/index.html, web/components.js, and web/style.css
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "web"))

from core.analysis.market_pulse import EARLY_SESSION_CAVEAT
from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    CompositeVolumeSummary,
    IndexQuoteSnapshot,
    MarketPulseReport,
    MarketRegimePosture,
    MarketSessionInfo,
    SectorBreadthSnapshot,
    SectorPerformance,
    VolatilityRatesSnapshot,
)
from services.formatting_service import FormattingService, MARKET_PULSE_DISCLAIMER


def _full_report() -> MarketPulseReport:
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
            regime_code="risk_on",
            regime_label="Constructive / Risk-On",
            pill_label="Risk-On",
            supporting_signals=["SPY above SMA200."],
            cautionary_signals=["Near-term extension watch."],
        ),
        indices=[
            IndexQuoteSnapshot(symbol="^GSPC", name="S&P 500", price=5612.45, change_abs=42.10, change_pct=0.76),
            IndexQuoteSnapshot(symbol="^IXIC", name="Nasdaq", price=18290.10, change_abs=195.40, change_pct=1.08),
            IndexQuoteSnapshot(symbol="^DJI", name="Dow Jones", price=41210.00, change_abs=210.50, change_pct=0.51),
            IndexQuoteSnapshot(symbol="^RUT", name="Russell 2000", price=2218.75, change_abs=24.30, change_pct=1.11),
        ],
        volume=CompositeVolumeSummary(
            composite_paced_rvol=1.32,
            composite_raw_rvol=0.33,
            band="Elevated",
            direction_context="on broad ETF gains",
            components=[
                BenchmarkVolumeSnapshot(symbol="SPY", price=561.2, change_pct=0.76, paced_rvol=1.28, band="Elevated"),
                BenchmarkVolumeSnapshot(symbol="QQQ", price=479.8, change_pct=1.12, paced_rvol=1.40, band="Elevated"),
                BenchmarkVolumeSnapshot(symbol="IWM", price=221.4, change_pct=1.09, paced_rvol=1.28, band="Elevated"),
            ],
        ),
        volatility_rates=VolatilityRatesSnapshot(
            vix_level=14.20,
            vix_change_abs=-0.85,
            vix_change_pct=-5.65,
            vix_band="Low",
            tnx_yield_pct=4.28,
            tnx_change_bps=-4.0,
        ),
        sector_breadth=SectorBreadthSnapshot(
            advancing_count=9,
            total_count=11,
            leaders=[
                SectorPerformance(symbol="XLK", sector="Technology", price=228.0, change_pct=1.45),
                SectorPerformance(symbol="XLI", sector="Industrials", price=131.5, change_pct=1.05),
            ],
            laggards=[
                SectorPerformance(symbol="XLU", sector="Utilities", price=70.5, change_pct=-0.42),
                SectorPerformance(symbol="XLP", sector="Consumer Staples", price=78.0, change_pct=-0.18),
            ],
            rotation_tilt="Cyclical / Risk-On",
            rsp_spy_spread_pct=0.35,
        ),
        unavailable_sections=[],
        as_of_utc="2026-07-08T14:30:00+00:00",
    )


def test_format_market_pulse_html_renders_full_report_and_dict_identically():
    formatter = FormattingService()
    report = _full_report()

    html_from_obj = formatter.format_market_pulse_html(report)
    html_from_dict = formatter.format_market_pulse_html(report.to_dict())

    assert html_from_obj == html_from_dict
    assert html_from_obj.startswith("<div class='market-pulse-card'>")

    # Header: status pill, regime pill, ET timestamp
    assert "mp-status-pill mp-status-pill--open" in html_from_obj
    assert "Market Open" in html_from_obj
    assert "mp-regime-pill mp-regime-pill--risk-on" in html_from_obj
    assert "Risk-On" in html_from_obj
    assert "Jul 8, 2026 · 10:30 AM ET" in html_from_obj

    # 4 major indices (HTML-escaped '&' in S&P 500)
    for label in ("S&amp;P 500", "Nasdaq", "Dow Jones", "Russell 2000"):
        assert label in html_from_obj
    assert "5,612.45" in html_from_obj
    assert "+0.76%" in html_from_obj
    assert "+1.08%" in html_from_obj

    # VIX, 10Y Yield bps, Paced RVOL
    assert "14.20" in html_from_obj
    assert "Low" in html_from_obj
    assert "10Y Yield" in html_from_obj
    assert "4.28%" in html_from_obj
    assert "-4 bps" in html_from_obj
    assert "1.32x · Elevated" in html_from_obj
    assert "SPY/QQQ/IWM Paced RVOL" in html_from_obj

    # Sector breadth
    assert "9/11 sectors green" in html_from_obj
    assert "Leaders:" in html_from_obj
    assert "XLK" in html_from_obj
    assert "Laggards:" in html_from_obj
    assert "XLU" in html_from_obj
    assert "RSP vs SPY +0.35%" in html_from_obj

    # Disclaimer
    assert MARKET_PULSE_DISCLAIMER in html_from_obj

    # Strict DOM isolation contract
    assert "data-ticker" not in html_from_obj
    assert "analysis-block" not in html_from_obj
    assert "stock-card" not in html_from_obj
    assert "None" not in html_from_obj


def test_format_market_pulse_html_partial_subsections_omit_only_missing_items():
    formatter = FormattingService()
    partial = MarketPulseReport(
        available=True,
        session=MarketSessionInfo(
            state="regular",
            label="Market Open",
            is_open=True,
            as_of_et="Jul 8, 2026 · 9:35 AM ET",
            last_completed_session_date="2026-07-07",
        ),
        posture=MarketRegimePosture(
            regime_code="cautious",
            regime_label="Mixed / Cautious",
            pill_label="Cautious",
        ),
        indices=[
            IndexQuoteSnapshot(symbol="^GSPC", name="S&P 500", price=5590.0, change_pct=0.15),
        ],
        volume=CompositeVolumeSummary(
            composite_paced_rvol=None,
            composite_raw_rvol=0.05,
            band="Early session",
            caveat=EARLY_SESSION_CAVEAT,
        ),
        volatility_rates=VolatilityRatesSnapshot(
            vix_level=18.5,
            vix_band="Normal",
            tnx_yield_pct=None,  # bond holiday / missing yield
            tnx_change_bps=None,
        ),
        sector_breadth=None,  # missing breadth
        unavailable_sections=["sector_breadth", "movers"],
    )

    rendered = formatter.format_market_pulse_html(partial)
    assert rendered.startswith("<div class='market-pulse-card'>")
    assert "S&amp;P 500" in rendered
    assert "18.50" in rendered
    # 10Y Yield omitted cleanly
    assert "10Y Yield" not in rendered
    # Early session caveat rendered cleanly
    assert "Early session" in rendered
    assert "9:45" in rendered
    # Breadth omitted cleanly
    assert "mp-breadth-row" not in rendered
    # Unavailable sections subtly surfaced
    assert "Unavailable: sector breadth, movers" in rendered
    # Zero 'None' text artifacts
    assert "None" not in rendered
    assert "data-ticker" not in rendered
    assert "analysis-block" not in rendered
    assert "stock-card" not in rendered


@pytest.mark.parametrize(
    "bad_input",
    [
        None,
        {},
        {"available": False, "unavailable_reason": "Feed down"},
        MarketPulseReport(available=False, unavailable_reason="Feed down"),
    ],
)
def test_format_market_pulse_html_unavailable_or_none_returns_empty_string(bad_input):
    formatter = FormattingService()
    assert formatter.format_market_pulse_html(bad_input) == ""


def test_format_market_pulse_html_escapes_xss_payloads():
    formatter = FormattingService()
    xss = "<script>alert('xss')</script>"
    attr_xss = "'><img src=x onerror=alert(1)>"

    payload = {
        "available": True,
        "session": {
            "state": "regular",
            "label": f"Open {xss}",
            "is_open": True,
            "as_of_et": f"Now {attr_xss}",
            "delay_note": xss,
        },
        "posture": {
            "regime_code": "cautious",
            "regime_label": f"Regime {attr_xss}",
            "pill_label": f"Pill {xss}",
        },
        "indices": [
            {"symbol": "^GSPC", "name": f"S&P {xss}", "price": 5500.0, "change_pct": 0.5},
        ],
        "volume": {
            "composite_paced_rvol": 1.1,
            "band": f"Normal {xss}",
            "caveat": f"Caveat {attr_xss}",
        },
        "sector_breadth": {
            "advancing_count": 5,
            "total_count": 11,
            "leaders": [{"symbol": f"XLK{xss}", "sector": attr_xss, "change_pct": 1.2}],
            "laggards": [{"symbol": f"XLE{attr_xss}", "sector": xss, "change_pct": -0.8}],
        },
        "unavailable_sections": [f"movers_{xss}"],
    }

    rendered = formatter.format_market_pulse_html(payload)
    assert "<script>" not in rendered
    assert "<img " not in rendered
    assert "'><img" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "&#x27;&gt;&lt;img" in rendered
    assert "data-ticker" not in rendered
    assert "analysis-block" not in rendered
    assert "stock-card" not in rendered


def test_frontend_market_pulse_contracts_exist_in_html_js_and_css():
    index_html = (ROOT_DIR / "web" / "index.html").read_text(encoding="utf-8")
    components_js = (ROOT_DIR / "web" / "js" / "components" / "chat-interface.js").read_text(encoding="utf-8")
    style_css = (ROOT_DIR / "web" / "styles" / "market-pulse.css").read_text(encoding="utf-8")

    # Starter chip in index.html
    assert "How's the market doing today?" in index_html
    assert "example-chip" in index_html

    # market_pulse_html handling in components.js
    assert "market_pulse_html" in components_js
    assert "marketPulseHtml" in components_js
    assert "market-pulse-message" in components_js

    # .market-pulse-card styles in style.css
    assert ".market-pulse-card" in style_css
    assert ".mp-indices-grid" in style_css
    assert ".mp-metrics-strip" in style_css
