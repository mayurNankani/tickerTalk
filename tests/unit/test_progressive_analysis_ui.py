"""Unit tests for progressive analysis card rendering and in-place hydration."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INDEX_HTML = ROOT / "web" / "index.html"
PROGRESSIVE_JS = ROOT / "web" / "js" / "analysis-progressive.js"
CHAT_INTERFACE_JS = ROOT / "web" / "js" / "components" / "chat-interface.js"
STOCK_MODAL_JS = ROOT / "web" / "js" / "components" / "stock-modal.js"
PAPER_CHARTS_JS = ROOT / "web" / "js" / "paper-charts.js"
CONTROLS_CSS = ROOT / "web" / "styles" / "analysis-card-controls.css"
JSC_PATH = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
)


def _run_jsc(script: str) -> str:
    if not JSC_PATH.exists():
        pytest.skip("JavaScriptCore (jsc) not available on this host")
    proc = subprocess.run(
        [str(JSC_PATH), "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"jsc failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc.stdout.strip()


def test_progressive_script_and_wiring_present():
    index_text = INDEX_HTML.read_text(encoding="utf-8")
    assert "/static/js/analysis-progressive.js" in index_text
    assert (
        index_text.index("analysis-progressive.js")
        < index_text.index("analysis-cards.js")
    )
    assert '@click="analyzeStock(msg.analyzeTicker)"' in index_text
    assert 'x-show="loading && !pendingProgressiveId"' in index_text

    chat_js = CHAT_INTERFACE_JS.read_text(encoding="utf-8")
    assert "async analyzeStock(" in chat_js
    assert "buildProgressiveAnalysisCardHtml" in chat_js
    assert "hydrateProgressiveAnalysisCard" in chat_js

    modal_js = STOCK_MODAL_JS.read_text(encoding="utf-8")
    assert "stock: stockSnapshot" in modal_js

    paper_js = PAPER_CHARTS_JS.read_text(encoding="utf-8")
    assert "buildProgressiveAnalysisCardHtml" in paper_js
    assert "hydrateProgressiveAnalysisCard" in paper_js

    css_text = CONTROLS_CSS.read_text(encoding="utf-8")
    assert ".progressive-skeleton-bar" in css_text
    assert ".stock-card.analysis-hydrated" in css_text


def test_build_progressive_card_html_structure_and_initial_chart():
    src = PROGRESSIVE_JS.read_text(encoding="utf-8")
    harness = f"""
const window = {{}};
{src}

const htmlDefault = window.buildProgressiveAnalysisCardHtml({{
    ticker: 'aapl',
    cardUid: 'uid123',
    stockMeta: {{ name: 'Apple Inc.', price: 195.5, change_percent: 1.25, change_absolute: 2.41 }}
}});

const htmlCached = window.buildProgressiveAnalysisCardHtml({{
    ticker: 'MSFT',
    cardUid: 'uid456',
    initialChartData: {{
        period: '1d',
        dates: ['09:30', '10:00'],
        prices: [400, 404],
        volumes: [1000, 1500]
    }}
}});

const htmlIndex = window.buildProgressiveAnalysisCardHtml({{
    ticker: '^GSPC',
    cardUid: 'uid789'
}});

print(JSON.stringify({{ htmlDefault, htmlCached, htmlIndex }}));
"""
    out = json.loads(_run_jsc(harness))

    default_html = out["htmlDefault"]
    assert 'data-ticker="AAPL"' in default_html
    assert 'data-progressive-id="uid123"' in default_html
    assert 'class="analysis-block stock-card is-loading-analysis"' in default_html
    assert 'id="chart_AAPL_uid123"' in default_html
    assert 'data-auto-init="true"' in default_html
    assert "Apple Inc." in default_html
    assert "$195.50" in default_html
    assert "price-up" in default_html
    assert "Analyzing…" in default_html
    assert "/api/logo/AAPL" in default_html

    cached_html = out["htmlCached"]
    assert "data-initial-chart=" in cached_html
    assert "+1.00% (+$4.00)" in cached_html
    assert 'style="display:none;"' in cached_html

    index_html = out["htmlIndex"]
    assert 'id="chart__GSPC_uid789"' in index_html
    assert "/api/logo/" not in index_html


def test_modified_js_files_parse_cleanly_in_jsc():
    if not JSC_PATH.exists():
        pytest.skip("JavaScriptCore (jsc) not available on this host")
    for js_path in (PROGRESSIVE_JS, CHAT_INTERFACE_JS, STOCK_MODAL_JS, PAPER_CHARTS_JS):
        proc = subprocess.run(
            [str(JSC_PATH), "-e", f"new Function({json.dumps(js_path.read_text(encoding='utf-8'))});"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {js_path.name}: {proc.stderr}"

