/**
 * Progressive Analysis Card — renders the interactive price chart immediately
 * while the full fundamental/technical/sentiment analysis populates in place.
 */

(function initProgressiveAnalysisModule() {
    const PERIOD_DEFS = [
        ['5m', '5m'],
        ['15m', '15m'],
        ['1h', '1h'],
        ['1d', '1D'],
        ['5d', '5D'],
        ['1mo', '1M'],
        ['3mo', '3M'],
        ['6mo', '6M'],
        ['1y', '1Y']
    ];

    const HORIZON_SKELETONS = [
        { key: 'short', term: 'Short-term', window: '1W' },
        { key: 'medium', term: 'Medium-term', window: '3M' },
        { key: 'long', term: 'Long-term', window: '6-12M' }
    ];

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function generateProgressiveUid() {
        return `prog_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    }

    function buildHeaderPriceHtml(stockMeta) {
        if (!stockMeta || typeof stockMeta !== 'object') {
            return (
                '<div class="stock-header-price stock-header-price-skeleton" aria-hidden="true">'
                + '<span class="progressive-skeleton-bar progressive-price-bar"></span>'
                + '<span class="progressive-skeleton-bar progressive-delta-bar"></span>'
                + '</div>'
            );
        }

        const price = Number(stockMeta.price);
        if (!Number.isFinite(price)) {
            return (
                '<div class="stock-header-price stock-header-price-skeleton" aria-hidden="true">'
                + '<span class="progressive-skeleton-bar progressive-price-bar"></span>'
                + '<span class="progressive-skeleton-bar progressive-delta-bar"></span>'
                + '</div>'
            );
        }

        const changePct = stockMeta.change_percent != null ? Number(stockMeta.change_percent) : NaN;
        const changeAbs = stockMeta.change_absolute != null ? Number(stockMeta.change_absolute) : NaN;
        const signal = Number.isFinite(changeAbs) ? changeAbs : (Number.isFinite(changePct) ? changePct : 0);

        let dirClass = 'price-flat';
        let arrow = '';
        let pctSign = '';
        let dollarSign = '';
        if (signal > 1e-6) {
            dirClass = 'price-up';
            arrow = '▲ ';
            pctSign = '+';
            dollarSign = '+';
        } else if (signal < -1e-6) {
            dirClass = 'price-down';
            arrow = '▼ ';
            pctSign = '';
            dollarSign = '-';
        }

        let changeHtml = '';
        if (Number.isFinite(changeAbs) && Number.isFinite(changePct)) {
            const text = `${arrow}${dollarSign}$${Math.abs(changeAbs).toFixed(2)} (${pctSign}${changePct.toFixed(2)}%)`;
            changeHtml = `<div class="stock-header-price-change">${escapeHtml(text)}</div>`;
        } else if (Number.isFinite(changePct)) {
            const text = `${arrow}${pctSign}${changePct.toFixed(2)}%`;
            changeHtml = `<div class="stock-header-price-change">${escapeHtml(text)}</div>`;
        }

        const currency = escapeHtml(stockMeta.currency || 'USD');
        const priceText = `$${price.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

        return (
            `<div class="stock-header-price ${dirClass}" aria-label="Current price ${escapeHtml(priceText)} ${currency}">`
            + '<div class="stock-header-price-main">'
            + `<span class="stock-header-price-value">${escapeHtml(priceText)}</span>`
            + `<span class="stock-header-price-currency">${currency}</span>`
            + '</div>'
            + changeHtml
            + '</div>'
        );
    }

    function normalizeInitialChartPayload(initialChartData) {
        if (!initialChartData || typeof initialChartData !== 'object') return null;
        if (!Array.isArray(initialChartData.dates) || !Array.isArray(initialChartData.prices)) return null;
        const len = Math.min(initialChartData.dates.length, initialChartData.prices.length);
        if (len === 0) return null;

        const dates = [];
        const prices = [];
        const volumes = [];
        const rawVols = Array.isArray(initialChartData.volumes) ? initialChartData.volumes : null;
        for (let i = 0; i < len; i++) {
            const p = Number(initialChartData.prices[i]);
            if (!Number.isFinite(p)) continue;
            dates.push(initialChartData.dates[i] == null ? '' : String(initialChartData.dates[i]));
            prices.push(p);
            if (rawVols) {
                const v = i < rawVols.length && rawVols[i] != null ? Number(rawVols[i]) : NaN;
                volumes.push(Number.isFinite(v) && v >= 0 ? Math.round(v) : null);
            }
        }
        if (dates.length === 0) return null;

        const payload = {
            period: String(initialChartData.period || '1d').toLowerCase(),
            dates,
            prices
        };
        if (rawVols && volumes.some(v => v !== null)) {
            payload.volumes = volumes;
        }
        return payload;
    }

    window.buildProgressiveAnalysisCardHtml = function buildProgressiveAnalysisCardHtml(options) {
        const opts = options || {};
        const ticker = String(opts.ticker || '').trim().toUpperCase();
        const cardUid = String(opts.cardUid || generateProgressiveUid());
        const stockMeta = opts.stockMeta && typeof opts.stockMeta === 'object' ? opts.stockMeta : null;
        const initialPayload = normalizeInitialChartPayload(opts.initialChartData);

        const safeTicker = ticker.replace(/[^A-Za-z0-9_]/g, '_') || 'stock';
        const escapedTicker = escapeHtml(ticker || 'N/A');
        const displayName = escapeHtml(
            (stockMeta && typeof stockMeta.name === 'string' && stockMeta.name.trim())
                ? stockMeta.name.trim()
                : (ticker || 'N/A')
        );
        const chartId = `chart_${safeTicker}_${cardUid}`;
        const activePeriod = (initialPayload && initialPayload.period) || '1d';
        const activePeriodEntry = PERIOD_DEFS.find(([key]) => key === activePeriod) || ['1d', '1D'];
        const activeLabel = activePeriodEntry[1];

        let deltaValueHtml = '<span class="chart-delta-value progressive-delta-pending">Loading…</span>';
        let perfClass = '';
        if (initialPayload && initialPayload.prices.length >= 2) {
            const first = initialPayload.prices[0];
            const last = initialPayload.prices[initialPayload.prices.length - 1];
            const diff = last - first;
            const pct = first !== 0 ? (diff / first) * 100 : 0;
            const isPos = diff >= 0;
            const sign = isPos ? '+' : '-';
            const color = isPos ? '#10b981' : '#ef4444';
            perfClass = isPos ? 'positive' : 'negative';
            deltaValueHtml = `<span class="chart-delta-value" style="color:${color};font-weight:600;">${sign}${Math.abs(pct).toFixed(2)}% (${sign}$${Math.abs(diff).toFixed(2)})</span>`;
        }

        const initialAttr = initialPayload
            ? ` data-initial-chart="${escapeHtml(JSON.stringify(initialPayload))}"`
            : '';

        const periodButtonsHtml = PERIOD_DEFS.map(([pKey, pLabel]) => (
            `<button type="button" class="${pKey === activePeriod ? 'period-btn active' : 'period-btn'}" `
            + `data-period="${pKey}" data-ticker="${escapedTicker}" data-chart-id="${chartId}">${pLabel}</button>`
        )).join('');

        const logoHtml = ticker && !ticker.startsWith('^')
            ? `<img src="/api/logo/${encodeURIComponent(ticker)}" alt="${escapedTicker}" class="stock-logo" onerror="this.style.display='none'"/>`
            : '';

        const headerPriceHtml = buildHeaderPriceHtml(stockMeta);

        const horizonSkeletonRowsHtml = HORIZON_SKELETONS.map(h => (
            `<div class="horizon-btn horizon-skeleton-row" aria-hidden="true">`
            + '<span class="horizon-btn-top">'
            + `<span class="horizon-btn-term">${h.term}</span>`
            + `<span class="horizon-btn-window">${h.window}</span>`
            + '</span>'
            + '<span class="horizon-btn-bottom">'
            + '<span class="progressive-skeleton-bar horizon-skeleton-badge"></span>'
            + '</span>'
            + '</div>'
        )).join('');

        const techLevelSkeletonsHtml = [
            'tile-support',
            'tile-resistance',
            'tile-invalidation',
            'tile-expected'
        ].map(tileCls => (
            `<div class="tech-level-tile ${tileCls} tech-level-tile-skeleton" aria-hidden="true">`
            + '<span class="progressive-skeleton-bar tech-skel-label"></span>'
            + '<span class="progressive-skeleton-bar tech-skel-value"></span>'
            + '<span class="progressive-skeleton-bar tech-skel-sub"></span>'
            + '</div>'
        )).join('');

        const loadingDisplay = initialPayload ? 'none' : 'flex';

        return (
            `<div class="analysis-block stock-card is-loading-analysis" data-ticker="${escapedTicker}" data-progressive-id="${escapeHtml(cardUid)}">`
            + '<div class="stock-card-header">'
            + logoHtml
            + '<div class="stock-header-identity">'
            + `<div class="stock-name">${displayName}<span class="stock-ticker-badge">${escapedTicker}</span></div>`
            + '</div>'
            + headerPriceHtml
            + '</div>'
            + '<div class="stock-company-desc-skeleton" aria-hidden="true">'
            + '<span class="progressive-skeleton-bar progressive-desc-bar"></span>'
            + '</div>'
            + '<div class="rec-section-wrap">'
            + '<div class="rec-section rec-section-loading" role="status" aria-live="polite">'
            + '<div class="rec-section-header">'
            + '<div class="rec-section-title">Time Horizon Recommendations</div>'
            + '<span class="progressive-loading-pill">Analyzing…</span>'
            + '</div>'
            + '<div class="horizon-btn-row">'
            + horizonSkeletonRowsHtml
            + '</div>'
            + '</div>'
            + '</div>'
            + '<div class="analysis-main-split has-tech-setup">'
            + '<div class="chart-section">'
            + `<div class="perf-bar chart-header-bar ${perfClass}">`
            + `<span class="chart-delta" id="delta_${chartId}">`
            + `<b class="chart-delta-period">${activeLabel}:</b> `
            + deltaValueHtml
            + '</span>'
            + '<div class="period-control" role="group" aria-label="Chart timeframe">'
            + periodButtonsHtml
            + '</div>'
            + `<button type="button" class="toggle-chart-btn" data-action="toggle-chart" data-chart-id="${chartId}" data-ticker="${escapedTicker}" aria-expanded="true" aria-controls="${chartId}">`
            + `<span id="btn_${chartId}">Hide ▴</span>`
            + '</button>'
            + '</div>'
            + `<div id="${chartId}" class="chart-container" data-auto-init="true" data-ticker="${escapedTicker}" data-default-period="${activePeriod}"${initialAttr}>`
            + `<canvas id="canvas_${chartId}" class="chart-canvas"></canvas>`
            + `<div id="loading_${chartId}" class="chart-loading" style="display:${loadingDisplay};">Loading chart...</div>`
            + '</div>'
            + '</div>'
            + '<section class="tech-setup-strip tech-setup-skeleton" aria-busy="true" aria-label="Loading technical setup">'
            + '<div class="tech-setup-header">'
            + '<div class="tech-setup-header-left">'
            + '<span class="tech-setup-kicker">Technical Setup</span>'
            + '<span class="progressive-skeleton-bar tech-skel-badge"></span>'
            + '</div>'
            + '</div>'
            + '<div class="tech-skel-takeaway" aria-hidden="true">'
            + '<span class="progressive-skeleton-bar progressive-body-bar"></span>'
            + '<span class="progressive-skeleton-bar progressive-body-bar short"></span>'
            + '</div>'
            + '<div class="tech-levels-grid">'
            + techLevelSkeletonsHtml
            + '</div>'
            + '</section>'
            + '</div>'
            + '<div class="progressive-analysis-sections" aria-busy="true" role="status" aria-live="polite">'
            + '<div class="progressive-status-line">'
            + '<span class="progressive-status-dot" aria-hidden="true"></span>'
            + `<span>Analyzing fundamentals, technicals &amp; sentiment for ${escapedTicker}…</span>`
            + '</div>'
            + '<div class="progressive-tabs-skeleton" aria-hidden="true">'
            + '<span class="progressive-skeleton-bar progressive-tab-pill"></span>'
            + '<span class="progressive-skeleton-bar progressive-tab-pill"></span>'
            + '<span class="progressive-skeleton-bar progressive-tab-pill"></span>'
            + '<span class="progressive-skeleton-bar progressive-tab-pill"></span>'
            + '</div>'
            + '</div>'
            + '</div>'
        );
    };

    function parseIncomingAnalysisCard(finalAnalysisHtml) {
        if (!finalAnalysisHtml || typeof finalAnalysisHtml !== 'string') return null;
        if (typeof document === 'undefined' || typeof document.createElement !== 'function') return null;
        const wrapper = document.createElement('div');
        wrapper.innerHTML = finalAnalysisHtml;
        return wrapper.querySelector('.analysis-block.stock-card');
    }

    function extractLevelsFromChartDiv(chartDiv) {
        if (!chartDiv) return null;
        if (typeof readInitialChartData === 'function') {
            const parsed = readInitialChartData(chartDiv);
            if (parsed && parsed.levels) return parsed.levels;
        }
        const raw = typeof chartDiv.getAttribute === 'function'
            ? (chartDiv.getAttribute('data-initial-chart') || '').trim()
            : '';
        if (!raw) return null;
        try {
            const parsed = JSON.parse(raw);
            if (parsed && parsed.levels) {
                return typeof sanitizeChartLevels === 'function'
                    ? sanitizeChartLevels(parsed.levels)
                    : parsed.levels;
            }
        } catch (_) {
            return null;
        }
        return null;
    }

    window.hydrateProgressiveAnalysisCard = function hydrateProgressiveAnalysisCard(cardEl, finalAnalysisHtml) {
        if (!cardEl || !finalAnalysisHtml) return false;
        const incomingCard = parseIncomingAnalysisCard(finalAnalysisHtml);
        if (!incomingCard) return false;

        // 1. Update ticker attribute if refined by backend resolution
        const incomingTicker = incomingCard.getAttribute('data-ticker');
        if (incomingTicker) {
            cardEl.setAttribute('data-ticker', incomingTicker);
        }

        // 2. Replace header (logo, full company name, live price + prev close tooltip)
        const existingHeader = cardEl.querySelector('.stock-card-header');
        const incomingHeader = incomingCard.querySelector('.stock-card-header');
        if (existingHeader && incomingHeader) {
            existingHeader.replaceWith(incomingHeader);
        }

        // 3. Replace company description skeleton with actual description (if any)
        const descSkeleton = cardEl.querySelector('.stock-company-desc-skeleton');
        const incomingDesc = incomingCard.querySelector('.stock-company-desc-wrap')
            || incomingCard.querySelector('.stock-company-desc');
        if (descSkeleton) {
            if (incomingDesc) {
                descSkeleton.replaceWith(incomingDesc);
            } else {
                descSkeleton.remove();
            }
        }

        // 4. Preserve live chart & attach newly computed technical reference levels
        const existingChartDiv = cardEl.querySelector('.chart-container');
        const incomingChartDiv = incomingCard.querySelector('.chart-container');
        if (existingChartDiv && incomingChartDiv) {
            const levels = extractLevelsFromChartDiv(incomingChartDiv);
            const chartId = existingChartDiv.id;
            if (levels && chartId) {
                const overlayMap = window.chartOverlayState;
                if (overlayMap && typeof overlayMap.get === 'function') {
                    const prev = overlayMap.get(chartId) || {};
                    overlayMap.set(chartId, { ...prev, levels });
                }
                if (typeof ensureLevelsToggleButton === 'function') {
                    ensureLevelsToggleButton(existingChartDiv, levels);
                }
            }

            // If live chart failed to load earlier, fall back to the server's initial payload
            const instances = window.chartInstances;
            const hasMountedChart = Boolean(instances && chartId && instances.has(chartId));
            if (!hasMountedChart) {
                const incomingInitial = incomingChartDiv.getAttribute('data-initial-chart');
                if (incomingInitial) {
                    existingChartDiv.setAttribute('data-initial-chart', incomingInitial);
                    if (typeof mountChartContainer === 'function') {
                        mountChartContainer(existingChartDiv);
                    }
                }
            }
        }

        // 5. Replace Outlook ribbon (.rec-section-wrap) above .analysis-main-split & insert .horizon-panels
        const existingRecWrap = cardEl.querySelector('.rec-section-wrap');
        const incomingRecWrap = incomingCard.querySelector('.rec-section-wrap');
        const incomingHorizonPanels = incomingCard.querySelector('.horizon-panels');
        const existingHorizonPanels = cardEl.querySelector('.horizon-panels');
        if (existingHorizonPanels) {
            existingHorizonPanels.remove();
        }
        if (existingRecWrap && incomingRecWrap) {
            existingRecWrap.replaceWith(incomingRecWrap);
            if (incomingHorizonPanels && typeof incomingRecWrap.insertAdjacentElement === 'function') {
                incomingRecWrap.insertAdjacentElement('afterend', incomingHorizonPanels);
            }
        } else if (existingRecWrap && !incomingRecWrap) {
            existingRecWrap.remove();
        }

        // 6. Replace Technical Setup skeleton inside .analysis-main-split
        const existingSplit = cardEl.querySelector('.analysis-main-split');
        const incomingSplit = incomingCard.querySelector('.analysis-main-split');
        if (existingSplit && incomingSplit) {
            const existingTechStrip = existingSplit.querySelector('.tech-setup-strip');
            const incomingTechStrip = incomingSplit.querySelector('.tech-setup-strip');
            if (incomingTechStrip) {
                if (existingTechStrip) {
                    existingTechStrip.replaceWith(incomingTechStrip);
                } else {
                    existingSplit.appendChild(incomingTechStrip);
                }
                if (existingSplit.classList) {
                    existingSplit.classList.add('has-tech-setup');
                }
            } else {
                if (existingTechStrip) {
                    existingTechStrip.remove();
                }
                if (existingSplit.classList) {
                    existingSplit.classList.remove('has-tech-setup');
                }
            }
        }

        // 7. Remove progressive footer skeleton and append .detail-tabs-section & remaining siblings
        const progressiveSections = cardEl.querySelector('.progressive-analysis-sections');
        if (progressiveSections) {
            progressiveSections.remove();
        }

        if (incomingSplit) {
            let sibling = incomingSplit.nextElementSibling;
            while (sibling) {
                const next = sibling.nextElementSibling;
                cardEl.appendChild(sibling);
                sibling = next;
            }
        }

        // 8. Mark hydrated
        if (cardEl.classList) {
            cardEl.classList.remove('is-loading-analysis');
            cardEl.classList.add('analysis-hydrated');
        }
        cardEl.removeAttribute('data-progressive-id');

        // 8. Re-render chart at full crisp DPI if container width changed during hydration
        if (existingChartDiv && existingChartDiv.id && typeof renderChart === 'function') {
            const chartId = existingChartDiv.id;
            const raf = typeof requestAnimationFrame === 'function'
                ? requestAnimationFrame
                : (fn) => setTimeout(fn, 0);
            raf(() => {
                const state = window.chartOverlayState && window.chartOverlayState.get(chartId);
                const canvasEl = document.getElementById('canvas_' + chartId);
                if (!state || !Array.isArray(state.dates) || !state.dates.length || !canvasEl) return;
                const containerW = existingChartDiv.clientWidth ? existingChartDiv.clientWidth - 20 : 0;
                const dpr = (typeof window !== 'undefined' && window.devicePixelRatio) || 1;
                const logicalW = canvasEl.width / dpr;
                if (containerW >= 200 && Math.abs(containerW - logicalW) > 4) {
                    renderChart(chartId, state.dates, state.prices, state.period || '1d', 0, state.volumes || []);
                }
            });
        }

        return true;
    };

    window.failProgressiveAnalysisCard = function failProgressiveAnalysisCard(cardEl, message, options) {
        if (!cardEl) return false;
        const opts = options || {};
        const text = escapeHtml(message || 'Unable to load full analysis.');
        const toneClass = opts.isAborted ? 'progressive-notice-muted' : 'progressive-notice-error';

        const descSkeleton = cardEl.querySelector('.stock-company-desc-skeleton');
        if (descSkeleton) descSkeleton.remove();

        const recWrap = cardEl.querySelector('.rec-section-wrap');
        if (recWrap) {
            recWrap.innerHTML = (
                '<div class="rec-section">'
                + '<div class="rec-section-header">'
                + '<div class="rec-section-title">Time Horizon Recommendations</div>'
                + '</div>'
                + `<p class="progressive-notice ${toneClass}">${text}</p>`
                + '</div>'
            );
        }

        const techSkeleton = cardEl.querySelector('.tech-setup-strip.tech-setup-skeleton');
        if (techSkeleton) techSkeleton.remove();

        const splitEl = cardEl.querySelector('.analysis-main-split');
        if (splitEl && splitEl.classList) {
            splitEl.classList.remove('has-tech-setup');
        }

        const progressiveSections = cardEl.querySelector('.progressive-analysis-sections');
        if (progressiveSections) {
            progressiveSections.remove();
        }

        if (cardEl.classList) {
            cardEl.classList.remove('is-loading-analysis');
        }
        cardEl.removeAttribute('data-progressive-id');
        return true;
    };

    window.destroyCardCharts = function destroyCardCharts(rootEl) {
        if (!rootEl || typeof rootEl.querySelectorAll !== 'function') return;
        const instances = window.chartInstances;
        const overlays = window.chartOverlayState;
        rootEl.querySelectorAll('.chart-container[id]').forEach(chartDiv => {
            const chartId = chartDiv.id;
            if (!chartId) return;
            if (instances && instances.has(chartId)) {
                try {
                    const inst = instances.get(chartId);
                    if (inst && typeof inst.destroy === 'function') inst.destroy();
                } catch (_) {
                    // ignore
                }
                instances.delete(chartId);
            }
            if (overlays && overlays.has(chartId)) {
                overlays.delete(chartId);
            }
        });
    };
})();
