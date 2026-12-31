"""Tests for resilient recommendation summary parsing and company description formatting."""

import html
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

from web.services.formatting_service import FormattingService, RULES_DISCLAIMER


def _make_analysis(
    ticker: str = "AAPL",
    company_name: str = "Apple Inc.",
    price: float = 200.0,
    company_description: str = "",
    quote_extra: dict | None = None,
    recommendations: dict | None = None,
    price_history: dict | None = None,
):
    quote_data = {"symbol": ticker, "name": company_name, "price": price, "currency": "USD"}
    if quote_extra:
        quote_data.update(quote_extra)
    if recommendations is None:
        recommendations = {
            "short_term": {"label": "BUY", "summary": "Technical: bullish momentum"},
            "medium_term": {"label": "HOLD", "summary": "Fundamentals: stable valuation"},
            "long_term": {"label": "BUY", "summary": "Fundamentals: durable cash flow"},
        }
    if price_history is None:
        price_history = {
            "dates": ["2026-01-01", "2026-01-30"],
            "prices": [190.0, 200.0],
        }
    return SimpleNamespace(
        ticker=ticker,
        company_name=company_name,
        quote={"status": "ok", "data": quote_data},
        recommendations=recommendations,
        news={"news": []},
        price_history=price_history,
        ownership={},
        insiders=[],
        dividends=[],
        peers=[],
        company_description=company_description,
    )


def test_parse_summary_sections_accepts_singular_and_plural():
    fmt = FormattingService()
    plural = "Fundamentals: valuation stable | Technical: trend strong | Sentiment: positive headlines"
    singular = "Fundamental: valuation stable | Technical: trend strong | Sentiment: positive headlines"

    p = fmt._parse_summary_sections(plural)
    s = fmt._parse_summary_sections(singular)

    assert p["fundamental"] == "valuation stable"
    assert s["fundamental"] == "valuation stable"
    assert p["technical"] == "trend strong"
    assert s["technical"] == "trend strong"
    assert p["sentiment"] == "positive headlines"
    assert s["sentiment"] == "positive headlines"


class TestBuildCompanyDescription:
    def test_extracts_first_sentence_without_splitting_on_inc(self):
        summary = (
            "Apple Inc. designs, manufactures, and markets smartphones and computers. "
            "It also sells services."
        )
        display, full = FormattingService.build_company_description(business_summary=summary)

        expected = "Apple Inc. designs, manufactures, and markets smartphones and computers."
        assert display == expected
        assert full == expected

    def test_extracts_first_sentence_without_splitting_on_us_and_collapses_whitespace(self):
        summary = "  U.S.   Bancorp\n\tprovides   banking   services.   Founded in 1863.  "
        display, full = FormattingService.build_company_description(business_summary=summary)

        expected = "U.S. Bancorp provides banking services."
        assert display == expected
        assert full == expected

    def test_long_first_sentence_truncates_on_word_boundary_and_preserves_full_tooltip(self):
        first_sentence = (
            "NVIDIA Corporation develops, designs, manufactures, and markets accelerated "
            "computing platforms, data center GPUs, networking hardware, enterprise AI software, "
            "and visualization tools worldwide."
        )
        assert len(first_sentence) > 160
        summary = f"{first_sentence} It was founded in 1993."

        display, full = FormattingService.build_company_description(
            business_summary=summary,
            max_length=160,
        )

        assert full == first_sentence
        assert len(display) <= 160
        assert display.endswith("\u2026")
        assert not display[:-1].endswith((" ", ",", ";", ":", "-"))
        # Word-boundary truncation: prefix before ellipsis matches a word prefix of first_sentence
        prefix = display[:-1]
        assert first_sentence.startswith(prefix)
        assert first_sentence[len(prefix)] in (" ", ",", ";", ":", "-")

    def test_long_first_sentence_renders_full_text_in_title_tooltip(self):
        first_sentence = (
            "NVIDIA Corporation develops, designs, manufactures, and markets accelerated "
            "computing platforms, data center GPUs, networking hardware, enterprise AI software, "
            "and visualization tools worldwide."
        )
        summary = f"{first_sentence} It was founded in 1993."
        expected_display, expected_full = FormattingService.build_company_description(
            business_summary=summary
        )
        analysis = _make_analysis(
            ticker="NVDA",
            company_name="NVIDIA Corporation",
            company_description=expected_display,
            recommendations={
                "short_term": {"label": "BUY", "summary": "Technical: strong trend"},
                "medium_term": {"label": "BUY", "summary": "Fundamentals: high growth"},
                "long_term": {"label": "BUY", "summary": "Fundamentals: AI leader"},
                "company_profile": {"business_summary": summary},
            },
        )

        rendered = FormattingService().format_analysis_html(analysis)
        match = re.search(r"<p class='stock-company-desc' title='([^']*)'>([^<]*)</p>", rendered)
        assert match is not None
        assert html.unescape(match.group(1)) == expected_full
        assert html.unescape(match.group(2)) == expected_display
        assert len(html.unescape(match.group(1))) > len(html.unescape(match.group(2)))

    def test_fallback_to_industry_and_sector_and_deduplicates_identical_values(self):
        display, full = FormattingService.build_company_description(
            business_summary=None,
            industry="Semiconductors",
            sector="Technology",
        )
        assert display == "Semiconductors · Technology"
        assert full == "Semiconductors · Technology"

        dedup_display, dedup_full = FormattingService.build_company_description(
            business_summary="",
            industry="Utilities",
            sector="Utilities",
        )
        assert dedup_display == "Utilities"
        assert dedup_full == "Utilities"

    def test_missing_profile_data_returns_empty_strings(self):
        assert FormattingService.build_company_description() == ("", "")
        assert FormattingService.build_company_description(
            business_summary="   ",
            industry=None,
            sector="",
        ) == ("", "")


