/**
 * Chart Level Overlays — support/resistance & moving average datasets & Indicators dropdown.
 */

const chartOverlayState = window.chartOverlayState || new Map();
window.chartOverlayState = chartOverlayState;

const INTRADAY_PERIODS = new Set(['5m', '15m', '1h', '1d', '5d']);
const DAILY_PERIODS = new Set(['1mo', '3mo', '6mo', '1y']);

const INDICATOR_LEVEL_KEYS = ['resistance', 'support', 'invalidation'];
const INDICATOR_MA_KEYS = ['sma5', 'sma14', 'sma20', 'sma50', 'sma200'];
const ALL_INDICATOR_KEYS = new Set([...INDICATOR_LEVEL_KEYS, ...INDICATOR_MA_KEYS]);

const INDICATOR_META = {
    resistance: { label: 'Resistance', dark: '#f87171', light: '#dc2626', group: 'levels' },
    support: { label: 'Support', dark: '#34d399', light: '#059669', group: 'levels' },
    invalidation: { label: 'Invalidation', dark: '#fb923c', light: '#d97706', group: 'levels' },
    sma5: { label: 'SMA 5', intradayHint: 'MA 5', dark: '#facc15', light: '#ca8a04', group: 'ma' },
    sma14: { label: 'SMA 14', intradayHint: 'MA 14', dark: '#f472b6', light: '#db2777', group: 'ma' },
    sma20: { label: 'SMA 20', intradayHint: 'MA 20', dark: '#22d3ee', light: '#0891b2', group: 'ma' },
    sma50: { label: 'SMA 50', intradayHint: 'Daily', dark: '#a3e635', light: '#65a30d', group: 'ma' },
    sma200: { label: 'SMA 200', intradayHint: 'Daily', dark: '#a78bfa', light: '#7c3aed', group: 'ma' }
};

function normalizeSelectedIndicators(raw) {
    const out = new Set();
    if (!raw) return out;
    if (raw instanceof Set || Array.isArray(raw)) {
        raw.forEach(key => {
            if (ALL_INDICATOR_KEYS.has(key)) out.add(key);
        });
    }
    return out;
}

function isDarkThemeActive() {
    if (typeof document === 'undefined' || !document.documentElement || typeof document.documentElement.getAttribute !== 'function') {
        return true;
    }
    return document.documentElement.getAttribute('data-theme') !== 'light';
}

function sanitizeChartLevels(rawLevels) {
    if (!rawLevels || typeof rawLevels !== 'object' || Array.isArray(rawLevels)) {
        return null;
    }
    const allowedKeys = ['support', 'resistance', 'invalidation', 'sma50', 'sma200'];
    const cleaned = {};
    let count = 0;
    allowedKeys.forEach(key => {
        const raw = rawLevels[key];
        if (raw === null || raw === undefined || typeof raw === 'boolean') return;
        const num = Number(raw);
        if (Number.isFinite(num) && num > 0) {
            cleaned[key] = num;
            count += 1;
        }
    });
    return count > 0 ? cleaned : null;
}

function sanitizeMovingAverageArray(rawSeries, targetLength) {
    if (!Array.isArray(rawSeries) || targetLength <= 0 || rawSeries.length !== targetLength) {
        return null;
    }
    const out = new Array(targetLength).fill(null);
    let finiteCount = 0;
    for (let i = 0; i < targetLength; i++) {
        const raw = rawSeries[i];
        if (raw === null || raw === undefined || raw === '' || typeof raw === 'boolean') continue;
        const num = Number(raw);
        if (Number.isFinite(num) && num > 0) {
            out[i] = num;
            finiteCount += 1;
        }
    }
    return finiteCount >= 2 ? out : null;
}

