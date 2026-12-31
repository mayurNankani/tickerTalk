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
CHART_LEVELS_JS = ROOT / "web" / "js" / "chart-levels.js"
CHART_RENDERER_JS = ROOT / "web" / "js" / "chart-renderer.js"
ANALYSIS_CHARTS_JS = ROOT / "web" / "js" / "analysis-charts.js"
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
    assert 'class="analysis-main-split has-tech-setup"' in default_html
    assert 'class="tech-setup-strip tech-setup-skeleton"' in default_html
    assert default_html.index('class="rec-section-wrap"') < default_html.index('class="analysis-main-split has-tech-setup"')

    cached_html = out["htmlCached"]
    assert "data-initial-chart=" in cached_html
    assert "+1.00% (+$4.00)" in cached_html
    assert 'style="display:none;"' in cached_html

    index_html = out["htmlIndex"]
    assert 'id="chart__GSPC_uid789"' in index_html
    assert "/api/logo/" not in index_html


def test_typed_analyze_message_extracts_ticker_for_progressive_chart():
    src = CHAT_INTERFACE_JS.read_text(encoding="utf-8")
    harness = f"""
let capturedFactory = null;
const window = {{}};
const Alpine = {{ data: (name, fn) => {{ if (name === 'chatInterface') capturedFactory = fn; }} }};
{src}
window.registerChatInterfaceComponent();
const inst = capturedFactory();
const cases = {{
    lowerTicker: inst.extractProgressiveAnalysisTicker('analyze aapl'),
    british: inst.extractProgressiveAnalysisTicker('Analyse AAPL'),
    american: inst.extractProgressiveAnalysisTicker('analyze msft'),
    dollar: inst.extractProgressiveAnalysisTicker('Analyze $nvda stock'),
    dotted: inst.extractProgressiveAnalysisTicker('Full analysis of BRK.B'),
    runPhrase: inst.extractProgressiveAnalysisTicker('Please run analysis on TSLA?'),
    appleBritish: inst.extractProgressiveAnalysisTicker('Analyse Apple'),
    appleAmerican: inst.extractProgressiveAnalysisTicker('Analyze Apple'),
    teslaCompany: inst.extractProgressiveAnalysisTicker('analyze tesla'),
    nvidiaCompany: inst.extractProgressiveAnalysisTicker('Analyze NVIDIA'),
    microsoftCompany: inst.extractProgressiveAnalysisTicker('analyze microsoft'),
    amazonCompany: inst.extractProgressiveAnalysisTicker('Analyze Amazon stock'),
    googleCompany: inst.extractProgressiveAnalysisTicker('Analyze Google'),
    alphabetCompany: inst.extractProgressiveAnalysisTicker('Analyze Alphabet'),
    metaCompany: inst.extractProgressiveAnalysisTicker('Analyze Meta'),
    netflixCompany: inst.extractProgressiveAnalysisTicker('Analyze Netflix'),
    genericWord: inst.extractProgressiveAnalysisTicker('Analyze this'),
    unknownLongWord: inst.extractProgressiveAnalysisTicker('Analyze something'),
    question: inst.extractProgressiveAnalysisTicker('Why is AAPL down today?')
}};
print(JSON.stringify(cases));
"""
    out = json.loads(_run_jsc(harness))
    assert out["lowerTicker"] == "AAPL"
    assert out["british"] == "AAPL"
    assert out["american"] == "MSFT"
    assert out["dollar"] == "NVDA"
    assert out["dotted"] == "BRK.B"
    assert out["runPhrase"] == "TSLA"
    assert out["appleBritish"] == "AAPL"
    assert out["appleAmerican"] == "AAPL"
    assert out["teslaCompany"] == "TSLA"
    assert out["nvidiaCompany"] == "NVDA"
    assert out["microsoftCompany"] == "MSFT"
    assert out["amazonCompany"] == "AMZN"
    assert out["googleCompany"] == "GOOGL"
    assert out["alphabetCompany"] == "GOOGL"
    assert out["metaCompany"] == "META"
    assert out["netflixCompany"] == "NFLX"
    assert out["genericWord"] is None
    assert out["unknownLongWord"] is None
    assert out["question"] is None


