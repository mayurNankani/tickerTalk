/**
 * Chart Level Overlays — support/resistance/SMA horizontal level datasets & toggle.
 */

const chartOverlayState = window.chartOverlayState || new Map();
window.chartOverlayState = chartOverlayState;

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

function ensureLevelsToggleButton(chartDiv, levels) {
    if (!chartDiv || !chartDiv.id || !levels) return null;
    const chartId = chartDiv.id;
    const section = chartDiv.closest ? chartDiv.closest('.chart-section') : null;
    const headerBar = section && typeof section.querySelector === 'function'
        ? section.querySelector('.chart-header-bar')
        : null;
    if (!headerBar || typeof headerBar.querySelector !== 'function') return null;

    let btn = headerBar.querySelector(`.levels-toggle-btn[data-chart-id="${chartId}"]`);
    if (!btn && typeof document.createElement === 'function') {
        btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'levels-toggle-btn';
        btn.setAttribute('data-action', 'toggle-levels');
        btn.setAttribute('data-chart-id', chartId);
        btn.setAttribute('aria-pressed', 'false');
        btn.title = 'Toggle technical reference levels (support, resistance, invalidation, moving averages)';
        btn.textContent = 'Levels';
        const hideBtn = headerBar.querySelector('.toggle-chart-btn');
        if (hideBtn && hideBtn.parentNode === headerBar) {
            headerBar.insertBefore(btn, hideBtn);
        } else {
            headerBar.appendChild(btn);
        }
    }
    if (btn) {
        const stateEntry = chartOverlayState.get(chartId);
        const isOn = Boolean(stateEntry && stateEntry.showLevels);
        btn.setAttribute('aria-pressed', isOn ? 'true' : 'false');
        if (btn.classList) btn.classList.toggle('active', isOn);
    }
    return btn;
}

function buildLevelOverlayDatasets(dates, levels, isDark) {
    if (!levels || !Array.isArray(dates) || dates.length === 0) return [];
    const specs = [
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
        },
        {
            key: 'sma50',
            label: 'SMA 50',
            color: isDark ? '#38bdf8' : '#0284c7',
            dash: [5, 3],
            width: 1.4
        },
        {
            key: 'sma200',
            label: 'SMA 200',
            color: isDark ? '#a78bfa' : '#7c3aed',
            dash: [8, 4],
            width: 1.4
        }
    ];

    const datasets = [];
    specs.forEach(spec => {
        const val = levels[spec.key];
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
            levelName: spec.label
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
    const chartDiv = document.getElementById(chartId);
    let entry = chartOverlayState.get(chartId);
    if (!entry && chartDiv) {
        const initial = readInitialChartData(chartDiv);
        if (initial) {
            entry = {
                dates: initial.dates,
                prices: initial.prices,
                volumes: Array.isArray(initial.volumes) ? initial.volumes : [],
                period: initial.period || '1d',
                levels: initial.levels,
                showLevels: false
            };
            chartOverlayState.set(chartId, entry);
        }
    }
    if (!entry || !entry.levels) return;

    entry.showLevels = !entry.showLevels;
    const btn = triggeringBtn
        || (chartDiv && chartDiv.closest && chartDiv.closest('.chart-section')
            && chartDiv.closest('.chart-section').querySelector(`.levels-toggle-btn[data-chart-id="${chartId}"]`));
    if (btn) {
        btn.setAttribute('aria-pressed', entry.showLevels ? 'true' : 'false');
        if (btn.classList) btn.classList.toggle('active', entry.showLevels);
    }

    if (Array.isArray(entry.dates) && Array.isArray(entry.prices) && entry.dates.length > 0) {
        renderChart(chartId, entry.dates, entry.prices, entry.period || '1d', 0, entry.volumes || []);
    }
};
