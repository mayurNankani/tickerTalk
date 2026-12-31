/**
 * Analysis Card Price Charts — chart state, period switching, initial hydration, and toggle.
 */

const chartInstances = window.chartInstances || new Map();
window.chartInstances = chartInstances;

function updateChartDelta(chartId, prices, period) {
    const numericPrices = (Array.isArray(prices) ? prices : [])
        .map(p => Number(p))
        .filter(p => Number.isFinite(p));
    if (numericPrices.length < 2) return;

    const first = numericPrices[0];
    const last = numericPrices[numericPrices.length - 1];
    const diff = last - first;
    const pct = first !== 0 ? (diff / first) * 100 : 0;
    const isPositive = diff >= 0;
    const sign = isPositive ? '+' : '-';
    const absDiff = Math.abs(diff);
    const absPct = Math.abs(pct);
    const color = isPositive ? '#10b981' : '#ef4444';
    const periodLabel = PERIOD_LABELS[String(period || '').toLowerCase()] || String(period || '1M').toUpperCase();

    const deltaEl = document.getElementById('delta_' + chartId);
    if (!deltaEl) return;

    const periodEl = deltaEl.querySelector('.chart-delta-period');
    if (periodEl) {
        periodEl.textContent = `${periodLabel}:`;
    }
    const valueEl = deltaEl.querySelector('.chart-delta-value');
    if (valueEl) {
        valueEl.textContent = `${sign}${absPct.toFixed(2)}% (${sign}$${absDiff.toFixed(2)})`;
        valueEl.style.color = color;
    }
    const perfBar = deltaEl.closest ? deltaEl.closest('.perf-bar') : null;
    if (perfBar && perfBar.classList) {
        perfBar.classList.toggle('positive', isPositive);
        perfBar.classList.toggle('negative', !isPositive);
    }
}

function readInitialChartData(chartDiv) {
    if (!chartDiv) return null;
    let raw = typeof chartDiv.getAttribute === 'function'
        ? (chartDiv.getAttribute('data-initial-chart') || '').trim()
        : '';
    if (!raw && typeof chartDiv.querySelector === 'function') {
        const scriptEl = chartDiv.querySelector('script.chart-initial-data');
        raw = scriptEl ? (scriptEl.textContent || '').trim() : '';
    }
    if (!raw) return null;
    try {
        const parsed = JSON.parse(raw);
        if (!parsed || !Array.isArray(parsed.dates) || !Array.isArray(parsed.prices)) {
            return null;
        }
        const len = Math.min(parsed.dates.length, parsed.prices.length);
        if (len === 0) return null;
        const rawVols = Array.isArray(parsed.volumes) ? parsed.volumes : null;
        const safeDates = [];
        const safePrices = [];
        const safeVolumes = [];
        for (let i = 0; i < len; i++) {
            const d = parsed.dates[i];
            const p = Number(parsed.prices[i]);
            if (!Number.isFinite(p)) continue;
            safeDates.push(d == null ? '' : String(d));
            safePrices.push(p);
            if (rawVols) {
                const rv = i < rawVols.length ? rawVols[i] : null;
                const nv = rv == null || rv === '' ? NaN : Number(rv);
                safeVolumes.push(Number.isFinite(nv) && nv >= 0 ? nv : null);
            }
        }
        if (safeDates.length === 0) return null;
        const smaKeys = ['sma5', 'sma14', 'sma20', 'sma50', 'sma200'];
        let initialSeries = null;
        if (typeof sanitizeMovingAverageArray === 'function') {
            const collected = {};
            let hasAny = false;
            smaKeys.forEach(k => {
                const arr = sanitizeMovingAverageArray(parsed[k], safeDates.length);
                if (arr) {
                    collected[k] = arr;
                    hasAny = true;
                }
            });
            if (hasAny) initialSeries = collected;
        }
        return {
            period: parsed.period || chartDiv.getAttribute('data-default-period') || '1d',
            dates: safeDates,
            prices: safePrices,
            volumes: rawVols ? safeVolumes : [],
            levels: sanitizeChartLevels(parsed.levels),
            series: initialSeries
        };
    } catch (e) {
        return null;
    }
}