function computeRollingSma(prices, windowSize) {
    if (!Array.isArray(prices) || !Number.isInteger(windowSize) || windowSize < 2 || prices.length < windowSize) {
        return null;
    }
    const out = new Array(prices.length).fill(null);
    let finiteCount = 0;
    for (let i = windowSize - 1; i < prices.length; i++) {
        let sum = 0;
        let valid = true;
        for (let j = i - windowSize + 1; j <= i; j++) {
            const p = Number(prices[j]);
            if (prices[j] == null || !Number.isFinite(p) || p <= 0) {
                valid = false;
                break;
            }
            sum += p;
        }
        if (valid) {
            out[i] = Number((sum / windowSize).toFixed(4));
            finiteCount += 1;
        }
    }
    return finiteCount >= 2 ? out : null;
}

function getLatestFiniteValue(arr) {
    if (!Array.isArray(arr)) return null;
    for (let i = arr.length - 1; i >= 0; i--) {
        const v = arr[i];
        if (typeof v === 'number' && Number.isFinite(v) && v > 0) {
            return v;
        }
    }
    return null;
}

function getAvailableIndicatorKeys(levels) {
    const keys = [];
    const safeLevels = (levels && typeof levels === 'object' && !Array.isArray(levels)) ? levels : {};
    INDICATOR_LEVEL_KEYS.forEach(key => {
        const val = safeLevels[key];
        if (typeof val === 'number' && Number.isFinite(val) && val > 0) {
            keys.push(key);
        }
    });
    INDICATOR_MA_KEYS.forEach(key => keys.push(key));
    return keys;
}

function closeAllIndicatorDropdowns(exceptChartId = null) {
    if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return;
    document.querySelectorAll('.indicators-dropdown-menu.open').forEach(menu => {
        const menuChartId = menu.getAttribute('data-chart-id');
        if (exceptChartId && menuChartId === exceptChartId) return;
        menu.classList.remove('open');
        menu.hidden = true;
        const wrap = menu.closest ? menu.closest('.indicators-dropdown-wrap') : menu.parentNode;
        const trigger = wrap && typeof wrap.querySelector === 'function'
            ? wrap.querySelector('.levels-toggle-btn')
            : null;
        if (trigger) {
            trigger.setAttribute('aria-expanded', 'false');
        }
    });
}

function bindGlobalIndicatorDropdownListeners() {
    if (window._indicatorsDropdownGlobalsBound) return;
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') return;
    window._indicatorsDropdownGlobalsBound = true;

    document.addEventListener('click', (e) => {
        const target = e && e.target;
        if (target && typeof target.closest === 'function' && target.closest('.indicators-dropdown-wrap')) {
            return;
        }
        closeAllIndicatorDropdowns();
    });

    document.addEventListener('keydown', (e) => {
        if (e && e.key === 'Escape') {
            closeAllIndicatorDropdowns();
        }
    });
}

function updateIndicatorsButtonState(btn, selectedIndicators) {
    if (!btn) return;
    const count = selectedIndicators instanceof Set ? selectedIndicators.size : 0;
    const isOn = count > 0;
    btn.textContent = isOn ? `Indicators (${count}) ▾` : 'Indicators ▾';
    btn.setAttribute('aria-pressed', isOn ? 'true' : 'false');
    btn.setAttribute('aria-haspopup', 'true');
    if (!btn.hasAttribute || !btn.hasAttribute('aria-expanded')) {
        btn.setAttribute('aria-expanded', 'false');
    }
    if (btn.classList) {
        btn.classList.toggle('active', isOn);
    }
}

function syncMenuCheckboxes(menu, selectedIndicators) {
    if (!menu || typeof menu.querySelectorAll !== 'function') return;
    const selected = selectedIndicators instanceof Set ? selectedIndicators : new Set();
    menu.querySelectorAll('input[type="checkbox"][data-indicator-key]').forEach(cb => {
        const key = cb.getAttribute('data-indicator-key');
        cb.checked = selected.has(key);
    });
}