class TestCompanyDescriptionRendering:
    def test_html_escaping_prevents_xss_in_text_and_title(self):
        malicious = """<script>alert("x")</script> & 'quotes' company. Second sentence."""
        analysis = _make_analysis(company_description=malicious)

        rendered = FormattingService().format_analysis_html(analysis)

        assert "<script>" not in rendered
        assert "</script>" not in rendered
        match = re.search(r"<p class='stock-company-desc' title='([^']*)'>([^<]*)</p>", rendered)
        assert match is not None
        raw_title, raw_body = match.group(1), match.group(2)
        assert "&lt;script&gt;" in raw_title
        assert "&lt;script&gt;" in raw_body
        assert "&amp;" in raw_title and "&amp;" in raw_body
        assert "&#x27;quotes&#x27;" in raw_title and "&#x27;quotes&#x27;" in raw_body
        assert "&quot;x&quot;" in raw_title and "&quot;x&quot;" in raw_body

    def test_description_renders_after_header_and_before_chart_and_recommendations(self):
        desc = "Apple Inc. designs, manufactures, and markets smartphones and computers."
        analysis = _make_analysis(
            ticker="AAPL",
            company_name="Apple Inc.",
            company_description=desc,
        )

        rendered = FormattingService().format_analysis_html(analysis)

        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in rendered
        header_idx = rendered.index("<div class='stock-card-header'>")
        desc_idx = rendered.index("<p class='stock-company-desc'")
        perf_idx = rendered.index("<div class=\"perf-bar")
        rec_idx = rendered.index("<div class='rec-section-wrap'")

        assert header_idx < desc_idx < rec_idx < perf_idx
        assert f"<p class='stock-company-desc' title='{desc}'>{desc}</p>" in rendered

    def test_fallback_and_ensure_analysis_markup_render_company_description(self):
        fmt = FormattingService()
        desc = "Microsoft Corporation develops and supports software, services, devices, and solutions."
        result_data = {
            "company_name": "Microsoft Corporation",
            "price": 420.0,
            "currency": "USD",
            "company_description": desc,
            "recommendations": {
                "short_term": {"label": "BUY", "summary": "Technical: uptrend"},
                "medium_term": {"label": "BUY", "summary": "Fundamentals: strong cloud growth"},
                "long_term": {"label": "STRONG BUY", "summary": "Fundamentals: durable moat"},
            },
        }

        fallback_html = fmt.build_analysis_fallback_html(result_data, "MSFT")
        assert "<div class='analysis-block stock-card' data-ticker='MSFT'>" in fallback_html
        assert f"<p class='stock-company-desc' title='{desc}'>{desc}</p>" in fallback_html
        assert (
            fallback_html.index("<div class='stock-card-header'>")
            < fallback_html.index("<p class='stock-company-desc'")
            < fallback_html.index("<div class='rec-section'>")
        )

        rebuilt_html = fmt.ensure_analysis_markup(result_data, "MSFT", "<div>incomplete</div>")
        assert "<div class='analysis-block stock-card' data-ticker='MSFT'>" in rebuilt_html
        assert f"<p class='stock-company-desc' title='{desc}'>{desc}</p>" in rebuilt_html

    def test_omits_description_cleanly_when_no_profile_fields_exist(self):
        analysis = _make_analysis(
            ticker="^GSPC",
            company_name="S&P 500",
            price=5500.0,
            company_description="",
            quote_extra={},
            recommendations={
                "short_term": {"label": "HOLD", "summary": "Technical: neutral"},
                "medium_term": {"label": "HOLD", "summary": "Technical: range-bound"},
                "long_term": {"label": "HOLD", "summary": "Technical: steady"},
            },
        )

        rendered = FormattingService().format_analysis_html(analysis)

        assert "<div class='analysis-block stock-card' data-ticker='^GSPC'>" in rendered
        assert "<div class='stock-card-header'>" in rendered
        assert "<p class='stock-company-desc'" not in rendered