def test_build_level_overlay_datasets_daily_curves_and_intraday_ma():
    src = CHART_LEVELS_JS.read_text(encoding="utf-8")
    harness = f"""
const window = {{}};
const document = {{}};
{src}

// 1. Daily period with real sma50 & sma200 series arrays
const dailyDates = ['2026-01-02', '2026-01-03', '2026-01-04', '2026-01-05', '2026-01-06'];
const dailyPrices = [190, 192, 195, 194, 198];
const dailyLevels = {{ support: 185, resistance: 205, sma50: 191.5, sma200: 180.25 }};
const dailySmaSeries = {{
    sma50: [null, 189.1, 190.2, 191.0, 192.45],
    sma200: [178.0, 178.5, 179.0, 179.6, 180.3]
}};
const dailyDatasets = buildLevelOverlayDatasets(dailyDates, dailyLevels, true, {{
    period: '6mo',
    prices: dailyPrices,
    smaSeries: dailySmaSeries
}});

// 2. Daily period fallback computing rolling SMA 50 from prices when smaSeries missing
const longDates = Array.from({{ length: 55 }}, (_, i) => `2026-02-${{String(i + 1).padStart(2, '0')}}`);
const longPrices = Array.from({{ length: 55 }}, (_, i) => 100 + i);
const fallbackDailyDatasets = buildLevelOverlayDatasets(longDates, {{ sma50: 99, sma200: 90 }}, true, {{
    period: '3mo',
    prices: longPrices
}});

// 3. Intraday 1d with 25 bars -> curved MA 20 + clearly labeled daily SMA 50/200
const intradayDates = Array.from({{ length: 25 }}, (_, i) => `2026-03-01 09:${{String(i).padStart(2, '0')}}`);
const intradayPrices = Array.from({{ length: 25 }}, (_, i) => 200 + i * 0.5);
const intradayDatasets = buildLevelOverlayDatasets(intradayDates, dailyLevels, true, {{
    period: '1d',
    prices: intradayPrices
}});

// 4. Intraday 1d with 12 bars -> curved MA 10
const shortIntradayDates = intradayDates.slice(0, 12);
const shortIntradayPrices = intradayPrices.slice(0, 12);
const shortIntradayDatasets = buildLevelOverlayDatasets(shortIntradayDates, dailyLevels, false, {{
    period: '1d',
    prices: shortIntradayPrices
}});

print(JSON.stringify({{
    dailyDatasets,
    fallbackDailyDatasets,
    intradayDatasets,
    shortIntradayDatasets
}}));
"""
    out = json.loads(_run_jsc(harness))

    # Daily curved SMA 50 & SMA 200
    daily_by_name = {ds["levelName"]: ds for ds in out["dailyDatasets"]}
    assert "SMA 50" in daily_by_name
    assert "SMA 200" in daily_by_name
    sma50 = daily_by_name["SMA 50"]
    sma200 = daily_by_name["SMA 200"]
    assert sma50["label"] == "SMA 50 ($192.45)"
    assert sma50["data"] == [None, 189.1, 190.2, 191.0, 192.45]
    assert sma50["tension"] == 0.25
    assert sma50["spanGaps"] is True
    assert sma200["label"] == "SMA 200 ($180.30)"
    assert sma200["data"] == [178.0, 178.5, 179.0, 179.6, 180.3]
    assert sma200["tension"] == 0.25
    assert sma200["spanGaps"] is True
    # Support/Resistance remain flat
    assert daily_by_name["Support"]["tension"] == 0
    assert daily_by_name["Support"]["data"] == [185] * 5

    # Daily fallback rolling SMA 50 computed from 55 prices; SMA 200 falls back to scalar
    fb_by_name = {ds["levelName"]: ds for ds in out["fallbackDailyDatasets"]}
    assert fb_by_name["SMA 50"]["tension"] == 0.25
    assert fb_by_name["SMA 50"]["spanGaps"] is True
    assert fb_by_name["SMA 50"]["data"][0] is None
    assert fb_by_name["SMA 50"]["data"][49] == 124.5
    assert fb_by_name["SMA 50"]["data"][54] == 129.5
    assert fb_by_name["SMA 50"]["label"] == "SMA 50 ($129.50)"
    assert fb_by_name["SMA 200"]["tension"] == 0
    assert fb_by_name["SMA 200"]["data"] == [90] * 55

    # Intraday 1d: rolling MA 5, MA 14, MA 20 curves + labeled Daily SMA 50/200
    intra_by_name = {ds["levelName"]: ds for ds in out["intradayDatasets"]}
    assert "MA 5" in intra_by_name
    assert "MA 14" in intra_by_name
    assert "MA 20" in intra_by_name
    ma20 = intra_by_name["MA 20"]
    assert ma20["tension"] == 0.25
    assert ma20["spanGaps"] is True
    assert ma20["data"][0] is None
    assert ma20["data"][18] is None
    assert ma20["data"][19] == 204.75
    assert ma20["data"][24] == 207.25
    assert ma20["label"] == "MA 20 ($207.25)"
    assert "SMA 50 (Daily)" in intra_by_name
    assert intra_by_name["SMA 50 (Daily)"]["label"] == "SMA 50 (Daily $191.50)"
    assert intra_by_name["SMA 50 (Daily)"]["tension"] == 0
    assert "SMA 200 (Daily)" in intra_by_name
    assert intra_by_name["SMA 200 (Daily)"]["label"] == "SMA 200 (Daily $180.25)"

    # Intraday 1d with 12 bars -> MA 5 (14 and 20 need >= 14 / 20 bars)
    short_by_name = {ds["levelName"]: ds for ds in out["shortIntradayDatasets"]}
    assert "MA 5" in short_by_name
    assert "MA 14" not in short_by_name
    assert "MA 20" not in short_by_name
    assert short_by_name["MA 5"]["tension"] == 0.25
    assert short_by_name["MA 5"]["data"][3] is None
    assert short_by_name["MA 5"]["data"][4] == 201.0