function ensureChartOverlayEntry(chartId, chartDiv = null) {
    let entry = chartOverlayState.get(chartId);
    const div = chartDiv || (typeof document !== 'undefined' && typeof document.getElementById === 'function'
        ? document.getElementById(chartId)
        : null);
    if (!entry && div && typeof readInitialChartData === 'function') {
        const initial = readInitialChartData(div);
        if (initial) {
            entry = {
                dates: initial.dates,
                prices: initial.prices,
                volumes: Array.isArray(initial.volumes) ? initial.volumes : [],
                period: initial.period || '1d',
                levels: initial.levels || null,
                series: initial.series || null,
                selectedIndicators: new Set(),
                showLevels: false
            };
            chartOverlayState.set(chartId, entry);
        }
    }
    if (entry && !(entry.selectedIndicators instanceof Set)) {
        entry.selectedIndicators = normalizeSelectedIndicators(entry.selectedIndicators);
        entry.showLevels = entry.selectedIndicators.size > 0;
    }
    return entry || null;
}

function rerenderChartForIndicators(chartId, entry, chartDiv = null) {
    if (!entry) return;
    const div = chartDiv || (typeof document !== 'undefined' && typeof document.getElementById === 'function'
        ? document.getElementById(chartId)
        : null);
    const section = div && div.closest ? div.closest('.chart-section') : null;
    const btn = section && typeof section.querySelector === 'function'
        ? section.querySelector(`.levels-toggle-btn[data-chart-id="${chartId}"]`)
        : null;
    const menu = section && typeof section.querySelector === 'function'
        ? section.querySelector(`.indicators-dropdown-menu[data-chart-id="${chartId}"]`)
        : null;

    entry.showLevels = entry.selectedIndicators.size > 0;
    updateIndicatorsButtonState(btn, entry.selectedIndicators);
    syncMenuCheckboxes(menu, entry.selectedIndicators);

    if (
        typeof renderChart === 'function'
        && Array.isArray(entry.dates)
        && Array.isArray(entry.prices)
        && entry.dates.length > 0
    ) {
        renderChart(chartId, entry.dates, entry.prices, entry.period || '1d', 0, entry.volumes || []);
    }
}

function setChartIndicatorSelected(chartId, key, isSelected) {
    if (!chartId || !ALL_INDICATOR_KEYS.has(key)) return null;
    const entry = ensureChartOverlayEntry(chartId);
    if (!entry) return null;
    if (isSelected) {
        entry.selectedIndicators.add(key);
    } else {
        entry.selectedIndicators.delete(key);
    }
    rerenderChartForIndicators(chartId, entry);
    return entry.selectedIndicators;
}

function selectAllChartIndicators(chartId) {
    if (!chartId) return null;
    const entry = ensureChartOverlayEntry(chartId);
    if (!entry) return null;
    const available = getAvailableIndicatorKeys(entry.levels);
    entry.selectedIndicators = new Set(available);
    rerenderChartForIndicators(chartId, entry);
    return entry.selectedIndicators;
}

function clearChartIndicators(chartId) {
    if (!chartId) return null;
    const entry = ensureChartOverlayEntry(chartId);
    if (!entry) return null;
    entry.selectedIndicators = new Set();
    rerenderChartForIndicators(chartId, entry);
    return entry.selectedIndicators;
}