function mountChartContainer(chartDiv) {
    if (!chartDiv || !chartDiv.id) return;
    const chartId = chartDiv.id;
    if (chartInstances.has(chartId)) return;

    const initial = readInitialChartData(chartDiv);
    if (initial) {
        const prev = chartOverlayState.get(chartId) || {};
        const levels = initial.levels || prev.levels || null;
        const initialPeriod = initial.period || '1d';
        const initialVolumes = Array.isArray(initial.volumes) ? initial.volumes : [];
        const selectedIndicators = prev.selectedIndicators instanceof Set
            ? prev.selectedIndicators
            : (typeof normalizeSelectedIndicators === 'function'
                ? normalizeSelectedIndicators(prev.selectedIndicators)
                : new Set(Array.isArray(prev.selectedIndicators) ? prev.selectedIndicators : []));
        chartOverlayState.set(chartId, {
            dates: initial.dates,
            prices: initial.prices,
            volumes: initialVolumes,
            period: initialPeriod,
            levels,
            series: initial.series || null,
            selectedIndicators,
            showLevels: selectedIndicators.size > 0
        });
        ensureLevelsToggleButton(chartDiv, levels);
        renderChart(chartId, initial.dates, initial.prices, initialPeriod, 0, initialVolumes);
        return;
    }

    const ticker = chartDiv.getAttribute('data-ticker');
    const defaultPeriod = chartDiv.getAttribute('data-default-period') || '1d';
    if (!ticker) return;

    const scope = (chartDiv.closest && (chartDiv.closest('.chart-section') || chartDiv.closest('.stock-card'))) || chartDiv;
    const activeBtn = scope.querySelector(`.period-btn.active[data-chart-id="${chartId}"]`)
        || scope.querySelector(`.period-btn[data-chart-id="${chartId}"][data-period="${defaultPeriod}"]`)
        || chartDiv.querySelector('.period-btn.active')
        || chartDiv.querySelector(`.period-btn[data-period="${defaultPeriod}"]`);
    loadChartData(chartId, ticker, defaultPeriod, activeBtn);
}

window.toggleChart = async function(btn) {
    const chartId = btn.getAttribute('data-chart-id');
    const ticker = btn.getAttribute('data-ticker');
    const chartDiv = document.getElementById(chartId);
    const btnText = document.getElementById('btn_' + chartId);

    if (!chartDiv) return;

    const splitWrap = (chartDiv.closest && chartDiv.closest('.analysis-main-split')) || null;
    const isHidden = Boolean(chartDiv.hidden) || chartDiv.style.display === 'none';
    if (isHidden) {
        chartDiv.hidden = false;
        chartDiv.style.display = 'block';
        if (splitWrap && splitWrap.classList) splitWrap.classList.remove('chart-collapsed');
        btn.setAttribute('aria-expanded', 'true');
        if (btnText) btnText.textContent = 'Hide ▴';
        if (typeof window.scrollRevealIntoView === 'function') {
            window.scrollRevealIntoView(chartDiv, { delayMs: 60 });
        }
        if (!chartInstances.has(chartId)) {
            const initial = readInitialChartData(chartDiv);
            if (initial) {
                const prev = chartOverlayState.get(chartId) || {};
                const levels = initial.levels || prev.levels || null;
                const initialPeriod = initial.period || '1d';
                const initialVolumes = Array.isArray(initial.volumes) ? initial.volumes : [];
                const selectedIndicators = prev.selectedIndicators instanceof Set
                    ? prev.selectedIndicators
                    : (typeof normalizeSelectedIndicators === 'function'
                        ? normalizeSelectedIndicators(prev.selectedIndicators)
                        : new Set(Array.isArray(prev.selectedIndicators) ? prev.selectedIndicators : []));
                chartOverlayState.set(chartId, {
                    dates: initial.dates,
                    prices: initial.prices,
                    volumes: initialVolumes,
                    period: initialPeriod,
                    levels,
                    series: initial.series || null,
                    selectedIndicators,
                    showLevels: selectedIndicators.size > 0
                });
                ensureLevelsToggleButton(chartDiv, levels);
                renderChart(chartId, initial.dates, initial.prices, initialPeriod, 0, initialVolumes);
            } else {
                const scope = (chartDiv.closest && (chartDiv.closest('.chart-section') || chartDiv.closest('.stock-card'))) || chartDiv;
                const defaultBtn = scope.querySelector(`.period-btn.active[data-chart-id="${chartId}"]`)
                    || scope.querySelector(`.period-btn[data-chart-id="${chartId}"][data-period="1d"]`)
                    || chartDiv.querySelector('.period-btn.active')
                    || chartDiv.querySelector('.period-btn[data-period="1d"]');
                const period = (defaultBtn && defaultBtn.getAttribute('data-period')) || chartDiv.getAttribute('data-default-period') || '1d';
                await loadChartData(chartId, ticker, period, defaultBtn);
            }
        }
    } else {
        chartDiv.hidden = true;
        chartDiv.style.display = 'none';
        if (splitWrap && splitWrap.classList) splitWrap.classList.add('chart-collapsed');
        btn.setAttribute('aria-expanded', 'false');
        if (btnText) btnText.textContent = 'Show Chart ▾';
    }
};