def test_build_level_overlay_datasets_selected_indicators_and_all_clear():
    src = CHART_LEVELS_JS.read_text(encoding="utf-8")
    harness = f"""
const window = {{}};
const document = {{}};
const renderCalls = [];
function renderChart(chartId, dates, prices, period) {{
    renderCalls.push({{ chartId, period, count: dates.length }});
}}
{src}

const dailyDates = ['2026-01-02', '2026-01-03', '2026-01-04', '2026-01-05', '2026-01-06'];
const dailyPrices = [190, 192, 195, 194, 198];
const levels = {{ support: 185, resistance: 205, invalidation: 181, sma50: 191.5, sma200: 180.25 }};
const smaSeries = {{
    sma50: [null, 189.1, 190.2, 191.0, 192.45],
    sma200: [178.0, 178.5, 179.0, 179.6, 180.3]
}};

const subsetDaily = buildLevelOverlayDatasets(dailyDates, levels, true, {{
    period: '6mo',
    prices: dailyPrices,
    smaSeries,
    selectedIndicators: new Set(['support', 'sma50'])
}});

const intradayDates = Array.from({{ length: 25 }}, (_, i) => `2026-03-01 09:${{String(i).padStart(2, '0')}}`);
const intradayPrices = Array.from({{ length: 25 }}, (_, i) => 200 + i * 0.5);
const subsetIntraday = buildLevelOverlayDatasets(intradayDates, levels, true, {{
    period: '1d',
    prices: intradayPrices,
    selectedIndicators: ['resistance', 'sma5', 'sma20']
}});

const emptySubset = buildLevelOverlayDatasets(dailyDates, levels, true, {{
    period: '6mo',
    prices: dailyPrices,
    smaSeries,
    selectedIndicators: new Set()
}});

// Exercise All / Clear / toggle state helpers with and without levels
chartOverlayState.set('chart_AAPL_1', {{
    dates: dailyDates,
    prices: dailyPrices,
    volumes: [],
    period: '6mo',
    levels,
    series: smaSeries,
    selectedIndicators: new Set(),
    showLevels: false
}});
const afterAll = Array.from(selectAllChartIndicators('chart_AAPL_1'));
const showAfterAll = chartOverlayState.get('chart_AAPL_1').showLevels;
const afterClear = Array.from(clearChartIndicators('chart_AAPL_1'));
const showAfterClear = chartOverlayState.get('chart_AAPL_1').showLevels;
const afterSingle = Array.from(setChartIndicatorSelected('chart_AAPL_1', 'sma20', true));

chartOverlayState.set('chart_NO_LEVELS', {{
    dates: dailyDates,
    prices: dailyPrices,
    volumes: [],
    period: '1d',
    levels: null,
    series: null,
    selectedIndicators: new Set(),
    showLevels: false
}});
const afterAllNoLevels = Array.from(selectAllChartIndicators('chart_NO_LEVELS'));

print(JSON.stringify({{
    subsetDailyKeys: subsetDaily.map(d => d.indicatorKey),
    subsetDailyNames: subsetDaily.map(d => d.levelName),
    subsetIntradayKeys: subsetIntraday.map(d => d.indicatorKey),
    subsetIntradayNames: subsetIntraday.map(d => d.levelName),
    emptyCount: emptySubset.length,
    afterAll,
    showAfterAll,
    afterClear,
    showAfterClear,
    afterSingle,
    afterAllNoLevels,
    renderCallCount: renderCalls.length
}}));
"""
    out = json.loads(_run_jsc(harness))
    assert out["subsetDailyKeys"] == ["support", "sma50"]
    assert out["subsetDailyNames"] == ["Support", "SMA 50"]
    assert out["subsetIntradayKeys"] == ["resistance", "sma5", "sma20"]
    assert out["subsetIntradayNames"] == ["Resistance", "MA 5", "MA 20"]
    assert out["emptyCount"] == 0
    assert set(out["afterAll"]) == {
        "resistance",
        "support",
        "invalidation",
        "sma5",
        "sma14",
        "sma20",
        "sma50",
        "sma200",
    }
    assert out["showAfterAll"] is True
    assert out["afterClear"] == []
    assert out["showAfterClear"] is False
    assert out["afterSingle"] == ["sma20"]
    assert set(out["afterAllNoLevels"]) == {"sma5", "sma14", "sma20", "sma50", "sma200"}
    assert out["renderCallCount"] == 4