function renderIndicatorsMenuContents(menu, chartId, levels, period, selectedIndicators) {
    if (!menu) return;
    const isDark = isDarkThemeActive();
    const safeLevels = (levels && typeof levels === 'object' && !Array.isArray(levels)) ? levels : {};
    const selected = selectedIndicators instanceof Set ? selectedIndicators : new Set();
    const isIntraday = INTRADAY_PERIODS.has(String(period || '1d').toLowerCase());

    const presentLevels = INDICATOR_LEVEL_KEYS.filter(key => {
        const val = safeLevels[key];
        return typeof val === 'number' && Number.isFinite(val) && val > 0;
    });

    let levelsHtml = '';
    if (presentLevels.length > 0) {
        const rows = presentLevels.map(key => {
            const meta = INDICATOR_META[key];
            const color = isDark ? meta.dark : meta.light;
            const val = safeLevels[key];
            const checkedAttr = selected.has(key) ? ' checked' : '';
            return (
                '<label class="indicators-option">'
                + `<input type="checkbox" value="${key}" data-indicator-key="${key}"${checkedAttr}>`
                + `<span class="indicators-swatch" style="background:${color};" aria-hidden="true"></span>`
                + `<span class="indicators-option-name">${meta.label}</span>`
                + `<span class="indicators-option-meta">$${val.toFixed(2)}</span>`
                + '</label>'
            );
        }).join('');
        levelsHtml = (
            '<div class="indicators-group">'
            + '<div class="indicators-group-label">Levels</div>'
            + rows
            + '</div>'
        );
    }

    const maRows = INDICATOR_MA_KEYS.map(key => {
        const meta = INDICATOR_META[key];
        const color = isDark ? meta.dark : meta.light;
        const checkedAttr = selected.has(key) ? ' checked' : '';
        let hint = '';
        if (isIntraday) {
            if (key === 'sma50' || key === 'sma200') {
                const scalarVal = safeLevels[key];
                hint = (typeof scalarVal === 'number' && Number.isFinite(scalarVal) && scalarVal > 0)
                    ? `Daily · $${scalarVal.toFixed(2)}`
                    : 'Daily';
            } else {
                hint = meta.intradayHint || '';
            }
        }
        const metaHtml = hint ? `<span class="indicators-option-meta">${hint}</span>` : '';
        return (
            '<label class="indicators-option">'
            + `<input type="checkbox" value="${key}" data-indicator-key="${key}"${checkedAttr}>`
            + `<span class="indicators-swatch" style="background:${color};" aria-hidden="true"></span>`
            + `<span class="indicators-option-name">${meta.label}</span>`
            + metaHtml
            + '</label>'
        );
    }).join('');

    const maHtml = (
        '<div class="indicators-group">'
        + '<div class="indicators-group-label">Moving Averages</div>'
        + maRows
        + '</div>'
    );

    menu.innerHTML = (
        '<div class="indicators-menu-header">'
        + '<span class="indicators-menu-title">Indicators</span>'
        + '<div class="indicators-menu-actions">'
        + `<button type="button" class="indicators-action-btn" data-indicators-action="all" data-chart-id="${chartId}">All</button>`
        + `<button type="button" class="indicators-action-btn" data-indicators-action="clear" data-chart-id="${chartId}">Clear</button>`
        + '</div>'
        + '</div>'
        + levelsHtml
        + maHtml
    );
}

function bindIndicatorsMenuEvents(menu, chartId) {
    if (!menu || (menu.dataset && menu.dataset.bound === '1')) return;
    if (menu.dataset) menu.dataset.bound = '1';

    menu.addEventListener('click', (e) => {
        if (e && typeof e.stopPropagation === 'function') {
            e.stopPropagation();
        }
        const target = e && e.target;
        if (!target || typeof target.closest !== 'function') return;
        const actionBtn = target.closest('[data-indicators-action]');
        if (actionBtn && menu.contains(actionBtn)) {
            const action = actionBtn.getAttribute('data-indicators-action');
            if (action === 'all') {
                selectAllChartIndicators(chartId);
            } else if (action === 'clear') {
                clearChartIndicators(chartId);
            }
        }
    });

    menu.addEventListener('change', (e) => {
        const target = e && e.target;
        if (!target || target.type !== 'checkbox') return;
        const key = target.getAttribute('data-indicator-key');
        if (!key) return;
        setChartIndicatorSelected(chartId, key, Boolean(target.checked));
    });
}