def test_company_description_css_and_cache_buster_present():
    style_css = "\n".join(
        (ROOT / "web" / "styles" / name).read_text(encoding="utf-8")
        for name in ("analysis-card-layout.css", "analysis-card-controls.css")
    )
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert ".stock-company-desc" in style_css
    assert ".company-desc-toggle" in style_css
    assert "/static/style.css?v=30" in index_html


class TestOptionAAnalysisCard:
    def test_expanded_chart_default_six_periods_and_safe_embedded_json(self):
        xss_date = '2026-01-02</script><img src="x" onerror="alert(1)">'
        analysis = _make_analysis(
            ticker="AAPL",
            company_name="Apple Inc.",
            price_history={
                "dates": ["2026-01-01", xss_date],
                "prices": [190.0, 200.5],
            },
        )

        rendered = FormattingService().format_analysis_html(analysis)

        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in rendered
        assert "<script" not in rendered.lower()
        assert "</script>" not in rendered.lower()

        chart_tag_match = re.search(
            r'<div id="([^"]+)" class="chart-container"([^>]*)>',
            rendered,
        )
        assert chart_tag_match is not None
        chart_id, chart_attrs = chart_tag_match.group(1), chart_tag_match.group(2)
        assert "display:none" not in chart_attrs.replace(" ", "").lower()
        assert 'data-auto-init="true"' in chart_attrs
        assert 'data-ticker="AAPL"' in chart_attrs
        assert 'data-default-period="1d"' in chart_attrs

        payload_match = re.search(r'data-initial-chart="([^"]+)"', chart_attrs)
        assert payload_match is not None
        decoded = json.loads(html.unescape(payload_match.group(1)))
        assert decoded == {
            "period": "1d",
            "dates": ["2026-01-01", xss_date],
            "prices": [190.0, 200.5],
        }

        for period in ("1d", "5d", "1mo", "3mo", "6mo", "1y"):
            expected_class = "period-btn active" if period == "1d" else "period-btn"
            assert (
                f'class="{expected_class}" data-period="{period}" data-ticker="AAPL" data-chart-id="{chart_id}"'
                in rendered
            )

        assert (
            f'class="toggle-chart-btn" data-action="toggle-chart" data-chart-id="{chart_id}" '
            f'data-ticker="AAPL" aria-expanded="true" aria-controls="{chart_id}"'
        ) in rendered
        assert f'<span id="btn_{chart_id}">Hide ▴</span>' in rendered

    @pytest.mark.parametrize(
        "price_history",
        [
            None,
            {},
            {"dates": [], "prices": []},
            {"dates": ["2026-01-01", "2026-01-02"], "prices": [float("nan"), "invalid"]},
        ],
    )
    def test_empty_or_non_finite_price_history_omits_chart_section_cleanly(self, price_history):
        analysis = _make_analysis(ticker="AAPL")
        analysis.price_history = price_history
        rendered = FormattingService().format_analysis_html(analysis)

        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in rendered
        assert "<div class='rec-section-title'>Time Horizon Recommendations</div>" in rendered
        assert 'class="chart-section"' not in rendered
        assert 'class="chart-container"' not in rendered

    def test_option_a_horizons_and_detail_tabs_layout_without_legacy_toggles(self):
        analysis = _make_analysis(
            ticker="AAPL",
            recommendations={
                "short_term": {
                    "label": "BUY",
                    "summary": "Technical: MACD bullish crossover, RSI healthy | Sentiment: positive news",
                },
                "medium_term": {
                    "label": "HOLD",
                    "summary": "Fundamentals: valuation stable | Technical: RSI neutral",
                },
                "long_term": {
                    "label": "STRONG BUY",
                    "summary": "Fundamentals: strong cash flow | Technical: uptrend",
                },
            },
        )
        analysis.ownership = {"institutional": "60.2%", "retail": "39.7%", "insider": "0.1%"}
        analysis.insiders = [
            {
                "insider_name": "Tim Cook",
                "relationship": "CEO",
                "transaction_type": "Sale",
                "shares": 10000,
                "date": "2026-01-10",
                "price": 200.0,
            }
        ]
        analysis.dividends = [
            {"date": "2025-11-10", "amount": 0.25},
            {"date": "2025-08-11", "amount": 0.25},
        ]
        analysis.peers = [
            {
                "ticker": "MSFT",
                "name": "Microsoft",
                "pe_ratio": 32.1,
                "market_cap": "3.1T",
                "price": 420.0,
                "sector": "Technology",
            }
        ]
        analysis.news = {
            "news": [
                {"headline": "Apple launches next-gen chips", "url": "https://example.com/aapl-chips"},
                {"headline": "Services revenue hits record", "url": "https://example.com/aapl-services"},
            ]
        }

        rendered = FormattingService().format_analysis_html(analysis)

        assert "section-toggle" not in rendered
        assert "onclick=" not in rendered

        assert '<div class="horizon-btn-row" role="tablist"' in rendered
        horizon_buttons = re.findall(r'<button type="button" class="horizon-btn" role="tab"[^>]*>', rendered)
        assert len(horizon_buttons) == 3
        assert all('aria-selected="false"' in btn for btn in horizon_buttons)
        assert '<span class="horizon-btn-term">Short-term</span><span class="horizon-btn-window">1W</span>' in rendered
        assert '<span class="horizon-btn-term">Medium-term</span><span class="horizon-btn-window">3M</span>' in rendered
        assert '<span class="horizon-btn-term">Long-term</span><span class="horizon-btn-window">6-12M</span>' in rendered

        horizon_panels = re.findall(r'<div id="[^"]+" class="horizon-panel" role="tabpanel"[^>]*>', rendered)
        assert len(horizon_panels) == 3
        assert all(" hidden>" in panel for panel in horizon_panels)

        assert RULES_DISCLAIMER in rendered
        assert "<div class='rec-section-title'>Time Horizon Recommendations</div>" in rendered
        assert "badge-buy" in rendered
        assert "badge-hold" in rendered
        assert "badge-strong-buy" in rendered
        assert re.search(r'<span title="[^"]+">MACD</span>', rendered) is not None
        assert re.search(r'<span title="[^"]+">RSI</span>', rendered) is not None

        assert '<div class="detail-tab-row" role="tablist"' in rendered
        detail_buttons = re.findall(
            r'<button type="button" class="detail-tab-btn" role="tab"[^>]*>.*?</button>',
            rendered,
        )
        assert len(detail_buttons) == 5
        assert all('aria-selected="false"' in btn for btn in detail_buttons)
        assert ">Ownership</button>" in rendered
        assert 'Insiders <span class="tab-count">1</span>' in rendered
        assert 'Dividends <span class="tab-count">2</span>' in rendered
        assert 'Peers <span class="tab-count">1</span>' in rendered
        assert 'News <span class="tab-count">2</span>' in rendered

        detail_panels = re.findall(r'<div id="[^"]+" class="detail-panel" role="tabpanel"[^>]*>', rendered)
        assert len(detail_panels) == 5
        assert all(" hidden>" in panel for panel in detail_panels)

    def test_detail_tabs_omit_empty_optional_sections_and_keep_ownership_fallback(self):
        analysis = _make_analysis(ticker="AAPL")
        analysis.ownership = {}
        analysis.insiders = []
        analysis.dividends = []
        analysis.peers = []
        analysis.news = {"news": []}

        rendered = FormattingService().format_analysis_html(analysis)

        detail_buttons = re.findall(
            r'<button type="button" class="detail-tab-btn" role="tab"[^>]*>.*?</button>',
            rendered,
        )
        assert len(detail_buttons) == 1
        assert ">Ownership</button>" in detail_buttons[0]
        assert "Ownership data unavailable" in rendered
        assert "tab-count" not in rendered
        for omitted in ("Insiders", "Dividends", "Peers", "News"):
            assert f">{omitted}" not in rendered

    def test_unique_ids_across_rapid_calls_and_stock_comparison(self):
        fmt = FormattingService()
        a1 = _make_analysis(ticker="AAPL", company_name="Apple Inc.")
        a2 = _make_analysis(ticker="MSFT", company_name="Microsoft Corp.")

        card1 = fmt.format_analysis_html(a1)
        card2 = fmt.format_analysis_html(a1)
        id_attr_re = re.compile(r'(?<![A-Za-z0-9_-])id="([^"]+)"')
        ids1 = id_attr_re.findall(card1)
        ids2 = id_attr_re.findall(card2)
        assert len(ids1) > 0
        assert len(ids1) == len(set(ids1))
        assert len(ids2) == len(set(ids2))
        assert set(ids1).isdisjoint(set(ids2))

        comp_html = fmt.format_stock_comparison([a1, a2])
        comp_ids = id_attr_re.findall(comp_html)
        assert len(comp_ids) > 0
        assert len(comp_ids) == len(set(comp_ids))
        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in comp_html
        assert "<div class='analysis-block stock-card' data-ticker='MSFT'>" in comp_html

    def test_ensure_analysis_markup_accepts_option_a_card_and_fails_open_on_partial_data(self):
        fmt = FormattingService()
        analysis = _make_analysis(ticker="AAPL")
        rendered = fmt.format_analysis_html(analysis)

        assert fmt.ensure_analysis_markup({}, "AAPL", rendered) == rendered

        malformed = SimpleNamespace(
            ticker="AAPL",
            company_name="Apple Inc.",
            quote="not-a-dict",
            recommendations=None,
            news=123,
            price_history="bad-history",
            ownership="bad-ownership",
            insiders="bad-insiders",
            dividends=None,
            peers=42,
            company_description=None,
        )
        partial_html = fmt.format_analysis_html(malformed)
        assert "<div class='analysis-block stock-card' data-ticker='AAPL'>" in partial_html
        assert "<div class='stock-card-header'>" in partial_html


