/**
 * Chart.js Renderer — volume formatting/sanitization and chart rendering for analysis cards.
 */

window.chartInstances = window.chartInstances || new Map();

function formatChartVolume(value) {
    const num = Number(value);
    if (!Number.isFinite(num) || num < 0) return '—';
    if (num >= 1e9) return `${(num / 1e9).toFixed(2)}B`;
    if (num >= 1e6) return `${(num / 1e6).toFixed(2)}M`;
    if (num >= 1e3) return `${(num / 1e3).toFixed(1)}K`;
    return Math.round(num).toLocaleString();
}

function sanitizeVolumesArray(rawVolumes, targetLength) {
    if (!Array.isArray(rawVolumes) || targetLength <= 0) return [];
    const out = new Array(targetLength).fill(null);
    const len = Math.min(rawVolumes.length, targetLength);
    for (let i = 0; i < len; i++) {
        const raw = rawVolumes[i];
        if (raw == null || raw === '') continue;
        const v = Number(raw);
        if (Number.isFinite(v) && v >= 0) {
            out[i] = v;
        }
    }
    return out;
}

function renderChart(chartId, dates, prices, period, attempt = 0, volumes = null) {
    try {
        const canvasEl = document.getElementById('canvas_' + chartId);
        if (!canvasEl) return;

        const ctx = canvasEl.getContext('2d');

        if (window.chartInstances.has(chartId)) {
            const inst = window.chartInstances.get(chartId);
            try { inst.destroy(); } catch (e) { /* ignore */ }
            chartInstances.delete(chartId);
        }

        // Enforce fixed height to prevent Chart.js responsive growth loops
        const container = document.getElementById(chartId);
        if (container) {
            container.style.height = '376px';
        }

        // Ensure canvas is visible (Chart.js destroy() restores prior inline display style)
        canvasEl.style.display = 'block';
        canvasEl.style.height = '360px';
        canvasEl.style.maxHeight = '360px';
        let measured = 0;
        try {
            measured = canvasEl.clientWidth
                || (container && container.clientWidth ? container.clientWidth - 20 : 0)
                || (container && container.getBoundingClientRect && Math.floor(container.getBoundingClientRect().width) - 20)
                || 0;
            // If measured width is tiny (element hidden or laying out), retry briefly
            if (measured < 200 && attempt < 3) {
                return setTimeout(() => renderChart(chartId, dates, prices, period, attempt + 1, volumes), 60);
            }
            if (measured < 200) measured = 600;
            canvasEl.width = Math.max(200, Math.floor(measured));
        } catch (e) {
            canvasEl.width = 600;
        }
        canvasEl.height = 360;

        const isDark = document.documentElement.getAttribute('data-theme') !== 'light';
        const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
        const tickColor = isDark ? '#64748b' : '#94a3b8';

        const validPrices = prices.filter(p => typeof p === 'number' && Number.isFinite(p));
        const trendPositive = !(validPrices.length >= 2 && validPrices[validPrices.length - 1] < validPrices[0]);
        const color = trendPositive ? '#10b981' : '#ef4444';

        const prevState = chartOverlayState.get(chartId) || {};
        const resolvedVolumes = Array.isArray(volumes)
            ? sanitizeVolumesArray(volumes, dates.length)
            : sanitizeVolumesArray(prevState.volumes, dates.length);
        const positiveVolumes = resolvedVolumes.filter(v => typeof v === 'number' && Number.isFinite(v) && v > 0);
        const hasVolume = positiveVolumes.length > 0;
        const maxVolume = hasVolume ? Math.max(...positiveVolumes) : 0;

        let levels = prevState.levels || null;
        let smaSeries = prevState.series || null;
        if ((!levels || !smaSeries) && container) {
            const initial = readInitialChartData(container);
            if (initial) {
                if (!levels && initial.levels) levels = initial.levels;
                if (!smaSeries && initial.series && initial.period === period) {
                    smaSeries = initial.series;
                }
            }
        }
        const selectedIndicators = prevState.selectedIndicators instanceof Set
            ? prevState.selectedIndicators
            : (typeof normalizeSelectedIndicators === 'function'
                ? normalizeSelectedIndicators(prevState.selectedIndicators)
                : new Set(Array.isArray(prevState.selectedIndicators) ? prevState.selectedIndicators : []));
        const showLevels = selectedIndicators.size > 0;
        chartOverlayState.set(chartId, {
            dates,
            prices,
            volumes: resolvedVolumes,
            period,
            levels,
            series: smaSeries,
            selectedIndicators,
            showLevels
        });
        if (container && typeof ensureLevelsToggleButton === 'function') {
            ensureLevelsToggleButton(container, levels);
        }

        const overlayDatasets = selectedIndicators.size > 0
            ? buildLevelOverlayDatasets(dates, levels, isDark, {
                period,
                prices,
                smaSeries,
                selectedIndicators
            }).map(ds => Object.assign({ yAxisID: 'y', order: 0 }, ds))
            : [];
        const hasOverlays = overlayDatasets.length > 0;

        const isSparseSeries = dates.length > 0 && dates.length <= 26;
        let areaFill = color + '22';
        try {
            if (ctx && typeof ctx.createLinearGradient === 'function') {
                const grad = ctx.createLinearGradient(0, 0, 0, canvasEl.height || 360);
                if (trendPositive) {
                    grad.addColorStop(0, isDark ? 'rgba(16, 185, 129, 0.28)' : 'rgba(16, 185, 129, 0.22)');
                    grad.addColorStop(0.75, isDark ? 'rgba(16, 185, 129, 0.06)' : 'rgba(16, 185, 129, 0.04)');
                    grad.addColorStop(1, 'rgba(16, 185, 129, 0.0)');
                } else {
                    grad.addColorStop(0, isDark ? 'rgba(239, 68, 68, 0.28)' : 'rgba(239, 68, 68, 0.22)');
                    grad.addColorStop(0.75, isDark ? 'rgba(239, 68, 68, 0.06)' : 'rgba(239, 68, 68, 0.04)');
                    grad.addColorStop(1, 'rgba(239, 68, 68, 0.0)');
                }
                areaFill = grad;
            }
        } catch (e) {
            areaFill = color + '22';
        }

        const datasets = [{
            type: 'line',
            label: (hasOverlays || hasVolume) ? 'Price' : '',
            isPriceSeries: true,
            data: prices,
            yAxisID: 'y',
            order: 1,
            borderColor: color,
            backgroundColor: areaFill,
            borderWidth: isSparseSeries ? 2.4 : 2,
            fill: true,
            tension: isSparseSeries ? 0.22 : 0.35,
            pointRadius: period === '1d' ? 2 : (isSparseSeries ? 2.5 : 0),
            pointBackgroundColor: color,
            pointBorderColor: isDark ? '#1a1d27' : '#ffffff',
            pointBorderWidth: isSparseSeries ? 1 : 0,
            pointHoverRadius: 5
        }];

        if (hasVolume) {
            const upBarColor = isDark ? 'rgba(16, 185, 129, 0.36)' : 'rgba(16, 185, 129, 0.30)';
            const downBarColor = isDark ? 'rgba(239, 68, 68, 0.36)' : 'rgba(239, 68, 68, 0.30)';
            const upHoverColor = isDark ? 'rgba(16, 185, 129, 0.68)' : 'rgba(16, 185, 129, 0.62)';
            const downHoverColor = isDark ? 'rgba(239, 68, 68, 0.68)' : 'rgba(239, 68, 68, 0.62)';
            const volumeColors = [];
            const volumeHoverColors = [];
            resolvedVolumes.forEach((_, idx) => {
                const curr = Number(prices[idx]);
                const prev = idx > 0 ? Number(prices[idx - 1]) : NaN;
                const isUp = (Number.isFinite(curr) && Number.isFinite(prev))
                    ? curr >= prev
                    : trendPositive;
                volumeColors.push(isUp ? upBarColor : downBarColor);
                volumeHoverColors.push(isUp ? upHoverColor : downHoverColor);
            });
            datasets.push({
                type: 'bar',
                label: 'Volume',
                data: resolvedVolumes,
                yAxisID: 'yVolume',
                isVolumeBar: true,
                backgroundColor: volumeColors,
                hoverBackgroundColor: volumeHoverColors,
                borderColor: volumeColors,
                borderWidth: 0,
                borderRadius: 3,
                barPercentage: isSparseSeries ? 0.82 : 0.78,
                categoryPercentage: isSparseSeries ? 0.90 : 0.88,
                maxBarThickness: isSparseSeries ? 32 : 18,
                order: 2
            });
        }

        if (hasOverlays) {
            datasets.push(...overlayDatasets);
        }

        const yScaleConfig = {
            position: 'left',
            beginAtZero: false,
            grid: { color: gridColor },
            ticks: {
                color: tickColor,
                callback: (value) => '$' + Number(value).toFixed(2)
            }
        };
        if (hasVolume && validPrices.length > 0) {
            const minPrice = Math.min(...validPrices);
            const maxPrice = Math.max(...validPrices);
            const range = maxPrice - minPrice;
            const bottomPad = range > 0 ? range * 0.22 : Math.max(Math.abs(minPrice) * 0.01, 0.5);
            const topPad = range > 0 ? range * 0.06 : Math.max(Math.abs(maxPrice) * 0.005, 0.25);
            yScaleConfig.suggestedMin = Math.max(0, minPrice - bottomPad);
            yScaleConfig.suggestedMax = maxPrice + topPad;
        }

        const scalesConfig = {
            y: yScaleConfig,
            x: {
                grid: { color: gridColor },
                afterBuildTicks: function(axis) {
                    const total = Array.isArray(dates) ? dates.length : 0;
                    if (total === 0) return;
                    const pickEvenly = (indices, target) => {
                        if (indices.length <= target) return indices;
                        const out = [];
                        const lastPos = indices.length - 1;
                        for (let i = 0; i < target; i++) {
                            const pos = Math.round((i * lastPos) / (target - 1));
                            const val = indices[pos];
                            if (out[out.length - 1] !== val) out.push(val);
                        }
                        return out;
                    };

                    let chosen = [];
                    if (period === '5d') {
                        // First bar of each distinct calendar day
                        const seenDays = new Set();
                        for (let i = 0; i < total; i++) {
                            const dayKey = String(dates[i] || '').trim().split(' ')[0];
                            if (dayKey && !seenDays.has(dayKey)) {
                                seenDays.add(dayKey);
                                chosen.push(i);
                            }
                        }
                        chosen = pickEvenly(chosen, 5);
                    } else if (period === '6mo' || period === '1y') {
                        // Collect first trading bar of each distinct YYYY-MM month with bar counts
                        const monthEntries = [];
                        for (let i = 0; i < total; i++) {
                            const m = String(dates[i] || '').trim().match(/^(\d{4}-\d{2})/);
                            const monthKey = m ? m[1] : String(dates[i] || '');
                            if (!monthKey) continue;
                            const last = monthEntries[monthEntries.length - 1];
                            if (!last || last.key !== monthKey) {
                                monthEntries.push({ key: monthKey, index: i, count: 1 });
                            } else {
                                last.count += 1;
                            }
                        }
                        // Drop tiny partial-month stub at the far left (e.g. 3 days of Dec '25)
                        // so the first gap isn't cramped next to the next month
                        let usable = monthEntries;
                        if (usable.length > 6 && usable[0].count < 10) {
                            usable = usable.slice(1);
                        }
                        // Constant month stride: every 1 month on 6M, every 2 months on 1Y
                        const stride = period === '1y' ? 2 : 1;
                        if (stride === 1) {
                            chosen = usable.map(e => e.index);
                        } else {
                            // Anchor on the latest month and step backward by exact stride
                            const picked = [];
                            for (let idx = usable.length - 1; idx >= 0; idx -= stride) {
                                picked.push(usable[idx].index);
                            }
                            chosen = picked.reverse();
                        }
                    } else {
                        // 1d, 1mo, 3mo: evenly spaced indices across the series
                        const allIdx = Array.from({ length: total }, (_, i) => i);
                        chosen = pickEvenly(allIdx, 6);
                    }

                    if (chosen.length > 0) {
                        axis.ticks = chosen.map(v => ({ value: v }));
                    }
                },
                ticks: {
                    color: tickColor,
                    maxRotation: 0,
                    minRotation: 0,
                    autoSkip: false,
                    // 3-tier axis grammar: HH:MM (1d), Mon D (5d/1mo/3mo), Mon 'YY (6mo/1y)
                    callback: function(value) {
                        const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
                        const raw = (typeof this.getLabelForValue === 'function')
                            ? this.getLabelForValue(value)
                            : value;
                        if (typeof raw !== 'string') return raw;
                        const parts = raw.trim().split(' ');
                        if (['5m', '15m', '1h', '1d'].includes(period) && parts.length > 1) {
                            return parts[1];
                        }
                        const m = parts[0].match(/^(\d{4})-(\d{2})-(\d{2})$/);
                        if (m) {
                            const monthIdx = parseInt(m[2], 10) - 1;
                            const day = parseInt(m[3], 10);
                            if (monthIdx >= 0 && monthIdx < 12) {
                                if (period === '6mo' || period === '1y') {
                                    return `${months[monthIdx]} '${m[1].slice(-2)}`;
                                }
                                return `${months[monthIdx]} ${day}`;
                            }
                        }
                        return parts[0];
                    }
                }
            }
        };

        if (hasVolume) {
            scalesConfig.yVolume = {
                type: 'linear',
                position: 'right',
                display: false,
                beginAtZero: true,
                min: 0,
                max: maxVolume * (isSparseSeries ? 3.6 : 4.2),
                grid: { display: false }
            };
        }

        const newChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: dates,
                datasets
            },
            options: {
                responsive: false,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: hasOverlays,
                        position: 'top',
                        align: 'end',
                        onClick(e, legendItem, legend) {
                            const dsIndex = legendItem && legendItem.datasetIndex;
                            const chartDatasets = legend && legend.chart && legend.chart.data && legend.chart.data.datasets;
                            const ds = (chartDatasets && dsIndex != null) ? chartDatasets[dsIndex] : null;
                            if (dsIndex === 0 || (ds && ds.isPriceSeries)) {
                                return;
                            }
                            if (
                                typeof Chart !== 'undefined'
                                && Chart.defaults
                                && Chart.defaults.plugins
                                && Chart.defaults.plugins.legend
                                && typeof Chart.defaults.plugins.legend.onClick === 'function'
                            ) {
                                Chart.defaults.plugins.legend.onClick.call(this, e, legendItem, legend);
                            }
                        },
                        labels: {
                            boxWidth: 16,
                            boxHeight: 2,
                            padding: 8,
                            color: tickColor,
                            font: { size: 11 },
                            filter: (item, chartData) => {
                                const ds = chartData && chartData.datasets && chartData.datasets[item.datasetIndex];
                                return Boolean(ds && ds.isLevelOverlay);
                            }
                        }
                    },
                    tooltip: {
                        mode: 'index',
                        intersect: false,
                        backgroundColor: isDark ? 'rgba(26,29,39,0.96)' : 'rgba(255,255,255,0.98)',
                        titleColor: isDark ? '#f8fafc' : '#0f172a',
                        bodyColor: isDark ? '#e2e8f0' : '#334155',
                        borderColor: isDark ? 'rgba(255,255,255,0.12)' : 'rgba(0,0,0,0.1)',
                        borderWidth: 1,
                        multiKeyBackground: 'transparent',
                        boxWidth: 10,
                        boxHeight: 10,
                        boxPadding: 5,
                        callbacks: {
                            labelColor: (context) => {
                                const ds = (context && context.dataset) || {};
                                if (ds.isVolumeBar) {
                                    const idx = context.dataIndex;
                                    const curr = Number(prices[idx]);
                                    const prev = idx > 0 ? Number(prices[idx - 1]) : NaN;
                                    const isUp = (Number.isFinite(curr) && Number.isFinite(prev))
                                        ? curr >= prev
                                        : trendPositive;
                                    const volColor = isUp ? '#10b981' : '#ef4444';
                                    return { borderColor: volColor, backgroundColor: volColor, borderRadius: 2 };
                                }
                                const solid = (typeof ds.borderColor === 'string' && ds.borderColor)
                                    ? ds.borderColor
                                    : color;
                                return { borderColor: solid, backgroundColor: solid, borderRadius: 2 };
                            },
                            // Format hover tooltip title with human-readable full date (+ time on intraday)
                            title: (items) => {
                                try {
                                    if (!items || !items.length) return '';
                                    const label = items[0].label;
                                    if (label == null) return '';
                                    const raw = String(label).trim();
                                    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
                                    const parts = raw.split(' ');
                                    const m = parts[0].match(/^(\d{4})-(\d{2})-(\d{2})$/);
                                    if (m) {
                                        const monthIdx = parseInt(m[2], 10) - 1;
                                        const day = parseInt(m[3], 10);
                                        if (monthIdx >= 0 && monthIdx < 12) {
                                            const dateStr = `${months[monthIdx]} ${day}, ${m[1]}`;
                                            if (parts.length > 1 && parts[1]) {
                                                return `${dateStr} · ${parts[1]}`;
                                            }
                                            return dateStr;
                                        }
                                    }
                                    return raw;
                                } catch (e) { return ''; }
                            },
                            label: (context) => {
                                try {
                                    const y = context.parsed && context.parsed.y;
                                    if (y == null) return '';
                                    const ds = context.dataset || {};
                                    if (ds.isVolumeBar) {
                                        return `Volume: ${formatChartVolume(y)}`;
                                    }
                                    const formatted = '$' + Number(y).toFixed(2);
                                    if (ds.isLevelOverlay && ds.levelName) {
                                        return `${ds.levelName}: ${formatted}`;
                                    }
                                    return (hasOverlays || hasVolume) ? `Price: ${formatted}` : formatted;
                                } catch (e) { return ''; }
                            }
                        }
                    }
                },
                scales: scalesConfig,
                interaction: {
                    mode: 'nearest',
                    axis: 'x',
                    intersect: false
                }
            }
        });

        window.chartInstances.set(chartId, newChart);
    } catch (err) {
        console.error('Error rendering chart:', err);
    }
}