function ensureLevelsToggleButton(chartDiv, levels) {
    if (!chartDiv || !chartDiv.id) return null;
    const chartId = chartDiv.id;
    const section = chartDiv.closest ? chartDiv.closest('.chart-section') : null;
    const headerBar = section && typeof section.querySelector === 'function'
        ? section.querySelector('.chart-header-bar')
        : null;
    if (!headerBar || typeof headerBar.querySelector !== 'function') return null;

    bindGlobalIndicatorDropdownListeners();

    const stateEntry = chartOverlayState.get(chartId);
    const effectiveLevels = levels || (stateEntry && stateEntry.levels) || null;
    const selectedIndicators = (stateEntry && stateEntry.selectedIndicators instanceof Set)
        ? stateEntry.selectedIndicators
        : new Set();
    const period = (stateEntry && stateEntry.period)
        || (typeof chartDiv.getAttribute === 'function' ? chartDiv.getAttribute('data-default-period') : null)
        || '1d';

    let wrap = headerBar.querySelector(`.indicators-dropdown-wrap[data-chart-id="${chartId}"]`);
    let btn = headerBar.querySelector(`.levels-toggle-btn[data-chart-id="${chartId}"]`);

    if (!btn && typeof document !== 'undefined' && typeof document.createElement === 'function') {
        btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'levels-toggle-btn';
        btn.setAttribute('data-action', 'toggle-levels');
        btn.setAttribute('data-chart-id', chartId);
        btn.setAttribute('aria-pressed', 'false');
        btn.setAttribute('aria-haspopup', 'true');
        btn.setAttribute('aria-expanded', 'false');
        btn.title = 'Select chart indicators (levels & moving averages)';
        btn.textContent = 'Indicators ▾';
    }

    if (!btn) return null;

    if (!wrap && typeof document !== 'undefined' && typeof document.createElement === 'function') {
        wrap = document.createElement('div');
        wrap.className = 'indicators-dropdown-wrap';
        wrap.setAttribute('data-chart-id', chartId);

        if (btn.parentNode === headerBar) {
            headerBar.insertBefore(wrap, btn);
        } else {
            const hideBtn = headerBar.querySelector('.toggle-chart-btn');
            if (hideBtn && hideBtn.parentNode === headerBar) {
                headerBar.insertBefore(wrap, hideBtn);
            } else {
                headerBar.appendChild(wrap);
            }
        }
        wrap.appendChild(btn);
    } else if (wrap && btn.parentNode !== wrap) {
        wrap.insertBefore(btn, wrap.firstChild || null);
    }

    updateIndicatorsButtonState(btn, selectedIndicators);

    if (wrap && typeof document !== 'undefined' && typeof document.createElement === 'function') {
        let menu = wrap.querySelector(`.indicators-dropdown-menu[data-chart-id="${chartId}"]`);
        if (!menu) {
            menu = document.createElement('div');
            menu.className = 'indicators-dropdown-menu';
            menu.setAttribute('data-chart-id', chartId);
            menu.setAttribute('role', 'dialog');
            menu.setAttribute('aria-label', 'Chart indicators');
            menu.hidden = true;
            wrap.appendChild(menu);
        }
        renderIndicatorsMenuContents(menu, chartId, effectiveLevels, period, selectedIndicators);
        bindIndicatorsMenuEvents(menu, chartId);
    }

    return btn;
}