def test_option_a_frontend_js_css_wiring_and_cache_busters():
    main_js = "\n".join(
        (ROOT / "web" / "js" / name).read_text(encoding="utf-8")
        for name in ("chart-levels.js", "chart-renderer.js", "analysis-charts.js", "analysis-cards.js")
    )
    components_js = (ROOT / "web" / "js" / "components" / "chat-interface.js").read_text(encoding="utf-8")
    style_css = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted((ROOT / "web" / "styles").glob("*.css"))
    )
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert "window.initAnalysisCards" in main_js
    assert "window.chartInstances" in main_js
    assert "data-initial-chart" in main_js
    assert "yVolume" in main_js
    assert "isVolumeBar" in main_js
    assert "formatChartVolume" in main_js

    assert "initAnalysisCards()" in components_js

    for selector in (
        ".analysis-main-split",
        ".horizon-btn-row",
        ".horizon-btn",
        ".horizon-disclaimer-trigger",
        ".horizon-disclaimer-popover",
        ".detail-tab-row",
        ".detail-tab-btn",
    ):
        assert selector in style_css

    assert "/static/style.css?v=30" in index_html
    assert "/static/components.js?v=17" in index_html
    assert "/static/main.js?v=22" in index_html
    assert "getLabelForValue" in main_js
    assert "toggle-company-desc" in main_js
    assert "height: 220px !important;" not in style_css


def test_long_company_description_renders_expandable_more_button():
    full_summary = (
        "NVIDIA Corporation operates as a data center scale AI infrastructure company "
        "in the United States, Taiwan, China, Hong Kong, Europe, and internationally. "
        "It offers GPUs, networking, and AI enterprise software platforms."
    )
    analysis = _make_analysis(
        ticker="NVDA",
        company_name="NVIDIA Corporation",
        company_description="",
        quote_extra={"business_summary": full_summary},
    )

    rendered = FormattingService().format_analysis_html(analysis)

    assert "class='stock-company-desc-wrap'" in rendered
    assert "data-action='toggle-company-desc'" in rendered
    assert ">More</button>" in rendered
    assert f"<p class='stock-company-desc stock-company-desc-full' hidden>{full_summary}</p>" in rendered
