/**
 * Paper-Trading Dashboard — inline expandable price charts and stock analysis modal.
 */

window.createPaperCharts = function createPaperCharts(ctx) {
    const {
        els,
        uiState,
        inlineCharts,
        inlinePriceCache,
        INLINE_CHART_PERIODS,
        display,
        setText
    } = ctx;

    function destroyInlineChart(slotKey) {
        const existing = inlineCharts.get(slotKey);
        if (existing && typeof existing.destroy === 'function') {
            existing.destroy();
        }
        inlineCharts.delete(slotKey);
    }

    let analysisModalSeq = 0;

    function openAnalysisModal(symbol) {
        if (!symbol || !els.paperAnalysisModal || !els.paperAnalysisModalBody) return;
        const ticker = String(symbol).trim().toUpperCase();
        const seq = ++analysisModalSeq;
        setText(els.paperAnalysisModalTitle, `Stock Analysis · ${ticker}`);

        if (typeof window.destroyCardCharts === 'function') {
            window.destroyCardCharts(els.paperAnalysisModalBody);
        }

        const cardUid = `paper_${seq}_${Date.now().toString(36)}`;
        const useProgressive = typeof window.buildProgressiveAnalysisCardHtml === 'function';
        if (useProgressive) {
            const cached1d = inlinePriceCache.get(`${ticker}:1d`);
            const initialChartData = (cached1d && Date.now() - cached1d.ts < 60_000 && cached1d.data)
                ? { ...cached1d.data, period: '1d' }
                : null;
            els.paperAnalysisModalBody.innerHTML = window.buildProgressiveAnalysisCardHtml({
                ticker,
                cardUid,
                initialChartData
            });
            els.paperAnalysisModal.hidden = false;
            if (typeof window.initAnalysisCards === 'function') {
                window.initAnalysisCards(els.paperAnalysisModalBody);
            }
        } else {
            els.paperAnalysisModalBody.innerHTML = `<p class="paper-analysis-modal-loading">Running full analysis for ${ticker}…</p>`;
            els.paperAnalysisModal.hidden = false;
        }

        fetch(`/api/stock-analysis?ticker=${encodeURIComponent(ticker)}`, {
            headers: { Accept: 'application/json' }
        })
            .then(async response => {
                const payload = await response.json().catch(() => ({}));
                if (!response.ok || !payload.html) {
                    throw new Error(payload.error || `Analysis failed (HTTP ${response.status}).`);
                }
                if (els.paperAnalysisModal.hidden || seq !== analysisModalSeq) return;
                const cardEl = els.paperAnalysisModalBody.querySelector(`[data-progressive-id="${cardUid}"]`);
                if (cardEl && typeof window.hydrateProgressiveAnalysisCard === 'function') {
                    const hydrated = window.hydrateProgressiveAnalysisCard(cardEl, payload.html);
                    if (hydrated) return;
                }
                if (typeof window.destroyCardCharts === 'function') {
                    window.destroyCardCharts(els.paperAnalysisModalBody);
                }
                els.paperAnalysisModalBody.innerHTML = payload.html;
                if (typeof window.initAnalysisCards === 'function') {
                    window.initAnalysisCards(els.paperAnalysisModalBody);
                }
            })
            .catch(err => {
                if (els.paperAnalysisModal.hidden || seq !== analysisModalSeq) return;
                const cardEl = els.paperAnalysisModalBody.querySelector(`[data-progressive-id="${cardUid}"]`);
                if (cardEl && typeof window.failProgressiveAnalysisCard === 'function') {
                    window.failProgressiveAnalysisCard(cardEl, err.message || 'Unable to load analysis.');
                    return;
                }
                els.paperAnalysisModalBody.innerHTML = `<p class="paper-analysis-modal-error">${err.message || 'Unable to load analysis.'}</p>`;
            });
    }

    function closeAnalysisModal() {
        analysisModalSeq += 1;
        if (!els.paperAnalysisModal) return;
        els.paperAnalysisModal.hidden = true;
        if (els.paperAnalysisModalBody) {
            if (typeof window.destroyCardCharts === 'function') {
                window.destroyCardCharts(els.paperAnalysisModalBody);
            }
            els.paperAnalysisModalBody.innerHTML = '';
        }
    }

    async function loadInlinePriceChart(slotKey, symbol, period, canvas, statusEl) {
        const ticker = String(symbol).trim().toUpperCase();
        const cacheKey = `${ticker}:${period}`;
        const cached = inlinePriceCache.get(cacheKey);
        let data = (cached && Date.now() - cached.ts < 60_000) ? cached.data : null;

        if (!data) {
            if (statusEl) {
                statusEl.textContent = `Loading ${ticker} (${period.toUpperCase()}) price history…`;
                statusEl.hidden = false;
            }
            try {
                const response = await fetch(
                    `/api/price-history?ticker=${encodeURIComponent(ticker)}&period=${encodeURIComponent(period)}`,
                    { headers: { Accept: 'application/json' } }
                );
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                data = await response.json();
                if (data && Array.isArray(data.prices) && data.prices.length) {
                    inlinePriceCache.set(cacheKey, { ts: Date.now(), data });
                }
            } catch (err) {
                if (statusEl) {
                    statusEl.textContent = `Could not load ${ticker} chart (${err.message || 'network error'}).`;
                    statusEl.hidden = false;
                }
                return;
            }
        }

        if (!data || !Array.isArray(data.prices) || data.prices.length === 0) {
            if (statusEl) {
                statusEl.textContent = `No price history available for ${ticker} (${period.toUpperCase()}).`;
                statusEl.hidden = false;
            }
            return;
        }
        if (statusEl) statusEl.hidden = true;
        if (typeof Chart === 'undefined' || !canvas || typeof canvas.getContext !== 'function') return;

        destroyInlineChart(slotKey);
        const prices = data.prices.map(Number);
        const dates = Array.isArray(data.dates) ? data.dates : prices.map((_, idx) => String(idx + 1));
        const isUp = prices[prices.length - 1] >= prices[0];
        const lineColor = isUp ? '#10b981' : '#ef4444';
        const fillColor = isUp ? 'rgba(16, 185, 129, 0.14)' : 'rgba(239, 68, 68, 0.14)';
        const ctx = canvas.getContext('2d');
        const chart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: dates,
                datasets: [{
                    label: ticker,
                    data: prices,
                    borderColor: lineColor,
                    backgroundColor: fillColor,
                    borderWidth: 2,
                    pointRadius: 0,
                    pointHoverRadius: 4,
                    fill: true,
                    tension: 0.15
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: ctxItem => `$${Number(ctxItem.parsed.y).toFixed(2)}`
                        }
                    }
                },
                scales: {
                    x: {
                        ticks: { maxTicksLimit: 6, color: '#9ca3af', font: { size: 11 } },
                        grid: { display: false }
                    },
                    y: {
                        ticks: {
                            color: '#9ca3af',
                            font: { size: 11 },
                            callback: val => `$${Number(val).toFixed(2)}`
                        },
                        grid: { color: 'rgba(148, 163, 184, 0.12)' }
                    }
                }
            }
        });
        inlineCharts.set(slotKey, chart);
    }

    function buildExpandedChartRow(slotKey, symbol, colSpan, onCollapse) {
        const ticker = String(symbol).trim().toUpperCase();
        const chartRow = document.createElement('tr');
        chartRow.className = 'paper-chart-row';
        const td = document.createElement('td');
        td.colSpan = colSpan;

        const wrap = document.createElement('div');
        wrap.className = 'paper-inline-chart';

        const header = document.createElement('div');
        header.className = 'paper-inline-chart-header';

        const title = document.createElement('span');
        title.className = 'paper-inline-chart-title';
        title.textContent = `${ticker} · Price Chart`;
        header.appendChild(title);

        const actions = document.createElement('div');
        actions.className = 'paper-inline-chart-actions';

        const periodGroup = document.createElement('div');
        periodGroup.className = 'paper-chip-group';

        const statusEl = document.createElement('div');
        statusEl.className = 'paper-inline-chart-status';
        statusEl.textContent = `Loading ${ticker} chart…`;

        const canvasWrap = document.createElement('div');
        canvasWrap.className = 'paper-inline-chart-canvas-wrap';
        const canvas = document.createElement('canvas');
        canvasWrap.appendChild(canvas);

        INLINE_CHART_PERIODS.forEach(p => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = `paper-chip${uiState.expandedChartPeriod === p.id ? ' is-active' : ''}`;
            btn.textContent = p.label;
            btn.setAttribute('aria-pressed', String(uiState.expandedChartPeriod === p.id));
            btn.addEventListener('click', evt => {
                if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
                uiState.expandedChartPeriod = p.id;
                periodGroup.querySelectorAll('.paper-chip').forEach(chip => {
                    const active = chip === btn;
                    chip.classList.toggle('is-active', active);
                    chip.setAttribute('aria-pressed', String(active));
                });
                loadInlinePriceChart(slotKey, ticker, p.id, canvas, statusEl);
            });
            periodGroup.appendChild(btn);
        });
        actions.appendChild(periodGroup);

        const analyzeBtn = document.createElement('button');
        analyzeBtn.type = 'button';
        analyzeBtn.className = 'paper-button paper-button-primary paper-button-small';
        analyzeBtn.textContent = `Analyze ${ticker}`;
        analyzeBtn.addEventListener('click', evt => {
            if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
            openAnalysisModal(ticker);
        });
        actions.appendChild(analyzeBtn);

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'paper-button paper-button-small';
        closeBtn.textContent = 'Hide chart';
        closeBtn.addEventListener('click', evt => {
            if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
            onCollapse();
        });
        actions.appendChild(closeBtn);

        header.appendChild(actions);
        wrap.appendChild(header);
        wrap.appendChild(statusEl);
        wrap.appendChild(canvasWrap);
        td.appendChild(wrap);
        chartRow.appendChild(td);

        loadInlinePriceChart(slotKey, ticker, uiState.expandedChartPeriod, canvas, statusEl);
        return chartRow;
    }


    return {
        destroyInlineChart,
        openAnalysisModal,
        closeAnalysisModal,
        loadInlinePriceChart,
        buildExpandedChartRow
    };
};