function buildLevelOverlayDatasets(dates, levels, isDark, options = {}) {
    if (!Array.isArray(dates) || dates.length === 0) return [];
    const safeLevels = (levels && typeof levels === 'object' && !Array.isArray(levels)) ? levels : {};
    const opts = (options && typeof options === 'object') ? options : {};
    const period = String(opts.period || '').toLowerCase();
    const prices = Array.isArray(opts.prices) ? opts.prices : null;
    const smaSeries = (opts.smaSeries && typeof opts.smaSeries === 'object') ? opts.smaSeries : null;
    const isIntraday = INTRADAY_PERIODS.has(period);
    const isDaily = DAILY_PERIODS.has(period);

    const hasSelectionFilter = opts.selectedIndicators !== undefined;
    const selectedSet = hasSelectionFilter
        ? normalizeSelectedIndicators(opts.selectedIndicators)
        : null;
    const isSelected = (key) => selectedSet === null || selectedSet.has(key);

    const staticSpecs = [
        {
            key: 'resistance',
            label: 'Resistance',
            color: isDark ? '#f87171' : '#dc2626',
            dash: [6, 4],
            width: 1.5
        },
        {
            key: 'support',
            label: 'Support',
            color: isDark ? '#34d399' : '#059669',
            dash: [6, 4],
            width: 1.5
        },
        {
            key: 'invalidation',
            label: 'Invalidation',
            color: isDark ? '#fb923c' : '#d97706',
            dash: [3, 3],
            width: 1.4
        }
    ];

    const datasets = [];
    staticSpecs.forEach(spec => {
        if (!isSelected(spec.key)) return;
        const val = safeLevels[spec.key];
        if (typeof val !== 'number' || !Number.isFinite(val) || val <= 0) return;
        datasets.push({
            label: `${spec.label} ($${val.toFixed(2)})`,
            data: dates.map(() => val),
            borderColor: spec.color,
            backgroundColor: 'transparent',
            borderWidth: spec.width,
            borderDash: spec.dash,
            fill: false,
            tension: 0,
            pointRadius: 0,
            pointHoverRadius: 0,
            pointHitRadius: 0,
            isLevelOverlay: true,
            indicatorKey: spec.key,
            levelName: spec.label
        });
    });

    // Intraday rolling moving averages (MA 5, MA 14, MA 20)
    if (isIntraday && prices && prices.length === dates.length) {
        const intradaySpecs = [
            { key: 'sma5', windowSize: 5, color: isDark ? '#facc15' : '#ca8a04', width: 1.3 },
            { key: 'sma14', windowSize: 14, color: isDark ? '#f472b6' : '#db2777', width: 1.35 },
            { key: 'sma20', windowSize: 20, color: isDark ? '#22d3ee' : '#0891b2', width: 1.5 }
        ];
        intradaySpecs.forEach(spec => {
            if (!isSelected(spec.key)) return;
            if (prices.length < spec.windowSize) return;
            const intradayMa = computeRollingSma(prices, spec.windowSize);
            const latestMa = getLatestFiniteValue(intradayMa);
            if (intradayMa && latestMa !== null) {
                const maLabel = `MA ${spec.windowSize}`;
                datasets.push({
                    label: `${maLabel} ($${latestMa.toFixed(2)})`,
                    data: intradayMa,
                    borderColor: spec.color,
                    backgroundColor: 'transparent',
                    borderWidth: spec.width,
                    borderDash: [],
                    fill: false,
                    tension: 0.25,
                    spanGaps: true,
                    pointRadius: 0,
                    pointHoverRadius: 0,
                    pointHitRadius: 0,
                    isLevelOverlay: true,
                    isMovingAverage: true,
                    indicatorKey: spec.key,
                    levelName: maLabel
                });
            }
        });
    }

    const smaSpecs = [
        {
            key: 'sma5',
            label: 'SMA 5',
            windowSize: 5,
            color: isDark ? '#facc15' : '#ca8a04',
            dash: [],
            width: 1.3
        },
        {
            key: 'sma14',
            label: 'SMA 14',
            windowSize: 14,
            color: isDark ? '#f472b6' : '#db2777',
            dash: [],
            width: 1.35
        },
        {
            key: 'sma20',
            label: 'SMA 20',
            windowSize: 20,
            color: isDark ? '#22d3ee' : '#0891b2',
            dash: [],
            width: 1.45
        },
        {
            key: 'sma50',
            label: 'SMA 50',
            windowSize: 50,
            color: isDark ? '#a3e635' : '#65a30d',
            dash: [5, 3],
            width: 1.4
        },
        {
            key: 'sma200',
            label: 'SMA 200',
            windowSize: 200,
            color: isDark ? '#a78bfa' : '#7c3aed',
            dash: [8, 4],
            width: 1.4
        }
    ];

    smaSpecs.forEach(spec => {
        if (!isSelected(spec.key)) return;
        if (!isIntraday) {
            const providedSeries = smaSeries
                ? sanitizeMovingAverageArray(smaSeries[spec.key], dates.length)
                : null;
            const computedSeries = (!providedSeries && isDaily && prices && prices.length === dates.length)
                ? computeRollingSma(prices, spec.windowSize)
                : null;
            const activeSeries = providedSeries || computedSeries;
            const latestVal = getLatestFiniteValue(activeSeries);
            if (activeSeries && latestVal !== null) {
                datasets.push({
                    label: `${spec.label} ($${latestVal.toFixed(2)})`,
                    data: activeSeries,
                    borderColor: spec.color,
                    backgroundColor: 'transparent',
                    borderWidth: 1.6,
                    borderDash: [],
                    fill: false,
                    tension: 0.25,
                    spanGaps: true,
                    pointRadius: 0,
                    pointHoverRadius: 0,
                    pointHitRadius: 0,
                    isLevelOverlay: true,
                    isMovingAverage: true,
                    indicatorKey: spec.key,
                    levelName: spec.label
                });
                return;
            }
        }

        const scalarVal = safeLevels[spec.key];
        if (typeof scalarVal !== 'number' || !Number.isFinite(scalarVal) || scalarVal <= 0) return;
        const levelLabel = isIntraday
            ? `${spec.label} (Daily $${scalarVal.toFixed(2)})`
            : `${spec.label} ($${scalarVal.toFixed(2)})`;
        const levelName = isIntraday ? `${spec.label} (Daily)` : spec.label;
        datasets.push({
            label: levelLabel,
            data: dates.map(() => scalarVal),
            borderColor: spec.color,
            backgroundColor: 'transparent',
            borderWidth: spec.width,
            borderDash: spec.dash,
            fill: false,
            tension: 0,
            pointRadius: 0,
            pointHoverRadius: 0,
            pointHitRadius: 0,
            isLevelOverlay: true,
            indicatorKey: spec.key,
            levelName
        });
    });

    return datasets;
}

