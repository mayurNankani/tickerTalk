"""Offline UI structure, CSS, and JavaScriptCore behavioral tests for TickerTradeLab (/paper-trading)."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parents[2]
INDEX_HTML_PATH = ROOT / "web" / "index.html"
STYLE_CSS_PATH = ROOT / "web" / "style.css"
STYLES_DIR = ROOT / "web" / "styles"
JS_DIR = ROOT / "web" / "js"
MAIN_JS_PATH = ROOT / "web" / "main.js"
COMPONENTS_JS_PATH = ROOT / "web" / "components.js"
PAPER_JS_PATHS = (
    JS_DIR / "paper-charts.js",
    JS_DIR / "paper-renderers.js",
    JS_DIR / "paper-dashboard.js",
)
JSC_PATH = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")

# All 75 preserved #paper* DOM IDs from the pre-redesign dashboard contract.
PRESERVED_PAPER_IDS: tuple[str, ...] = (
    "paperDashboard",
    "paperDashboardTitle",
    "paperEntryStatus",
    "paperVwapOverride",
    "paperMode",
    "paperAutomation",
    "paperError",
    "paperLoading",
    "paperContent",
    "paperCash",
    "paperEquity",
    "paperRealized",
    "paperUnrealized",
    "paperStartingCash",
    "paperGuardrailsTitle",
    "paperGuardrailStatus",
    "paperDataLossHaltStatus",
    "paperDataLossHalt",
    "paperDailyGuardrailTitle",
    "paperDailyStatus",
    "paperDailyLoss",
    "paperDailyBaseline",
    "paperWeeklyGuardrailTitle",
    "paperWeeklyStatus",
    "paperWeeklyLoss",
    "paperWeeklyBaseline",
    "paperCollector",
    "paperFeed",
    "paperProvider",
    "paperEntitlement",
    "paperLastBar",
    "paperLastTrade",
    "paperLastPaperTrade",
    "paperMarket",
    "paperGaps",
    "paperStale",
    "paperCycle",
    "paperNextCycle",
    "paperPhase",
    "paperDays",
    "paperTradingDays",
    "paperClosedTrades",
    "paperStrategyVersion",
    "paperLastEvaluation",
    "paperEvaluationWarning",
    "paperDataError",
    "paperCohortTitle",
    "paperCohortStatus",
    "paperCohortReturn",
    "paperCohortDrawdown",
    "paperCohortTrades",
    "paperCohortTurnover",
    "paperCohortAverageExposure",
    "paperCohortCurrentExposure",
    "paperCohortStart",
    "paperCohortEnd",
    "paperCohortModified",
    "paperCohortModifiedReason",
    "paperCashComparator",
    "paperEqualWeightComparator",
    "paperEqualWeightCoverage",
    "paperCohortCaution",
    "paperWatchCount",
    "paperWatchForm",
    "paperSymbol",
    "paperSymbolOptions",
    "paperAddSymbol",
    "paperWatchMessage",
    "paperUniverseHelp",
    "paperWatchlist",
    "paperPositions",
    "paperSignals",
    "paperNotChecked",
    "paperTrades",
    "paperUpdated",
)

FROZEN_COHORT_METRIC_IDS: tuple[str, ...] = (
    "paperCohortReturn",
    "paperCohortDrawdown",
    "paperCohortTrades",
    "paperCohortTurnover",
    "paperCohortAverageExposure",
    "paperCohortCurrentExposure",
    "paperCohortStart",
    "paperCohortEnd",
    "paperCohortModified",
    "paperCohortModifiedReason",
    "paperCashComparator",
    "paperEqualWeightComparator",
    "paperEqualWeightCoverage",
)

FEED_META_IDS: tuple[str, ...] = (
    "paperProvider",
    "paperEntitlement",
    "paperLastBar",
    "paperLastTrade",
    "paperLastPaperTrade",
)

VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


@dataclass
class _Node:
    tag: str
    attrs: Dict[str, Optional[str]] = field(default_factory=dict)
    parent: Optional["_Node"] = None
    children: List["_Node"] = field(default_factory=list)
    text_parts: List[str] = field(default_factory=list)
    order: int = 0

    @property
    def id(self) -> Optional[str]:
        return self.attrs.get("id")

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return {token for token in raw.split() if token}

    def full_text(self) -> str:
        parts = list(self.text_parts)
        for child in self.children:
            parts.append(child.full_text())
        return " ".join("".join(parts).split())

    def iter_descendants(self):
        for child in self.children:
            yield child
            yield from child.iter_descendants()

    def iter_self_and_descendants(self):
        yield self
        yield from self.iter_descendants()

    def find_by_id(self, element_id: str) -> Optional["_Node"]:
        for node in self.iter_self_and_descendants():
            if node.id == element_id:
                return node
        return None

    def find_all_by_class(self, class_name: str) -> List["_Node"]:
        return [node for node in self.iter_self_and_descendants() if class_name in node.classes]

    def has_ancestor_tag(self, tag_name: str) -> bool:
        cur = self.parent
        while cur is not None:
            if cur.tag == tag_name:
                return True
            cur = cur.parent
        return False


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="__root__", order=0)
        self._stack: List[_Node] = [self.root]
        self._counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._counter += 1
        node = _Node(tag=tag.lower(), attrs=dict(attrs), parent=self._stack[-1], order=self._counter)
        self._stack[-1].children.append(node)
        if node.tag not in VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._counter += 1
        node = _Node(tag=tag.lower(), attrs=dict(attrs), parent=self._stack[-1], order=self._counter)
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        target = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == target:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._stack:
            self._stack[-1].text_parts.append(data)


def _parse_paper_dashboard() -> _Node:
    parser = _DomBuilder()
    parser.feed(INDEX_HTML_PATH.read_text(encoding="utf-8"))
    dashboard = parser.root.find_by_id("paperDashboard")
    assert dashboard is not None, "#paperDashboard section missing from web/index.html"
    return dashboard


def _load_paper_js_bundle() -> str:
    return "\n\n".join(path.read_text(encoding="utf-8") for path in PAPER_JS_PATHS)


def _run_jsc_script(script: str) -> dict:
    proc = subprocess.run(
        [str(JSC_PATH), "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (
        f"jsc failed (exit {proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert lines, f"Expected JSON result line from jsc, got empty stdout (stderr: {proc.stderr})"
    return json.loads(lines[-1])


# ===================================================================
# HTML Structure & Contract Tests
# ===================================================================


def test_all_75_preserved_paper_ids_present_with_zero_duplicates():
    dashboard = _parse_paper_dashboard()
    all_ids = [node.id for node in dashboard.iter_self_and_descendants() if node.id is not None]

    # Zero duplicate IDs inside #paperDashboard
    duplicates = sorted({item for item in all_ids if all_ids.count(item) > 1})
    assert duplicates == [], f"Duplicate IDs inside #paperDashboard: {duplicates}"

    # All 75 preserved IDs must be present
    assert len(PRESERVED_PAPER_IDS) == 75
    present_ids = set(all_ids)
    missing = [pid for pid in PRESERVED_PAPER_IDS if pid not in present_ids]
    assert missing == [], f"Missing preserved #paper* IDs: {missing}"


def test_paper_dashboard_cache_busters_in_index_html():
    index_html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert "/static/style.css?v=30" in index_html
    assert "/static/main.js?v=22" in index_html


def test_paper_dashboard_exact_section_order_and_contents():
    dashboard = _parse_paper_dashboard()

    # 1. Header
    title = dashboard.find_by_id("paperDashboardTitle")
    entry_status = dashboard.find_by_id("paperEntryStatus")
    vwap_override = dashboard.find_by_id("paperVwapOverride")
    automation = dashboard.find_by_id("paperAutomation")
    disclaimers = dashboard.find_all_by_class("paper-disclaimer")
    assert all(el is not None for el in (title, entry_status, vwap_override, automation))
    assert len(disclaimers) == 1, "Expected a single .paper-disclaimer in #paperDashboard"
    disclaimer = disclaimers[0]

    # 2. Account Summary Strip
    summary_grids = dashboard.find_all_by_class("paper-summary-grid")
    assert len(summary_grids) == 1
    summary_grid = summary_grids[0]
    summary_metrics = summary_grid.find_all_by_class("paper-metric")
    assert len(summary_metrics) == 5

    # 3. Entry Risk Guardrails
    guardrails_title = dashboard.find_by_id("paperGuardrailsTitle")
    data_loss_halt = dashboard.find_by_id("paperDataLossHalt")
    guardrail_caveats = dashboard.find_all_by_class("paper-guardrail-caveat")
    assert guardrails_title is not None
    assert data_loss_halt is not None
    assert len(guardrail_caveats) == 1
    guardrail_caveat = guardrail_caveats[0]

    # 4. Data & Collector Health
    feed_health_sections = dashboard.find_all_by_class("paper-feed-health")
    assert len(feed_health_sections) == 1
    feed_health = feed_health_sections[0]
    data_error = feed_health.find_by_id("paperDataError")
    feed_meta_details = feed_health.find_by_id("paperFeedMetaDetails")
    assert data_error is not None
    assert not data_error.has_ancestor_tag("details")
    assert feed_meta_details is not None and feed_meta_details.tag == "details"
    assert "open" in feed_meta_details.attrs
    for fid in FEED_META_IDS:
        assert feed_meta_details.find_by_id(fid) is not None, f"#{fid} missing inside #paperFeedMetaDetails"

    # 5. Open Positions
    positions = dashboard.find_by_id("paperPositions")
    assert positions is not None

    # 6. Shared Tabbed Card (Signals & Watchlist)
    tabbed_card = dashboard.find_by_id("paperSignalsWatchlistCard")
    assert tabbed_card is not None
    tablists = [n for n in tabbed_card.iter_descendants() if n.attrs.get("role") == "tablist"]
    assert len(tablists) == 1
    tab_signals = tabbed_card.find_by_id("paperTabSignals")
    tab_watchlist = tabbed_card.find_by_id("paperTabWatchlist")
    panel_signals = tabbed_card.find_by_id("paperPanelSignals")
    panel_watchlist = tabbed_card.find_by_id("paperPanelWatchlist")
    assert all(el is not None for el in (tab_signals, tab_watchlist, panel_signals, panel_watchlist))
    signal_headers = [n for n in panel_signals.iter_descendants() if n.tag == "th"]
    assert len(signal_headers) == 7, f"Expected 7 audit columns in Signals table, got {len(signal_headers)}"
    assert panel_signals.find_by_id("paperNotChecked") is not None
    assert panel_watchlist.find_by_id("paperWatchForm") is not None
    assert panel_watchlist.find_by_id("paperWatchlist") is not None

    # 7. Recent Paper Trades
    trades = dashboard.find_by_id("paperTrades")
    assert trades is not None

    # 8. Strategy Evaluation & Frozen Cohort
    cohort_title = dashboard.find_by_id("paperCohortTitle")
    cohort_status = dashboard.find_by_id("paperCohortStatus")
    eval_warning = dashboard.find_by_id("paperEvaluationWarning")
    cohort_caution = dashboard.find_by_id("paperCohortCaution")
    cohort_details = dashboard.find_by_id("paperCohortDetails")
    assert all(el is not None for el in (cohort_title, cohort_status, eval_warning, cohort_caution, cohort_details))
    assert cohort_details.tag == "details"
    assert "open" not in cohort_details.attrs
    for outside_el in (cohort_status, eval_warning, cohort_caution):
        assert not outside_el.has_ancestor_tag("details")
    for metric_id in FROZEN_COHORT_METRIC_IDS:
        assert cohort_details.find_by_id(metric_id) is not None, f"#{metric_id} missing inside #paperCohortDetails"

    # 9. Collapsed Methodology Footer
    methodology = dashboard.find_by_id("paperMethodologyDetails")
    assert methodology is not None and methodology.tag == "details"
    assert "open" not in methodology.attrs

    # 10. Updated Footer
    updated = dashboard.find_by_id("paperUpdated")
    assert updated is not None

    # Verify strict top-to-bottom section ordering
    ordered_landmarks = [
        ("header:title", title.order),
        ("header:entry_status", entry_status.order),
        ("header:vwap_override", vwap_override.order),
        ("header:automation", automation.order),
        ("header:disclaimer", disclaimer.order),
        ("summary_grid", summary_grid.order),
        ("guardrails:title", guardrails_title.order),
        ("guardrails:data_loss_halt", data_loss_halt.order),
        ("guardrails:caveat", guardrail_caveat.order),
        ("feed_health", feed_health.order),
        ("feed_health:data_error", data_error.order),
        ("feed_health:meta_details", feed_meta_details.order),
        ("positions", positions.order),
        ("tabbed_card", tabbed_card.order),
        ("trades", trades.order),
        ("cohort:title", cohort_title.order),
        ("cohort:status", cohort_status.order),
        ("cohort:eval_warning", eval_warning.order),
        ("cohort:caution", cohort_caution.order),
        ("cohort:details", cohort_details.order),
        ("methodology", methodology.order),
        ("updated", updated.order),
    ]
    orders = [pos for _, pos in ordered_landmarks]
    assert orders == sorted(orders) and len(set(orders)) == len(orders), (
        f"Dashboard sections are out of order: {ordered_landmarks}"
    )


def test_non_negotiable_warnings_are_not_nested_inside_details():
    dashboard = _parse_paper_dashboard()

    title = dashboard.find_by_id("paperDashboardTitle")
    assert title is not None
    assert "PAPER ONLY — NO BROKER CONNECTED" in title.full_text()
    assert not title.has_ancestor_tag("details")

    non_collapsible_ids = (
        "paperError",
        "paperDataError",
        "paperVwapOverride",
        "paperGuardrailStatus",
        "paperDataLossHaltStatus",
        "paperCohortCaution",
        "paperNotChecked",
    )
    for element_id in non_collapsible_ids:
        node = dashboard.find_by_id(element_id)
        assert node is not None, f"Missing required warning element #{element_id}"
        assert not node.has_ancestor_tag("details"), f"#{element_id} must not be nested inside <details>"

    caveats = dashboard.find_all_by_class("paper-guardrail-caveat")
    assert len(caveats) == 1
    assert not caveats[0].has_ancestor_tag("details"), ".paper-guardrail-caveat must not be nested inside <details>"


# ===================================================================
# CSS Layout & Component Style Tests
# ===================================================================


def test_paper_dashboard_css_grid_and_component_styles():
    style_css = "\n".join(
        (STYLES_DIR / name).read_text(encoding="utf-8")
        for name in ("paper-dashboard.css", "paper-tables.css")
    )

    desktop_grid = re.search(r"\.paper-summary-grid\s*\{[^}]*grid-template-columns:\s*repeat\(5,\s*minmax\(0,\s*1fr\)\)", style_css)
    assert desktop_grid is not None, ".paper-summary-grid must use repeat(5, minmax(0, 1fr)) on desktop"

    responsive_grid = re.search(
        r"@media\s*\(max-width:\s*\d+px\)\s*\{[^@]*\.paper-summary-grid\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)",
        style_css,
    )
    assert responsive_grid is not None, ".paper-summary-grid must collapse to repeat(2, minmax(0, 1fr)) in responsive @media"

    for selector in (
        ".paper-tablist",
        ".paper-chip",
        ".paper-flag-none",
        ".paper-flag-pill",
        ".paper-flag-pill.is-blocking",
        ".paper-flag-pill.is-caution",
        ".paper-pill-supported",
        ".paper-pill-legacy",
        ".paper-guardrail-control-status.is-warning",
    ):
        assert selector in style_css, f"Expected CSS rule for {selector} in web/style.css"


# ===================================================================
# JavaScript Syntax & Mocked Behavioral Tests (via JavaScriptCore)
# ===================================================================


@pytest.mark.skipif(not JSC_PATH.exists(), reason="JavaScriptCore jsc binary not available")
def test_main_js_syntax_valid_in_jsc():
    js_files = sorted(JS_DIR.rglob("*.js")) + [COMPONENTS_JS_PATH, MAIN_JS_PATH]
    assert js_files, "Expected modular JS files under web/js/"
    checks = "\n".join(f"new Function(read({json.dumps(str(path))}));" for path in js_files)
    script = f"{checks}\nprint(JSON.stringify({{ ok: true, count: {len(js_files)} }}));"
    result = _run_jsc_script(script)
    assert result == {"ok": True, "count": len(js_files)}


@pytest.mark.skipif(not JSC_PATH.exists(), reason="JavaScriptCore jsc binary not available")
def test_paper_dashboard_js_behaviors_in_mocked_dom():
    paper_iife = _load_paper_js_bundle()

    harness = r"""
    const ids = {};
    let focusedElement = null;

    function makeClassList(el) {
        return {
            add(...names) {
                const set = new Set((el._className || '').split(/\s+/).filter(Boolean));
                names.forEach(n => { if (n) set.add(n); });
                el._className = [...set].join(' ');
            },
            remove(...names) {
                const set = new Set((el._className || '').split(/\s+/).filter(Boolean));
                names.forEach(n => set.delete(n));
                el._className = [...set].join(' ');
            },
            toggle(name, force) {
                const set = new Set((el._className || '').split(/\s+/).filter(Boolean));
                const next = force === undefined ? !set.has(name) : Boolean(force);
                if (next) set.add(name); else set.delete(name);
                el._className = [...set].join(' ');
                return next;
            },
            contains(name) {
                return (el._className || '').split(/\s+/).filter(Boolean).includes(name);
            }
        };
    }

    function createElement(tag, id = null, attrs = {}) {
        const el = {
            tagName: String(tag).toUpperCase(),
            id: id || '',
            _className: attrs.class || '',
            attrs: { ...attrs },
            children: [],
            _textContent: '',
            hidden: Boolean(attrs.hidden),
            disabled: Boolean(attrs.disabled),
            value: attrs.value || '',
            type: attrs.type || '',
            title: '',
            colSpan: 1,
            tabIndex: attrs.tabIndex ?? 0,
            _open: Boolean(attrs.open),
            listeners: {},
            get className() { return this._className; },
            set className(v) { this._className = String(v || ''); },
            get textContent() {
                if (this.children.length === 0) return this._textContent;
                return this.children.map(c => c.textContent).join('');
            },
            set textContent(v) {
                this.children = [];
                this._textContent = v === null || v === undefined ? '' : String(v);
            },
            get open() { return this._open; },
            set open(v) {
                const next = Boolean(v);
                if (this._open !== next) {
                    this._open = next;
                    if (this.tagName === 'DETAILS') {
                        Promise.resolve().then(() => this.dispatchEvent({ type: 'toggle' }));
                    }
                }
            },
            appendChild(child) {
                this.children.push(child);
                return child;
            },
            replaceChildren(...nodes) {
                this.children = [...nodes];
                this._textContent = '';
            },
            setAttribute(name, value) {
                this.attrs[name] = String(value);
                if (name === 'class') this._className = String(value);
            },
            getAttribute(name) {
                if (name === 'class') return this._className;
                return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
            },
            addEventListener(type, fn) {
                if (!this.listeners[type]) this.listeners[type] = [];
                this.listeners[type].push(fn);
            },
            dispatchEvent(event) {
                const evt = {
                    type: event.type,
                    key: event.key,
                    defaultPrevented: false,
                    preventDefault() { this.defaultPrevented = true; }
                };
                (this.listeners[evt.type] || []).forEach(fn => fn(evt));
                return evt;
            },
            focus() { focusedElement = this; },
            querySelectorAll(selector) {
                const results = [];
                const attrMatch = selector.match(/^\[([a-zA-Z0-9_-]+)\]$/);
                const walk = node => {
                    for (const child of node.children) {
                        if (attrMatch && child.getAttribute(attrMatch[1]) !== null) {
                            results.push(child);
                        }
                        walk(child);
                    }
                };
                walk(this);
                return results;
            }
        };
        el.classList = makeClassList(el);
        if (id) ids[id] = el;
        return el;
    }

    const root = createElement('section', 'paperDashboard');
    const paperIds = [
        'paperMode', 'paperAutomation', 'paperEntryStatus', 'paperVwapOverride', 'paperError', 'paperLoading', 'paperContent',
        'paperCash', 'paperEquity', 'paperRealized', 'paperUnrealized', 'paperStartingCash',
        'paperCollector', 'paperFeed', 'paperProvider', 'paperEntitlement',
        'paperLastBar', 'paperLastTrade', 'paperLastPaperTrade', 'paperMarket', 'paperGaps', 'paperStale',
        'paperCycle', 'paperNextCycle', 'paperNotChecked',
        'paperPhase', 'paperDays', 'paperTradingDays', 'paperClosedTrades',
        'paperStrategyVersion', 'paperLastEvaluation', 'paperEvaluationWarning', 'paperDataError',
        'paperCohortStatus', 'paperCohortReturn', 'paperCohortDrawdown', 'paperCohortTrades',
        'paperCohortTurnover', 'paperCohortAverageExposure', 'paperCohortCurrentExposure',
        'paperCohortStart', 'paperCohortEnd', 'paperCohortModified',
        'paperCohortModifiedReason', 'paperCashComparator', 'paperEqualWeightComparator',
        'paperEqualWeightCoverage', 'paperCohortCaution', 'paperCohortDetailsSummary',
        'paperGuardrailStatus', 'paperDataLossHaltStatus', 'paperDataLossHalt', 'paperDailyStatus', 'paperDailyLoss', 'paperDailyBaseline',
        'paperWeeklyStatus', 'paperWeeklyLoss', 'paperWeeklyBaseline',
        'paperSignalsWatchlistCard', 'paperSignalsTabCount', 'paperWatchTabCount', 'paperWatchAnomalyPill',
        'paperPanelSignals', 'paperPanelWatchlist',
        'paperSignalsQualifyingCount', 'paperSignalsBlockedCount', 'paperSignalsAllCount',
        'paperSignalSearch', 'paperSignalsShowAll', 'paperWatchSearch',
        'paperWatchCount', 'paperWatchForm', 'paperSymbol', 'paperSymbolOptions', 'paperAddSymbol',
        'paperWatchMessage', 'paperWatchlist', 'paperPositions', 'paperSignals',
        'paperTrades', 'paperUpdated'
    ];
    paperIds.forEach(id => {
        const tag = id.includes('Search') || id === 'paperSymbol' ? 'input'
            : id.includes('ShowAll') || id === 'paperAutomation' || id === 'paperDataLossHalt' || id === 'paperAddSymbol' ? 'button'
            : id === 'paperWatchForm' ? 'form'
            : id === 'paperSignals' || id === 'paperWatchlist' || id === 'paperPositions' || id === 'paperTrades' ? 'tbody'
            : 'div';
        const attrs = {};
        if (id === 'paperPanelWatchlist' || id === 'paperDataError' || id === 'paperVwapOverride' || id === 'paperCohortCaution' || id === 'paperWatchAnomalyPill' || id === 'paperSignalsShowAll') {
            attrs.hidden = true;
        }
        root.appendChild(createElement(tag, id, attrs));
    });

    root.appendChild(createElement('details', 'paperFeedMetaDetails', { open: false }));
    root.appendChild(createElement('details', 'paperCohortDetails', { open: false }));
    root.appendChild(createElement('details', 'paperMethodologyDetails', { open: false }));
    root.appendChild(createElement('button', 'paperTabSignals', { 'data-paper-tab': 'signals', 'aria-selected': 'true' }));
    root.appendChild(createElement('button', 'paperTabWatchlist', { 'data-paper-tab': 'watchlist', 'aria-selected': 'false' }));

    const signalChips = {};
    ['top10', 'qualifying', 'blocked', 'all'].forEach(key => {
        const btn = createElement('button', null, {
            'data-signal-filter': key,
            'aria-pressed': key === 'top10' ? 'true' : 'false',
            class: key === 'top10' ? 'paper-chip is-active' : 'paper-chip'
        });
        signalChips[key] = btn;
        root.appendChild(btn);
    });

    const watchChips = {};
    ['all', 'active', 'inactive', 'legacy'].forEach(key => {
        const btn = createElement('button', null, {
            'data-watch-filter': key,
            'aria-pressed': key === 'all' ? 'true' : 'false',
            class: key === 'all' ? 'paper-chip is-active' : 'paper-chip'
        });
        watchChips[key] = btn;
        root.appendChild(btn);
    });

    const docListeners = {};
    const document = {
        hidden: false,
        body: { classList: { contains: name => name === 'paper-page' } },
        getElementById: id => ids[id] || null,
        createElement: tag => createElement(tag),
        addEventListener(type, fn) {
            if (!docListeners[type]) docListeners[type] = [];
            docListeners[type].push(fn);
        }
    };

    let pollCallback = null;
    let pollIntervalMs = null;
    const window = {
        setInterval(fn, ms) {
            pollCallback = fn;
            pollIntervalMs = ms;
            return 1;
        },
        clearInterval() {},
        confirm: () => true
    };

    // Build deterministic payloads
    const signals15 = [];
    for (let i = 1; i <= 15; i++) {
        const sym = i === 14 ? 'ZBRA' : `SYM${String(i).padStart(2, '0')}`;
        let flags = [];
        let qualifies = false;
        let label = 'Not qualifying';
        if (i === 1) {
            qualifies = true;
            label = 'Qualifies';
            flags = [];
        } else if (i === 2) {
            qualifies = true;
            label = 'Qualifies';
            flags = [{ severity: 'caution', message: 'Elevated intraday volatility' }];
        } else if (i === 3 || i === 12) {
            flags = [{ severity: 'blocking', message: 'Blocked: stale quote' }];
            label = 'Blocked';
        } else if (i === 14) {
            qualifies = true;
            label = 'Qualifies';
            flags = [];
        }
        signals15.push({
            rank: i,
            symbol: sym,
            score: (2.5 - i * 0.1).toFixed(2),
            qualifies,
            label,
            flags,
            why: `Reason ${i}`,
            bar_at: '2026-12-26T15:00:00Z'
        });
    }

    const watchlistItems = [
        { symbol: 'AAPL', active: true, last_price: 230.5, last_bar_at: '2026-12-26T15:00:00Z', source: 'alpaca', universe_status: 'in_universe' },
        { symbol: 'MSFT', active: true, last_price: 420.1, last_bar_at: '2026-12-26T15:00:00Z', source: 'alpaca', in_supported_universe: true },
        { symbol: 'OLDX', active: true, last_price: 19.25, last_bar_at: '2026-12-26T15:00:00Z', source: 'alpaca', outside_universe: true },
        { symbol: 'INAC', active: false, last_price: 55.0, last_bar_at: '2026-12-26T14:30:00Z', source: 'alpaca', universe_status: 'in_universe' }
    ];

    function makePayload(overrides = {}) {
        return {
            account: {
                mode: 'Paper mode',
                automation_enabled: true,
                cash: 950,
                equity: 1012.5,
                realized_pnl: 12.5,
                unrealized_pnl: 0,
                starting_cash: 1000,
                strategy_version: 'v3',
                ...(overrides.account || {})
            },
            data: {
                collector_running: true,
                connected: true,
                provider: 'alpaca',
                entitlement_note: 'IEX free feed',
                last_bar_at: '2026-12-26T15:00:00Z',
                last_trade_at: '2026-12-26T15:00:01Z',
                market_status: 'open',
                gap_count: 0,
                stale_symbols: [],
                error: null,
                vwap_disabled_today: false,
                data_loss_halt_enabled: true,
                ...(overrides.data || {})
            },
            cycle: {
                status_label: 'Completed',
                covered: 3,
                next_at: '2026-12-26T15:15:00Z'
            },
            evaluation: {
                phase: 'operational_shakeout',
                days_collected: 3,
                trading_days_collected: 2,
                closed_trades: 4,
                target_closed_trades: 100,
                last_persisted_evaluation_at: '2026-12-26T15:00:00Z',
                strategy_metrics: {
                    available: false,
                    phase: 'operational_shakeout',
                    ...(overrides.strategy_metrics || {})
                },
                ...(overrides.evaluation || {})
            },
            risk_guardrails: {
                entry_halted: false,
                daily: { entry_halted: false, baseline_equity: 1000, equity: 1012.5, loss_limit: 0.01 },
                weekly: { entry_halted: false, baseline_equity: 1000, equity: 1012.5, loss_limit: 0.02 }
            },
            watchlist: overrides.watchlist || watchlistItems,
            positions: [],
            signals: overrides.signals || signals15,
            trades: []
        };
    }

    const fetchQueue = [
        // Poll 1: Initial healthy operational shakeout
        makePayload(),
        // Poll 2: Cohort becomes available, feed has error + stale symbol, data_loss_halt disabled
        makePayload({
            data: {
                error: 'WebSocket reconnect timeout',
                stale_symbols: ['AAPL'],
                data_loss_halt_enabled: false
            },
            evaluation: { phase: 'frozen_evaluation' },
            strategy_metrics: {
                available: true,
                phase: 'frozen_evaluation',
                net_return: 0.032,
                max_drawdown: -18.5,
                max_drawdown_percent: -0.0185,
                closed_trades: 25,
                turnover: 4500,
                average_exposure: 320,
                current_exposure: 0,
                start_at: '2026-12-10T14:30:00Z',
                end_at: '2026-12-26T15:00:00Z',
                cohort_modified: false,
                cash_comparator: { return: 0.001 },
                equal_weight_comparator: { return: 0.02, covered_symbols: 50, universe_size: 50, coverage_complete: true }
            }
        }),
        // Poll 3: Same degraded/available payload after user manually closes disclosures and sets tab/filters/search
        makePayload({
            data: {
                error: 'WebSocket reconnect timeout',
                stale_symbols: ['AAPL'],
                data_loss_halt_enabled: false
            },
            evaluation: { phase: 'frozen_evaluation' },
            strategy_metrics: {
                available: true,
                phase: 'frozen_evaluation',
                net_return: 0.035,
                max_drawdown: -18.5,
                max_drawdown_percent: -0.0185,
                closed_trades: 26,
                turnover: 4600,
                average_exposure: 325,
                current_exposure: 0,
                start_at: '2026-12-10T14:30:00Z',
                end_at: '2026-12-26T15:00:00Z',
                cohort_modified: false,
                cash_comparator: { return: 0.001 },
                equal_weight_comparator: { return: 0.021, covered_symbols: 50, universe_size: 50, coverage_complete: true }
            }
        })
    ];
    let fetchCount = 0;
    function fetch(url) {
        const idx = Math.min(fetchCount, fetchQueue.length - 1);
        fetchCount += 1;
        const body = fetchQueue[idx];
        return Promise.resolve({
            ok: true,
            status: 200,
            json: () => Promise.resolve(body)
        });
    }

    async function flushMicrotasks() {
        for (let i = 0; i < 12; i++) {
            await Promise.resolve();
        }
    }

    function rowSymbols(tbody, symColIdx) {
        return tbody.children.map(tr => tr.children[symColIdx]?.textContent || '');
    }

    function assert(cond, msg) {
        if (!cond) throw new Error('ASSERTION FAILED: ' + msg);
    }

    // Execute the actual paper-trading IIFE from web/main.js
    __PAPER_IIFE__

    (async () => {
        await flushMicrotasks();

        // === Scenario 1: Initial shakeout payload ===
        assert(pollIntervalMs === 30000, 'Expected 30s polling interval');
        assert(ids.paperCohortDetails.open === false, 'Cohort details should be collapsed during shakeout');
        assert(ids.paperFeedMetaDetails.open === true, 'Feed meta details should be open by default');
        assert(ids.paperDataError.hidden === true, 'Data error should be hidden when healthy');
        assert(!ids.paperDataLossHaltStatus.classList.contains('is-warning'), 'Data-loss halt ON should not have .is-warning');
        assert(ids.paperTabSignals.getAttribute('aria-selected') === 'true', 'Signals tab should be active initially');
        assert(ids.paperPanelSignals.hidden === false, 'Signals panel should be visible initially');
        assert(ids.paperPanelWatchlist.hidden === true, 'Watchlist panel should be hidden initially');
        assert(ids.paperSignals.children.length === 10, `Top 10 should render 10 rows, got ${ids.paperSignals.children.length}`);
        assert(ids.paperSignalsShowAll.hidden === false, 'Show all button should be visible for 15 signals');
        assert(ids.paperSignalsShowAll.textContent === 'Show all 15', `Expected "Show all 15", got "${ids.paperSignalsShowAll.textContent}"`);

        // Verify clean vs caution vs blocking flag cells
        const row1FlagCell = ids.paperSignals.children[0].children[4];
        assert(row1FlagCell.children.length === 1, 'Clean row should render single .paper-flag-none span');
        assert(row1FlagCell.children[0].classList.contains('paper-flag-none'), 'Clean flag should have .paper-flag-none');
        assert(row1FlagCell.children[0].textContent === 'None', `Clean flag should render "None", got "${row1FlagCell.children[0].textContent}"`);
        assert(!row1FlagCell.textContent.includes('No flags from checks run'), 'Legacy verbose empty-flag copy must not render');

        const row2FlagPill = ids.paperSignals.children[1].children[4].children[0].children[0];
        assert(row2FlagPill.classList.contains('paper-flag-pill') && row2FlagPill.classList.contains('is-caution'), 'Caution flag should render .paper-flag-pill.is-caution');

        const row3FlagPill = ids.paperSignals.children[2].children[4].children[0].children[0];
        assert(row3FlagPill.classList.contains('paper-flag-pill') && row3FlagPill.classList.contains('is-blocking'), 'Blocking flag should render .paper-flag-pill.is-blocking');

        // === Scenario 2: Signal filter chips, live counts, symbol search across ranks, Show all ===
        assert(ids.paperSignalsTabCount.textContent === '15', 'Signals tab badge should be 15');
        assert(ids.paperSignalsQualifyingCount.textContent === '3', 'Qualifying chip count should be 3');
        assert(ids.paperSignalsBlockedCount.textContent === '2', 'Blocked chip count should be 2');
        assert(ids.paperSignalsAllCount.textContent === '15', 'All chip count should be 15');

        // Search for rank 14 symbol ('ZBRA') while Top 10 chip is active
        ids.paperSignalSearch.value = 'zbr';
        ids.paperSignalSearch.dispatchEvent({ type: 'input' });
        assert(ids.paperSignals.children.length === 1, 'Search while Top 10 active should find rank > 10 symbol');
        assert(rowSymbols(ids.paperSignals, 1)[0] === 'ZBRA', 'Search should match ZBRA at rank 14');
        assert(ids.paperSignalsShowAll.hidden === true, 'Show all button should hide while search query is active');

        // Clear search -> back to Top 10 with Show all 15
        ids.paperSignalSearch.value = '';
        ids.paperSignalSearch.dispatchEvent({ type: 'input' });
        assert(ids.paperSignals.children.length === 10, 'Clearing search should restore Top 10 slice');
        assert(ids.paperSignalsShowAll.hidden === false, 'Show all 15 should reappear after clearing search');

        // Filter Qualifying
        signalChips.qualifying.dispatchEvent({ type: 'click' });
        assert(signalChips.qualifying.getAttribute('aria-pressed') === 'true', 'Qualifying chip should be active');
        assert(ids.paperSignals.children.length === 3, 'Qualifying filter should show 3 rows');
        assert(ids.paperSignalsShowAll.hidden === true, 'Show all button should hide on Qualifying filter');

        // Filter Blocked
        signalChips.blocked.dispatchEvent({ type: 'click' });
        assert(ids.paperSignals.children.length === 2, 'Blocked filter should show 2 rows');
        assert(rowSymbols(ids.paperSignals, 1).join(',') === 'SYM03,SYM12', 'Blocked filter should match SYM03 and SYM12');

        // Return to Top 10 and click "Show all 15"
        signalChips.top10.dispatchEvent({ type: 'click' });
        assert(ids.paperSignals.children.length === 10 && ids.paperSignalsShowAll.hidden === false, 'Top 10 restored before Show all click');
        ids.paperSignalsShowAll.dispatchEvent({ type: 'click' });
        assert(signalChips.all.getAttribute('aria-pressed') === 'true', 'Clicking Show all 15 should switch filter chip to All');
        assert(ids.paperSignals.children.length === 15, 'Clicking Show all 15 should render all 15 rows');
        assert(ids.paperSignalsShowAll.hidden === true, 'Show all button should hide after switching to All');

        // === Scenario 3: Watchlist tab (click + ArrowRight/ArrowLeft), anomaly pill, Supported/Legacy pills, filters & search ===
        assert(ids.paperWatchTabCount.textContent === '3/30', `Expected 3/30 watchlist badge, got ${ids.paperWatchTabCount.textContent}`);
        assert(ids.paperWatchAnomalyPill.hidden === false, 'Anomaly pill should be visible when inactive/legacy items exist');
        assert(ids.paperWatchAnomalyPill.textContent === '1 inactive · 1 legacy', `Unexpected anomaly pill text: ${ids.paperWatchAnomalyPill.textContent}`);

        // Click Watchlist tab
        ids.paperTabWatchlist.dispatchEvent({ type: 'click' });
        assert(ids.paperTabWatchlist.getAttribute('aria-selected') === 'true', 'Watchlist tab should be selected on click');
        assert(ids.paperPanelWatchlist.hidden === false && ids.paperPanelSignals.hidden === true, 'Watchlist panel should be shown');

        // Keyboard ArrowLeft -> Signals + focus
        const leftEvt = ids.paperTabWatchlist.dispatchEvent({ type: 'keydown', key: 'ArrowLeft' });
        assert(leftEvt.defaultPrevented === true, 'ArrowLeft should call preventDefault');
        assert(ids.paperTabSignals.getAttribute('aria-selected') === 'true', 'ArrowLeft should switch to Signals tab');
        assert(focusedElement === ids.paperTabSignals, 'ArrowLeft should move focus to Signals tab');

        // Keyboard ArrowRight -> Watchlist + focus
        const rightEvt = ids.paperTabSignals.dispatchEvent({ type: 'keydown', key: 'ArrowRight' });
        assert(rightEvt.defaultPrevented === true, 'ArrowRight should call preventDefault');
        assert(ids.paperTabWatchlist.getAttribute('aria-selected') === 'true', 'ArrowRight should switch to Watchlist tab');
        assert(focusedElement === ids.paperTabWatchlist, 'ArrowRight should move focus to Watchlist tab');

        // Verify Supported vs Legacy pills on All watchlist view
        assert(ids.paperWatchlist.children.length === 4, 'Watchlist All should show 4 rows');
        const aaplPill = ids.paperWatchlist.children[0].children[4].children[0];
        const oldxPill = ids.paperWatchlist.children[2].children[4].children[0];
        assert(aaplPill.classList.contains('paper-pill-supported') && aaplPill.textContent === 'Supported', 'Supported row should render .paper-pill-supported "Supported"');
        assert(oldxPill.classList.contains('paper-pill-legacy') && oldxPill.textContent === 'Legacy', 'Legacy row should render .paper-pill-legacy "Legacy"');

        // Watchlist filter chips
        watchChips.active.dispatchEvent({ type: 'click' });
        assert(rowSymbols(ids.paperWatchlist, 0).join(',') === 'AAPL,MSFT,OLDX', 'Active watchlist filter mismatch');
        watchChips.inactive.dispatchEvent({ type: 'click' });
        assert(rowSymbols(ids.paperWatchlist, 0).join(',') === 'INAC', 'Inactive watchlist filter mismatch');
        watchChips.legacy.dispatchEvent({ type: 'click' });
        assert(rowSymbols(ids.paperWatchlist, 0).join(',') === 'OLDX', 'Legacy watchlist filter mismatch');
        watchChips.all.dispatchEvent({ type: 'click' });
        assert(ids.paperWatchlist.children.length === 4, 'All watchlist filter should restore 4 rows');

        // Watchlist symbol search
        ids.paperWatchSearch.value = 'msf';
        ids.paperWatchSearch.dispatchEvent({ type: 'input' });
        assert(rowSymbols(ids.paperWatchlist, 0).join(',') === 'MSFT', 'Watchlist symbol search mismatch');

        // === Scenario 4: Auto-expand on next 30s poll & data-loss-halt warning styling ===
        pollCallback();
        await flushMicrotasks();

        assert(ids.paperCohortDetails.open === true, 'Cohort details should auto-expand when strategy_metrics.available === true');
        assert(ids.paperFeedMetaDetails.open === true, 'Feed meta details should auto-expand on feed error / stale symbols');
        assert(ids.paperDataError.hidden === false, 'Data error banner should unhide when feed.error is present');
        assert(ids.paperDataError.textContent.includes('WebSocket reconnect timeout'), 'Data error text should include feed error');
        assert(ids.paperDataLossHaltStatus.classList.contains('is-warning'), 'Disabling data-loss halt should add .is-warning');

        // === Scenario 5: State preservation across 30-second polling ===
        // Set non-default filters/searches and manually close both disclosures
        signalChips.blocked.dispatchEvent({ type: 'click' });
        ids.paperSignalSearch.value = 'SYM12';
        ids.paperSignalSearch.dispatchEvent({ type: 'input' });
        watchChips.legacy.dispatchEvent({ type: 'click' });
        ids.paperWatchSearch.value = 'OLD';
        ids.paperWatchSearch.dispatchEvent({ type: 'input' });

        // User manually collapses both disclosures (no pendingDisclosureSync -> userToggled becomes true)
        ids.paperCohortDetails.open = false;
        ids.paperFeedMetaDetails.open = false;
        await flushMicrotasks();

        // Trigger another 30-second poll
        pollCallback();
        await flushMicrotasks();

        assert(ids.paperTabWatchlist.getAttribute('aria-selected') === 'true', 'Active Watchlist tab must survive poll');
        assert(ids.paperPanelWatchlist.hidden === false && ids.paperPanelSignals.hidden === true, 'Watchlist panel visibility must survive poll');
        assert(signalChips.blocked.getAttribute('aria-pressed') === 'true', 'Active signal filter chip must survive poll');
        assert(ids.paperSignalSearch.value === 'SYM12', 'Signal search value must survive poll');
        assert(rowSymbols(ids.paperSignals, 1).join(',') === 'SYM12', 'Filtered signal rows must survive poll');
        assert(watchChips.legacy.getAttribute('aria-pressed') === 'true', 'Active watchlist filter chip must survive poll');
        assert(ids.paperWatchSearch.value === 'OLD', 'Watchlist search value must survive poll');
        assert(rowSymbols(ids.paperWatchlist, 0).join(',') === 'OLDX', 'Filtered watchlist rows must survive poll');
        assert(ids.paperCohortDetails.open === false, 'Manual user close of #paperCohortDetails must survive poll');
        assert(ids.paperFeedMetaDetails.open === false, 'Manual user close of #paperFeedMetaDetails must survive poll');

        print(JSON.stringify({ ok: true, fetchCount }));
    })().catch(err => {
        print(JSON.stringify({
            ok: false,
            error: String(err),
            stack: err && err.stack ? String(err.stack) : ''
        }));
    });
    """

    script = harness.replace("__PAPER_IIFE__", paper_iife)
    result = _run_jsc_script(script)
    assert result.get("ok") is True, f"JS behavioral assertion failed: {result}"
    assert result == {"ok": True, "fetchCount": 3}