window.changePeriod = async function(btn) {
    const period = btn.getAttribute('data-period');
    const ticker = btn.getAttribute('data-ticker');
    const chartId = btn.getAttribute('data-chart-id');
    await loadChartData(chartId, ticker, period, btn);
};

async function loadChartData(chartId, ticker, period, triggeringBtn = null) {
    try {
        const loading = document.getElementById('loading_' + chartId);
        const canvas = document.getElementById('canvas_' + chartId);
        if (loading) loading.style.display = 'flex';
        if (canvas) canvas.style.display = 'none';

        const resp = await fetch(`/api/price-history?ticker=${encodeURIComponent(ticker)}&period=${encodeURIComponent(period)}`);
        const data = await resp.json();

        if (data && data.dates && data.prices) {
            // sanitize arrays to avoid undefined labels/values
            const safeDates = data.dates.map(d => (d == null ? '' : String(d)));
            const safePrices = data.prices.map(p => (p == null ? null : Number(p)));
            const safeVolumes = sanitizeVolumesArray(data.volumes, safeDates.length);
            const containerEl = document.getElementById(chartId);
            const prev = chartOverlayState.get(chartId) || {};
            let levels = prev.levels || null;
            if (!levels && containerEl) {
                const initial = readInitialChartData(containerEl);
                if (initial && initial.levels) levels = initial.levels;
            }
            const smaKeys = ['sma5', 'sma14', 'sma20', 'sma50', 'sma200'];
            let smaSeries = null;
            if (typeof sanitizeMovingAverageArray === 'function') {
                const collected = {};
                let hasAny = false;
                smaKeys.forEach(k => {
                    const arr = sanitizeMovingAverageArray(data[k], safeDates.length);
                    if (arr) {
                        collected[k] = arr;
                        hasAny = true;
                    }
                });
                if (hasAny) smaSeries = collected;
            }
            const selectedIndicators = prev.selectedIndicators instanceof Set
                ? prev.selectedIndicators
                : (typeof normalizeSelectedIndicators === 'function'
                    ? normalizeSelectedIndicators(prev.selectedIndicators)
                    : new Set(Array.isArray(prev.selectedIndicators) ? prev.selectedIndicators : []));
            chartOverlayState.set(chartId, {
                dates: safeDates,
                prices: safePrices,
                volumes: safeVolumes,
                period,
                levels,
                series: smaSeries,
                selectedIndicators,
                showLevels: selectedIndicators.size > 0
            });
            if (containerEl) {
                ensureLevelsToggleButton(containerEl, levels);
            }
            if (loading) loading.style.display = 'none';
            if (canvas) canvas.style.display = 'block';
            renderChart(chartId, safeDates, safePrices, period, 0, safeVolumes);
            updateChartDelta(chartId, safePrices, period);

            // update active button styles (header bar or legacy container)
            const scopeEl = (triggeringBtn && triggeringBtn.closest && (triggeringBtn.closest('.chart-section') || triggeringBtn.closest('.stock-card')))
                || (containerEl && containerEl.closest && (containerEl.closest('.chart-section') || containerEl.closest('.stock-card')))
                || containerEl;
            if (scopeEl && typeof scopeEl.querySelectorAll === 'function') {
                scopeEl.querySelectorAll('.period-btn').forEach(btn => {
                    const btnChartId = btn.getAttribute('data-chart-id');
                    if (!btnChartId || btnChartId === chartId) {
                        btn.classList.remove('active');
                    }
                });
                if (triggeringBtn) {
                    triggeringBtn.classList.add('active');
                } else {
                    const matching = scopeEl.querySelector(`.period-btn[data-period="${period}"]`);
                    if (matching) matching.classList.add('active');
                }
            }
        }
    } catch (err) {
        console.error('Error loading chart data:', err);
    } finally {
        const loading = document.getElementById('loading_' + chartId);
        const canvas = document.getElementById('canvas_' + chartId);
        if (loading) loading.style.display = 'none';
        if (canvas) canvas.style.display = 'block';
    }
}