const PERIOD_LABELS = {
    '5m': '5m',
    '15m': '15m',
    '1h': '1h',
    '1d': '1D',
    '5d': '5D',
    '1mo': '1M',
    '3mo': '3M',
    '6mo': '6M',
    '1y': '1Y'
};

window.toggleChartLevels = function(chartId, triggeringBtn = null) {
    if (!chartId) return;
    const chartDiv = typeof document !== 'undefined' && typeof document.getElementById === 'function'
        ? document.getElementById(chartId)
        : null;
    const entry = ensureChartOverlayEntry(chartId, chartDiv);

    if (chartDiv) {
        ensureLevelsToggleButton(chartDiv, entry ? entry.levels : null);
    }

    const section = chartDiv && chartDiv.closest ? chartDiv.closest('.chart-section') : null;
    const btn = triggeringBtn
        || (section && typeof section.querySelector === 'function'
            ? section.querySelector(`.levels-toggle-btn[data-chart-id="${chartId}"]`)
            : null);
    const wrap = (btn && btn.closest ? btn.closest('.indicators-dropdown-wrap') : null)
        || (section && typeof section.querySelector === 'function'
            ? section.querySelector(`.indicators-dropdown-wrap[data-chart-id="${chartId}"]`)
            : null);
    const menu = wrap && typeof wrap.querySelector === 'function'
        ? wrap.querySelector(`.indicators-dropdown-menu[data-chart-id="${chartId}"]`)
        : null;

    if (!menu) return;

    const willOpen = Boolean(menu.hidden || !menu.classList.contains('open'));
    closeAllIndicatorDropdowns(willOpen ? chartId : null);

    menu.hidden = !willOpen;
    if (menu.classList) {
        menu.classList.toggle('open', willOpen);
    }
    if (btn) {
        btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    }
};