def test_chart_renderer_locks_price_series_and_preserves_selected_indicators():
    levels_src = CHART_LEVELS_JS.read_text(encoding="utf-8")
    renderer_src = CHART_RENDERER_JS.read_text(encoding="utf-8")
    harness = f"""
const window = {{}};
const defaultLegendClicks = [];
let lastChartConfig = null;

function Chart(ctx, config) {{
    lastChartConfig = config;
    this.data = config.data;
    this.options = config.options;
    this.destroy = function() {{}};
}}
Chart.defaults = {{
    plugins: {{
        legend: {{
            onClick: function(e, legendItem, legend) {{
                defaultLegendClicks.push(legendItem.datasetIndex);
            }}
        }}
    }}
}};

const fakeCanvas = {{
    style: {{}},
    clientWidth: 640,
    getContext: () => ({{}})
}};
const fakeContainer = {{
    id: 'chart_NVDA_1',
    style: {{}},
    clientWidth: 660,
    getAttribute: () => null,
    closest: () => null
}};
const document = {{
    documentElement: {{ getAttribute: () => 'dark' }},
    getElementById: (id) => {{
        if (id === 'canvas_chart_NVDA_1') return fakeCanvas;
        if (id === 'chart_NVDA_1') return fakeContainer;
        return null;
    }}
}};

function readInitialChartData() {{ return null; }}
{levels_src}
const chartInstances = window.chartInstances || new Map();
window.chartInstances = chartInstances;
{renderer_src}

chartOverlayState.set('chart_NVDA_1', {{
    dates: ['2026-01-02', '2026-01-03', '2026-01-04'],
    prices: [100, 105, 110],
    volumes: [1000, 1200, 1500],
    period: '1d',
    levels: {{ support: 95, resistance: 115, sma50: 102 }},
    series: null,
    selectedIndicators: new Set(['support', 'sma50']),
    showLevels: true
}});

// Switch timeframe to 6mo and render
renderChart('chart_NVDA_1', ['2026-01-02', '2026-01-03', '2026-01-04'], [100, 105, 110], '6mo', 0, [1000, 1200, 1500]);

const datasets = lastChartConfig.data.datasets;
const legendOnClick = lastChartConfig.options.plugins.legend.onClick;
const fakeLegend = {{ chart: {{ data: {{ datasets }} }} }};

// Clicking Price (index 0) must be ignored
legendOnClick({{}}, {{ datasetIndex: 0 }}, fakeLegend);
// Clicking an overlay dataset (index 2) must delegate to Chart.defaults.plugins.legend.onClick
legendOnClick({{}}, {{ datasetIndex: 2 }}, fakeLegend);

const preserved = Array.from(chartOverlayState.get('chart_NVDA_1').selectedIndicators);

print(JSON.stringify({{
    priceIsSeries: Boolean(datasets[0] && datasets[0].isPriceSeries),
    datasetLabels: datasets.map(d => d.label),
    defaultLegendClicks,
    preserved
}}));
"""
    out = json.loads(_run_jsc(harness))
    assert out["priceIsSeries"] is True
    assert out["datasetLabels"][0] == "Price"
    assert out["datasetLabels"][1] == "Volume"
    assert len(out["datasetLabels"]) == 4  # Price, Volume, Support, SMA 50
    assert out["defaultLegendClicks"] == [2]  # Index 0 (Price) blocked; index 2 delegated
    assert set(out["preserved"]) == {"support", "sma50"}


def test_modified_js_files_parse_cleanly_in_jsc():
    if not JSC_PATH.exists():
        pytest.skip("JavaScriptCore (jsc) not available on this host")
    for js_path in (
        PROGRESSIVE_JS,
        CHAT_INTERFACE_JS,
        STOCK_MODAL_JS,
        PAPER_CHARTS_JS,
        CHART_LEVELS_JS,
        CHART_RENDERER_JS,
        ANALYSIS_CHARTS_JS,
    ):
        proc = subprocess.run(
            [str(JSC_PATH), "-e", f"new Function({json.dumps(js_path.read_text(encoding='utf-8'))});"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {js_path.name}: {proc.stderr}"

