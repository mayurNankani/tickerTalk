        // ===================================================================
        // Application State
        // ===================================================================
        const state = {
            chatHistory: [],
            isLoading: false,
            requestController: null
        };

        // ===================================================================
        // DOM Elements
        // ===================================================================
        const elements = {
            chatForm: document.getElementById('chatForm'),
            chatInput: document.getElementById('chatInput'),
            chatOutput: document.getElementById('chatOutput'),
            modelSelect: document.getElementById('modelSelect'),
            resetBtn: document.getElementById('resetBtn'),
            stopBtn: document.getElementById('stopBtn')
        };

        // ===================================================================
        // Utility Functions
        // ===================================================================
        // Keep client history capped to avoid growing the request payload
        const utils = {
            scrollToBottom() {
                requestAnimationFrame(() => {
                    window.scrollTo({
                        top: document.body.scrollHeight,
                        behavior: 'smooth'
                    });
                });
            },

            formatMessage(role, content) {
                const isUser = role === 'user';
                const label = isUser ? 'You' : 'TickerTalk';
                const messageClass = isUser ? 'user' : 'agent';
                const avatarClass = isUser ? 'user-avatar' : 'agent-avatar';
                const avatarText = isUser ? 'Y' : 'T';

                let processed = (content || '').replace(/\r\n/g, '\n');

                // Always convert inline markdown to HTML (works alongside any existing HTML tags)
                processed = processed
                    .replace(/\*\*\*(.+?)\*\*\*/g, '<strong><em>$1</em></strong>')
                    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
                    .replace(/\*(?!\s)([^*\n]+?)\*/g, '<em>$1</em>'); // exclude bullet * (always followed by space)

                // If the content now contains block-level HTML elements, render as-is
                // (the LLM already structured it). Only do our own block parsing for plain text.
                const hasBlockHtml = /<(br|p|ul|ol|li|div|h[1-6]|blockquote)[\s>]/i.test(processed);

                if (!hasBlockHtml) {
                    // Convert unordered list markers (- or *) at line starts into <ul>
                    const lines = processed.split('\n');
                    let i = 0;
                    const out = [];
                    while (i < lines.length) {
                        const line = lines[i].trim();
                        // Ordered list (e.g., "1. item")
                        if (/^\d+\.\s+/.test(line)) {
                            out.push('<ol>');
                            while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
                                const itemText = lines[i].replace(/^\s*\d+\.\s+/, '').trim();
                                out.push(`<li>${itemText}</li>`);
                                i++;
                            }
                            out.push('</ol>');
                            continue;
                        }

                        // Unordered list
                        if (/^[\-*+]\s+/.test(line)) {
                            out.push('<ul>');
                            while (i < lines.length && /^[\s\-*+]+\s+/.test(lines[i])) {
                                const itemText = lines[i].replace(/^[\s\-*+]+\s+/, '').trim();
                                out.push(`<li>${itemText}</li>`);
                                i++;
                            }
                            out.push('</ul>');
                            continue;
                        }

                        // Normal paragraph line: convert single newlines to <br>
                        if (line === '') {
                            out.push('<br>');
                        } else {
                            out.push(line);
                        }

                        i++;
                    }

                    // Join with spaces but preserve explicit <br> and list markup
                    processed = out.join('\n');
                    // Preserve double-newlines as paragraph breaks, then convert singles
                    processed = processed.replace(/\n{2,}/g, '<br><br>');
                    processed = processed.replace(/\n/g, '<br>');
                    // Collapse 3+ consecutive <br> to two (paragraph gap)
                    processed = processed.replace(/(<br\s*\/? >\s*){3,}/gi, '<br><br>');
                } else {
                    // Has block HTML — preserve double breaks, collapse excess
                    processed = processed.replace(/\n{2,}/g, '<br><br>');
                    processed = processed.replace(/(<br\s*\/? >\s*){3,}/gi, '<br><br>');
                } // end !hasBlockHtml

                return `
                    <div class="message ${isUser ? 'user' : ''}">
                        <div class="avatar ${avatarClass}">${avatarText}</div>
                        <div class="message-body">
                            <div class="message-label">${label}</div>
                            <div class="message-content ${messageClass}">${processed}</div>
                        </div>
                    </div>
                `;
            },

            showLoading() {
                const loadingHtml = `
                    <div class="message" id="loadingMsg">
                        <div class="avatar agent-avatar">T</div>
                        <div class="message-body">
                            <div class="message-label">TickerTalk</div>
                            <div class="message-content agent">
                                <div class="thinking-dots"><span></span><span></span><span></span></div>
                            </div>
                        </div>
                    </div>
                `;
                elements.chatOutput.insertAdjacentHTML('beforeend', loadingHtml);
                this.scrollToBottom();
            },

            removeLoading() {
                const loadingMsg = document.getElementById('loadingMsg');
                if (loadingMsg) loadingMsg.remove();
            },

            clearEmptyState() {
                const emptyState = elements.chatOutput.querySelector('.empty-state');
                if (emptyState) {
                    emptyState.remove();
                }
            },

            renderAnalysisReply(reply) {
                const parsed = this.parseAnalysisJson(reply);
                if (!parsed) return null;

                const recs = parsed.recommendations || {};
                const labelClassMap = {
                    'STRONG BUY': 'badge-strong-buy',
                    'BUY': 'badge-buy',
                    'HOLD': 'badge-hold',
                    'SELL': 'badge-sell',
                    'STRONG SELL': 'badge-sell'
                };
                const iconMap = {
                    'STRONG BUY': '▲▲',
                    'BUY': '▲',
                    'HOLD': '◆',
                    'SELL': '▼',
                    'STRONG SELL': '▼▼'
                };

                const badge = (label) => {
                    const normalized = (label || 'N/A').toUpperCase();
                    const cls = labelClassMap[normalized] || 'badge-na';
                    const icon = iconMap[normalized] || '—';
                    return `<span class="badge ${cls}">${icon} ${normalized}</span>`;
                };

                const row = (title, data, showBadge = true) => {
                    const label = data?.label || 'N/A';
                    const summary = data?.summary || '';
                    return `
                        <div class="rec-row">
                            <div>
                                <div class="rec-label">${title}</div>
                                <div class="stock-price-line">${summary}</div>
                            </div>
                            ${showBadge ? badge(label) : ''}
                        </div>
                    `;
                };

                const quotePrice = parsed.price == null ? 'N/A' : `$${Number(parsed.price).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
                const ticker = parsed.ticker || 'N/A';
                const companyName = parsed.company_name || ticker;

                return {
                    ticker,
                    html: `
                        <div class="stock-card">
                            <div class="stock-card-header">
                                <div>
                                    <div class="stock-name">${companyName}<span class="stock-ticker-badge">${ticker}</span></div>
                                    <div class="stock-price-line">${quotePrice} ${parsed.currency || ''}</div>
                                </div>
                            </div>
                            <div class="rec-section">
                                <div class="rec-section-title">Time Horizon Recommendations</div>
                                ${row('Short-term (1 week)', recs.short_term)}
                                ${row('Medium-term (3 months)', recs.medium_term)}
                                ${row('Long-term (6-12 months)', recs.long_term)}
                            </div>
                            <div class="rec-section">
                                <div class="rec-section-title">Component Summary</div>
                                ${row('Fundamental', recs.fundamental, false)}
                                ${row('Technical', recs.technical, false)}
                                ${row('Sentiment', recs.sentiment, false)}
                            </div>
                            <p>Rule-based signals, not backtested and not personalized investment advice.</p>
                        </div>
                    `
                };
            },

            parseAnalysisJson(reply) {
                if (typeof reply !== 'string') return null;
                const trimmed = reply.trim();
                if (!trimmed.startsWith('{') || !trimmed.endsWith('}')) return null;
                try {
                    const parsed = JSON.parse(trimmed);
                    if (parsed && typeof parsed === 'object' && parsed.ticker && parsed.recommendations) {
                        return parsed;
                    }
                } catch (e) {
                    return null;
                }
                return null;
            }
        };

        // ===================================================================
        // Chat Functions
        // ===================================================================
        const chat = {
            async sendMessage(userMessage) {
                // Add user message to history and UI
                state.chatHistory.push({ role: 'user', content: userMessage });
                utils.clearEmptyState();
                elements.chatOutput.insertAdjacentHTML('beforeend', utils.formatMessage('user', userMessage));
                
                // Show loading state
                state.isLoading = true;
                state.requestController = new AbortController();
                utils.showLoading();
                elements.chatInput.disabled = true;
                elements.stopBtn.disabled = false;
                
                try {
                    // Call API
                    const response = await fetch('/chat', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        signal: state.requestController.signal,
                        body: JSON.stringify({
                            history: state.chatHistory.slice(-MAX_CLIENT_HISTORY),
                            model: elements.modelSelect.value
                        })
                    });

                    if (!response.ok) {
                        throw new Error('Network response was not ok');
                    }

                    const data = await response.json();
                    
                    // Remove loading
                    utils.removeLoading();

                    const analysisFromReply = data.analysis_html ? null : utils.renderAnalysisReply(data.reply);

                    // Render tool-usage chips (displayed only, not stored in history)
                    if (data.tool_updates && data.tool_updates.length > 0) {
                        const chipsHtml = data.tool_updates.map(t =>
                            `<div class="tool-chip">${t}</div>`
                        ).join('');
                        elements.chatOutput.insertAdjacentHTML(
                            'beforeend',
                            `<div class="tool-chips-row">${chipsHtml}</div>`
                        );
                    }

                    // If a full analysis block was returned, render it as the main card
                    if (data.analysis_html || analysisFromReply) {
                        const analysisHtml = data.analysis_html || analysisFromReply.html;
                        elements.chatOutput.insertAdjacentHTML('beforeend',
                            `<div class="message">
                                <div class="avatar agent-avatar">T</div>
                                <div class="message-body">
                                    <div class="message-label">TickerTalk</div>
                                    <div class="message-content agent">${analysisHtml}</div>
                                </div>
                            </div>`
                        );
                    }

                    // Render the conversational reply — skip if the analysis card already is the response
                    if (data.reply && !data.analysis_html && !analysisFromReply) {
                        state.chatHistory.push({ role: 'assistant', content: data.reply });
                        elements.chatOutput.insertAdjacentHTML('beforeend', utils.formatMessage('assistant', data.reply));
                    } else if (data.reply) {
                        // Show companion reply when it includes source links; otherwise avoid duplicate bubbles.
                        const hasLinkContent = /<a\s+href=|<b>Sources:<\/b>/i.test(data.reply);
                        if (!analysisFromReply && data.analysis_html && hasLinkContent) {
                            state.chatHistory.push({ role: 'assistant', content: data.reply });
                            elements.chatOutput.insertAdjacentHTML('beforeend', utils.formatMessage('assistant', data.reply));
                        } else {
                            state.chatHistory.push({ role: 'assistant', content: analysisFromReply ? `I ran a full analysis for ${analysisFromReply.ticker}.` : data.reply });
                        }
                    } else if (!data.analysis_html && !analysisFromReply) {
                        throw new Error('No reply received');
                    }
                } catch (error) {
                    if (error.name === 'AbortError') {
                        utils.removeLoading();
                        elements.chatOutput.insertAdjacentHTML('beforeend', utils.formatMessage('assistant', '<span style="color: var(--text-2);">Processing stopped.</span>'));
                    } else {
                        console.error('Error:', error);
                        utils.removeLoading();
                        elements.chatOutput.insertAdjacentHTML(
                            'beforeend',
                            utils.formatMessage('assistant', `<span style="color: #e74c3c;">Sorry, something went wrong. Please try again.</span>`)
                        );
                    }
                } finally {
                    state.isLoading = false;
                    state.requestController = null;
                    elements.chatInput.disabled = false;
                    elements.stopBtn.disabled = true;
                    elements.chatInput.focus();
                    utils.scrollToBottom();
                }
            },

            stopProcessing() {
                if (state.requestController) {
                    state.requestController.abort();
                }
            },

            reset() {
                state.chatHistory = [];
                elements.chatOutput.innerHTML = `
                    <div class="empty-state">
                        <div class="hero-icon">
                            <svg width="72" height="72" viewBox="0 0 72 72" fill="none" xmlns="http://www.w3.org/2000/svg">
                                <rect width="72" height="72" rx="18" fill="rgba(20,184,166,0.1)"/>
                                <polyline points="14,52 26,34 36,42 48,24 58,30" stroke="#14b8a6" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
                                <circle cx="58" cy="30" r="3.5" fill="#14b8a6"/>
                            </svg>
                        </div>
                        <h2>Welcome to TickerTalk</h2>
                        <p>Real-time stock analysis powered by AI. Ask about any company.</p>
                        <div class="example-chips">
                            <button class="example-chip" onclick="useExample(this)">Analyse Apple</button>
                            <button class="example-chip" onclick="useExample(this)">How is Tesla doing?</button>
                            <button class="example-chip" onclick="useExample(this)">Give me a NVIDIA report</button>
                        </div>
                    </div>
                `;
                elements.chatInput.value = '';
                elements.chatInput.focus();
            }
        };

        // ===================================================================
        // Event Listeners
        // ===================================================================
        // Parse index-like strings into symbol/friendly
        function parseIndexRaw(raw) {
            const r = (raw || '').trim();
            if (!r) return null;
            let symbol = r;
            let friendly = r;

            if (r.toLowerCase().startsWith('index:')) {
                const payload = r.slice(6).trim();
                return parseIndexRaw(payload);
            }

            if (r.includes('|')) {
                const parts = r.split('|').map(s => s.trim()).filter(Boolean);
                if (parts.length >= 2) {
                    if (parts[0].startsWith('^') || /^[A-Z0-9\.]{1,6}$/.test(parts[0])) {
                        symbol = parts[0]; friendly = parts[1];
                    } else {
                        symbol = parts[1]; friendly = parts[0];
                    }
                    return { symbol, friendly };
                }
            }

            // Friendly (SYMBOL)
            const m = r.match(/\(([^)]+)\)/);
            if (m) {
                const inner = m[1].trim();
                if (inner.startsWith('^') || /^[A-Z0-9\.]{1,6}$/.test(inner)) {
                    symbol = inner;
                    friendly = r.replace(/\s*\([^)]+\)/, '').trim();
                    return { symbol, friendly };
                }
            }

            const m2 = r.match(/(\^[A-Z0-9\.]+)/);
            if (m2) {
                symbol = m2[1];
                friendly = r.replace(m2[0], '').trim() || symbol;
                return { symbol, friendly };
            }

            if (/^\^[A-Z0-9\.]{1,6}$/.test(r)) {
                return { symbol: r, friendly: r };
            }

            // Fuzzy friendly-name matching against known suggestions (e.g. "S&P 500")
            try {
                if (typeof INDEX_SUGGESTIONS !== 'undefined' && Array.isArray(INDEX_SUGGESTIONS)) {
                    const q = r.toLowerCase();
                    // prefer exact friendly match first
                    for (const it of INDEX_SUGGESTIONS) {
                        const parts = it.split('|');
                        const sym = (parts[0] || '').trim();
                        const friendlyName = (parts[1] || '').trim();
                        if (!friendlyName) continue;
                        if (friendlyName.toLowerCase() === q) {
                            return { symbol: sym, friendly: friendlyName };
                        }
                    }
                    // then substring match in friendly name
                    for (const it of INDEX_SUGGESTIONS) {
                        const parts = it.split('|');
                        const sym = (parts[0] || '').trim();
                        const friendlyName = (parts[1] || '').trim();
                        if (!friendlyName) continue;
                        if (friendlyName.toLowerCase().includes(q)) {
                            return { symbol: sym, friendly: friendlyName };
                        }
                    }
                    // fallback: symbol match
                    for (const it of INDEX_SUGGESTIONS) {
                        const parts = it.split('|');
                        const sym = (parts[0] || '').trim();
                        if (sym.toLowerCase() === q || sym.toLowerCase() === ('^' + q)) {
                            return { symbol: sym, friendly: sym };
                        }
                    }
                }
            } catch (e) {
                // ignore matching errors
            }

            return null;
        }

        // ===================================================================
        // Chart handling — global functions called via onclick attributes
        // ===================================================================
        const chartInstances = new Map();

        window.toggleChart = async function(btn) {
            const chartId = btn.getAttribute('data-chart-id');
            const ticker = btn.getAttribute('data-ticker');
            const chartDiv = document.getElementById(chartId);
            const btnText = document.getElementById('btn_' + chartId);

            if (!chartDiv) return;

            const isHidden = chartDiv.style.display === 'none' || chartDiv.style.display === '';
            if (isHidden) {
                chartDiv.style.display = 'block';
                if (btnText) btnText.textContent = 'Hide Chart ▲';
                if (!chartInstances.has(chartId)) {
                    const defaultBtn = chartDiv.querySelector('.period-btn.active') || chartDiv.querySelector('.period-btn[data-period="1mo"]');
                    const period = defaultBtn ? defaultBtn.getAttribute('data-period') : '1mo';
                    await loadChartData(chartId, ticker, period, defaultBtn);
                }
            } else {
                chartDiv.style.display = 'none';
                if (btnText) btnText.textContent = 'Chart';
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
                if (loading) loading.style.display = 'block';
                if (canvas) canvas.style.display = 'none';

                const resp = await fetch(`/api/price-history?ticker=${encodeURIComponent(ticker)}&period=${encodeURIComponent(period)}`);
                const data = await resp.json();

                if (data && data.dates && data.prices) {
                    // sanitize arrays to avoid undefined labels/values
                    const safeDates = data.dates.map(d => (d == null ? '' : String(d)));
                    const safePrices = data.prices.map(p => (p == null ? null : Number(p)));
                    renderChart(chartId, safeDates, safePrices, period, 0);

                    // update active button styles
                    const parent = document.getElementById(chartId);
                    if (parent) {
                        parent.querySelectorAll('.period-btn').forEach(btn => {
                            btn.classList.remove('active');
                        });
                        if (triggeringBtn) {
                            triggeringBtn.classList.add('active');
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

        function renderChart(chartId, dates, prices, period, attempt = 0) {
            try {
                const canvasEl = document.getElementById('canvas_' + chartId);
                if (!canvasEl) return;

                const ctx = canvasEl.getContext('2d');

                if (chartInstances.has(chartId)) {
                    const inst = chartInstances.get(chartId);
                    try { inst.destroy(); } catch (e) { /* ignore */ }
                    chartInstances.delete(chartId);
                }

                // Enforce fixed pixel height on the canvas and its container to avoid
                // Chart.js responsive growth when re-rendering repeatedly.
                const container = document.getElementById(chartId);
                if (container) {
                    container.style.height = '270px'; // includes some padding for controls
                }

                // Ensure the canvas has a fixed drawing height and a sensible width.
                canvasEl.style.height = '250px';
                canvasEl.style.maxHeight = '250px';
                // compute width robustly (fall back to container bounding rect)
                let measured = 0;
                try {
                    measured = canvasEl.clientWidth || (container && container.getBoundingClientRect && Math.floor(container.getBoundingClientRect().width)) || 0;
                    // If measured width is tiny (element hidden), retry a few times after showing
                    if (measured < 200 && attempt < 3) {
                        // schedule a short retry to allow layout to settle
                        return setTimeout(() => renderChart(chartId, dates, prices, period, attempt + 1), 60);
                    }
                    if (measured < 200) measured = 600;
                    canvasEl.width = Math.max(200, Math.floor(measured));
                } catch (e) {
                    canvasEl.width = 600;
                }
                canvasEl.height = 250;

                const isDark = document.documentElement.getAttribute('data-theme') !== 'light';
                const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
                const tickColor = isDark ? '#64748b' : '#94a3b8';

                const color = prices[prices.length - 1] >= prices[0] ? '#10b981' : '#ef4444';

                const newChart = new Chart(ctx, {
                    type: 'line',
                    data: {
                        labels: dates,
                        datasets: [{
                            label: '',
                            data: prices,
                            borderColor: color,
                            backgroundColor: color + '18',
                            borderWidth: 2,
                            fill: true,
                            tension: 0.4,
                            pointRadius: period === '1d' ? 2 : 0,
                            pointHoverRadius: 5
                        }]
                    },
                    options: {
                        responsive: false,
                        maintainAspectRatio: false,
                        plugins: {
                            legend: { display: false },
                            tooltip: {
                                mode: 'index',
                                intersect: false,
                                backgroundColor: isDark ? 'rgba(26,29,39,0.95)' : 'rgba(255,255,255,0.98)',
                                titleColor: isDark ? '#f1f5f9' : '#0f172a',
                                bodyColor: isDark ? '#94a3b8' : '#475569',
                                borderColor: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)',
                                borderWidth: 1,
                                callbacks: {
                                    // Safely format the tooltip title (x-axis label)
                                    title: (items) => {
                                        try {
                                            if (!items || !items.length) return '';
                                            const label = items[0].label;
                                            return (label == null) ? '' : String(label);
                                        } catch (e) { return ''; }
                                    },
                                    label: (context) => {
                                        try {
                                            const y = context.parsed && context.parsed.y;
                                            return (y == null) ? '' : '$' + Number(y).toFixed(2);
                                        } catch (e) { return ''; }
                                    }
                                }
                            }
                        },
                        scales: {
                            y: {
                                beginAtZero: false,
                                grid: { color: gridColor },
                                ticks: {
                                    color: tickColor,
                                    callback: (value) => '$' + value.toFixed(2)
                                }
                            },
                            x: {
                                grid: { color: gridColor },
                                ticks: {
                                    color: tickColor,
                                    maxRotation: 45,
                                    minRotation: 45,
                                    maxTicksLimit: period === '1d' ? 10 : (period === '5d' ? 5 : 8),
                                    // Strip time portion from x-axis labels (show date only)
                                    callback: function(value) {
                                        // value is the tick value (string label)
                                        if (typeof value === 'string' && value.indexOf(' ') !== -1) {
                                            return value.split(' ')[0];
                                        }
                                        return value;
                                    }
                                }
                            }
                        },
                        interaction: {
                            mode: 'nearest',
                            axis: 'x',
                            intersect: false
                        }
                    }
                });

                chartInstances.set(chartId, newChart);
            } catch (err) {
                console.error('Error rendering chart:', err);
            }
        }

// ===================================================================
// Local paper-trading dashboard
// ===================================================================
(() => {
    const root = document.getElementById('paperDashboard');
    if (!root || !document.body.classList.contains('paper-page')) return;

    const API = '/api/paper-trading';
    const POLL_INTERVAL_MS = 30000;
    const els = Object.fromEntries([
        'paperMode', 'paperAutomation', 'paperEntryStatus', 'paperVwapOverride', 'paperError', 'paperLoading', 'paperContent',
        'paperCash', 'paperEquity', 'paperRealized', 'paperUnrealized',
        'paperCollector', 'paperFeed', 'paperProvider', 'paperEntitlement',
        'paperLastBar', 'paperLastTrade', 'paperLastPaperTrade', 'paperMarket', 'paperGaps', 'paperStale',
        'paperCycle', 'paperNextCycle', 'paperNotChecked',
        'paperPhase', 'paperDays', 'paperTradingDays', 'paperClosedTrades',
        'paperStrategyVersion', 'paperLastEvaluation', 'paperEvaluationWarning', 'paperDataError',
        'paperCohortStatus', 'paperCohortReturn', 'paperCohortDrawdown', 'paperCohortTrades',
        'paperCohortTurnover', 'paperCohortAverageExposure', 'paperCohortCurrentExposure',
        'paperCohortStart', 'paperCohortEnd', 'paperCohortModified',
        'paperCohortModifiedReason', 'paperCashComparator', 'paperEqualWeightComparator',
        'paperEqualWeightCoverage', 'paperCohortCaution',
        'paperGuardrailStatus', 'paperDataLossHaltStatus', 'paperDataLossHalt', 'paperDailyStatus', 'paperDailyLoss', 'paperDailyBaseline',
        'paperWeeklyStatus', 'paperWeeklyLoss', 'paperWeeklyBaseline',
        'paperWatchCount', 'paperWatchForm', 'paperSymbol', 'paperSymbolOptions', 'paperAddSymbol',
        'paperWatchMessage', 'paperWatchlist', 'paperPositions', 'paperSignals',
        'paperTrades', 'paperUpdated'
    ].map(id => [id, document.getElementById(id)]));
    let latestDashboard = null;
    let requestInFlight = false;
    let actionInFlight = false;
    let refreshTimer = null;

    const number = value => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
        ? null : Number(value);
    const money = value => {
        const numeric = number(value);
        return numeric === null ? '—' : new Intl.NumberFormat(undefined, {
            style: 'currency', currency: 'USD'
        }).format(numeric);
    };
    const quantity = value => {
        const numeric = number(value);
        return numeric === null ? '—' : new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 }).format(numeric);
    };
    const readableText = value => {
        let text = String(value).replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
        if (String(value).includes('_') && text && text === text.toUpperCase()) {
            text = text.toLowerCase();
        }
        return text.replace(/^[a-z]/, character => character.toUpperCase());
    };
    const display = value => value === null || value === undefined || value === ''
        ? '—' : readableText(value);
    const percentage = value => {
        const numeric = number(value);
        return numeric === null ? '—' : `${new Intl.NumberFormat(undefined, {
            style: 'percent', maximumFractionDigits: 2
        }).format(numeric)}`;
    };
    const availableMoney = value => number(value) === null ? 'Not available' : money(value);
    const availablePercentage = value => number(value) === null ? 'Not available' : percentage(value);
    const timestamp = value => {
        if (!value) return '—';
        const date = new Date(value);
        return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
    };
    const setText = (element, value) => { if (element) element.textContent = value; };
    const setMoney = (element, value) => {
        setText(element, money(value));
        if (element) {
            const amount = number(value);
            element.classList.toggle('is-positive', amount !== null && amount > 0);
            element.classList.toggle('is-negative', amount !== null && amount < 0);
        }
    };
    const setError = message => {
        els.paperError.textContent = message ? readableText(message) : '';
        els.paperError.hidden = !message;
    };
    const cell = (row, value, className = '') => {
        const td = document.createElement('td');
        td.textContent = display(value);
        if (className) {
            td.className = className;
            if (className === 'paper-pnl') {
                const amount = number(value);
                if (amount > 0) td.classList.add('is-positive');
                if (amount < 0) td.classList.add('is-negative');
            }
        }
        row.appendChild(td);
        return td;
    };
    const fillRows = (tbody, items, emptyText, columns, renderItem) => {
        tbody.replaceChildren();
        if (!Array.isArray(items) || items.length === 0) {
            const row = document.createElement('tr');
            const td = cell(row, emptyText);
            td.colSpan = columns;
            tbody.appendChild(row);
            return;
        }
        items.forEach(item => {
            const row = document.createElement('tr');
            renderItem(row, item);
            tbody.appendChild(row);
        });
    };
    const activeCount = watchlist => (Array.isArray(watchlist) ? watchlist : [])
        .filter(item => item && item.active !== false).length;
    const isOutsideUniverse = item => {
        if (!item || typeof item !== 'object') return false;
        const status = String(item.universe_status || '').toLowerCase();
        return item.out_of_universe === true
            || item.outside_universe === true
            || item.in_universe === false
            || item.universe_eligible === false
            || item.supported_universe === false
            || item.in_supported_universe === false
            || ['out_of_universe', 'outside_universe', 'unsupported'].includes(status);
    };
    const supportedWatchlistSymbols = watchlist => [...new Set(
        (Array.isArray(watchlist) ? watchlist : [])
            .filter(item => item && !isOutsideUniverse(item) && typeof item.symbol === 'string')
            .map(item => item.symbol.trim().toUpperCase())
            .filter(symbol => /^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol))
    )].sort();
    const universeStatusText = item => isOutsideUniverse(item)
        ? 'Outside supported universe — legacy holding/status'
        : 'In dated supported universe';

    function renderGuardrailPeriod(elements, period, expectedLimit) {
        const status = period?.entry_halted === true || period?.status === 'entry halted'
            ? 'Entry halted'
            : period?.entry_halted === false || period?.status === 'active'
                ? 'Active'
                : 'Unknown';
        const baseline = number(period?.baseline_equity);
        const equity = number(period?.equity);
        const lossLimit = number(period?.loss_limit) ?? expectedLimit;
        let lossFraction = number(period?.loss_fraction);
        if (lossFraction === null && baseline !== null && baseline > 0 && equity !== null) {
            lossFraction = Math.max(0, (baseline - equity) / baseline);
        }
        const lossAmount = baseline !== null && lossFraction !== null
            ? baseline * lossFraction
            : null;
        const limitAmount = baseline !== null ? baseline * lossLimit : null;

        setText(elements.status, status);
        setText(elements.loss, lossFraction === null
            ? '—'
            : `${money(lossAmount)} (${percentage(lossFraction)}) · ${percentage(lossLimit)} limit${limitAmount === null ? '' : ` (${money(limitAmount)})`}`);
        setText(elements.baseline, baseline === null
            ? 'Not established'
            : `${money(baseline)}${period?.period ? ` · ${display(period.period)}` : ''}`);
        elements.status.classList.toggle('is-halted', status === 'Entry halted');
        elements.status.classList.toggle('is-active', status === 'Active');
    }

    function render(data) {
        const account = data.account || {};
        const feed = data.data || {};
        const evaluation = data.evaluation || {};
        const guardrails = data.risk_guardrails || evaluation.risk_guardrails || {};
        latestDashboard = data;

        const enabled = account.automation_enabled === true;
        els.paperVwapOverride.hidden = feed.vwap_disabled_today !== true;
        setText(els.paperVwapOverride, feed.vwap_disabled_today === true
            ? 'Today only: VWAP entry and exit rules are off. Stops, loss limits, and end-of-day exits remain active.'
            : '');
        const dataLossHaltEnabled = feed.data_loss_halt_enabled;
        if (typeof dataLossHaltEnabled === 'boolean') {
            setText(els.paperDataLossHaltStatus, dataLossHaltEnabled
                ? 'All-day data-loss halt: on.'
                : 'All-day data-loss halt: off. Lost updates will not stop new buys for the day.');
            els.paperDataLossHalt.textContent = dataLossHaltEnabled
                ? 'Turn off all-day data-loss halt'
                : 'Turn on all-day data-loss halt';
            els.paperDataLossHalt.disabled = actionInFlight;
        } else {
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            els.paperDataLossHalt.disabled = true;
        }
        els.paperMode.textContent = `${display(account.mode || 'Paper mode')} · ${enabled ? 'automation on' : 'automation off'}`;
        els.paperAutomation.textContent = enabled ? 'Pause new buys' : 'Resume new buys';
        els.paperAutomation.setAttribute('aria-pressed', String(enabled));
        els.paperAutomation.disabled = actionInFlight;
        if (!enabled) {
            setText(els.paperEntryStatus, 'New paper buys are paused.');
        } else if (feed.collector_running !== true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but the collector is not running.');
        } else if (feed.connected !== true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but the market feed is disconnected.');
        } else if (guardrails.entry_halted === true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but a risk or data guardrail has halted new entries.');
        } else {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled and the feed is connected. Trades still require an open market and qualifying data.');
        }

        setMoney(els.paperCash, account.cash);
        setMoney(els.paperEquity, account.equity);
        setMoney(els.paperRealized, account.realized_pnl);
        setMoney(els.paperUnrealized, account.unrealized_pnl);
        setMoney(document.getElementById('paperStartingCash'), account.starting_cash ?? 1000);

        setText(els.paperCollector, feed.collector_running === true ? 'Running' : feed.collector_running === false ? 'Stopped' : 'Unknown');
        setText(els.paperFeed, feed.connected === true ? 'Connected' : feed.connected === false ? 'Disconnected' : 'Unknown');
        setText(els.paperProvider, display(feed.provider));
        setText(els.paperEntitlement, feed.entitlement_note
            ? readableText(feed.entitlement_note)
            : 'Not reported — provider entitlement is not verified.');
        setText(els.paperLastBar, timestamp(feed.last_bar_at));
        setText(els.paperLastTrade, timestamp(feed.last_trade_at));
        setText(els.paperMarket, display(feed.market_status));
        setText(els.paperGaps, display(feed.gap_count));
        const stale = Array.isArray(feed.stale_symbols) ? feed.stale_symbols : [];
        setText(els.paperStale, stale.length ? stale.join(', ') : 'None reported');
        const cycle = data.cycle || {};
        setText(els.paperCycle, `${display(cycle.status_label)}${cycle.covered != null ? ` · ${cycle.covered} of ${activeCount(data.watchlist)} stocks current` : ''}${cycle.reason ? ` · ${cycle.reason}` : ''}`);
        setText(els.paperNextCycle, timestamp(cycle.next_at));
        setText(els.paperNotChecked, data.not_checked || 'Not checked: news, earnings dates, company financials, live bid-ask spread, trading halts, stock splits, unscheduled market closures.');
        setText(els.paperDataError, feed.error ? `Feed/collector issue: ${readableText(feed.error)}` : '');

        setText(els.paperPhase, display(evaluation.phase));
        setText(els.paperDays, display(evaluation.days_collected));
        setText(els.paperTradingDays, display(evaluation.trading_days_collected));
        setText(els.paperClosedTrades, `${display(evaluation.closed_trades)} / ${display(evaluation.target_closed_trades ?? 100)}`);
        setText(els.paperStrategyVersion, display(account.strategy_version));
        setText(els.paperLastEvaluation, timestamp(evaluation.last_persisted_evaluation_at));
        setText(els.paperEvaluationWarning, evaluation.warning
            ? readableText(evaluation.warning)
            : 'Strategy evaluation status is separate from collector, feed, entitlement, and data-quality status.');

        const metrics = evaluation.strategy_metrics && typeof evaluation.strategy_metrics === 'object'
            ? evaluation.strategy_metrics
            : {};
        const screeningTarget = metrics.screening_target || {};
        const cohortAvailable = metrics.available === true;
        if (cohortAvailable) {
            setText(els.paperCohortStatus, 'Frozen-cohort screening data available · simulated results, not proof of profitability.');
        } else if (evaluation.phase === 'operational_shakeout' || metrics.phase === 'operational_shakeout') {
            setText(els.paperCohortStatus, 'Operational shakeout — frozen-cohort metrics are not yet available.');
        } else {
            setText(els.paperCohortStatus, 'Frozen-cohort evaluation is not yet available; metrics may be awaiting a post-freeze observation.');
        }
        setText(els.paperCohortReturn, cohortAvailable
            ? availablePercentage(metrics.net_return)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortDrawdown, cohortAvailable
            ? `${availableMoney(metrics.max_drawdown)} · ${availablePercentage(metrics.max_drawdown_percent)}`
            : 'Not available — no measurable frozen period');
        const closedTrades = number(metrics.closed_trades);
        const closedTradeTarget = number(screeningTarget.closed_trades)
            ?? number(evaluation.target_closed_trades);
        setText(els.paperCohortTrades, closedTrades === null
            ? `Not available${closedTradeTarget === null ? '' : ` · target ${closedTradeTarget} (screening only)`}`
            : `${closedTrades}${closedTradeTarget === null ? '' : ` / ${closedTradeTarget} (screening target only)`}`);
        setText(els.paperCohortTurnover, cohortAvailable
            ? availableMoney(metrics.turnover)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortAverageExposure, cohortAvailable
            ? availableMoney(metrics.average_exposure)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortCurrentExposure, cohortAvailable
            ? availableMoney(metrics.current_exposure)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortStart, timestamp(metrics.start_at) === '—' ? 'Not available' : timestamp(metrics.start_at));
        setText(els.paperCohortEnd, timestamp(metrics.end_at) === '—' ? 'Not available' : timestamp(metrics.end_at));
        setText(els.paperCohortModified, typeof metrics.cohort_modified === 'boolean'
            ? (metrics.cohort_modified ? 'Yes' : 'No')
            : 'Not available');
        setText(els.paperCohortModifiedReason, metrics.cohort_modified === true
            ? (metrics.modified_reason ? readableText(metrics.modified_reason) : 'Reason not reported')
            : metrics.cohort_modified === false
                ? 'None reported'
                : 'Not available');

        const cashComparator = metrics.cash_comparator;
        setText(els.paperCashComparator, cashComparator
            ? availablePercentage(cashComparator.return)
            : 'Not available');
        const equalWeight = metrics.equal_weight_comparator;
        setText(els.paperEqualWeightComparator, equalWeight
            ? availablePercentage(equalWeight.return)
            : 'Not available');
        let coverageComplete = typeof equalWeight?.coverage_complete === 'boolean'
            ? equalWeight.coverage_complete
            : null;
        const coveredSymbols = number(equalWeight?.covered_symbols);
        const universeSize = number(equalWeight?.universe_size);
        if (coverageComplete === null && coveredSymbols !== null && universeSize !== null) {
            coverageComplete = coveredSymbols === universeSize;
        }
        let coverageText = 'Not available';
        if (coveredSymbols !== null && universeSize !== null) {
            coverageText = `${coveredSymbols} / ${universeSize} symbols · ${
                coverageComplete === true ? 'complete' : coverageComplete === false ? 'incomplete' : 'completeness unknown'
            }`;
        } else if (coverageComplete !== null) {
            coverageText = coverageComplete ? 'Complete' : 'Incomplete';
        }
        setText(els.paperEqualWeightCoverage, coverageText);

        const cohortCautions = [];
        if (metrics.cohort_modified === true) {
            cohortCautions.push(`Caution: this cohort was modified and is non-comparable. Reason: ${
                metrics.modified_reason ? readableText(metrics.modified_reason) : 'not reported'
            }.`);
        }
        if (coverageComplete === false) {
            cohortCautions.push(`Caution: equal-weight benchmark coverage is partial (${coveredSymbols ?? 'unknown'} of ${universeSize ?? 'unknown'} frozen-universe symbols); its return is not a complete-universe result.`);
        } else if (coverageComplete === null) {
            cohortCautions.push('Caution: equal-weight benchmark coverage completeness is unavailable; do not treat its return as a complete-universe result.');
        }
        setText(els.paperCohortCaution, cohortCautions.join(' '));
        els.paperCohortCaution.hidden = cohortCautions.length === 0;

        renderGuardrailPeriod({
            status: els.paperDailyStatus,
            loss: els.paperDailyLoss,
            baseline: els.paperDailyBaseline
        }, guardrails.daily, 0.01);
        renderGuardrailPeriod({
            status: els.paperWeeklyStatus,
            loss: els.paperWeeklyLoss,
            baseline: els.paperWeeklyBaseline
        }, guardrails.weekly, 0.02);
        const periodHaltStates = [guardrails.daily?.entry_halted, guardrails.weekly?.entry_halted];
        const reportedHalt = typeof guardrails.entry_halted === 'boolean'
            ? guardrails.entry_halted
            : typeof evaluation.entry_halted === 'boolean'
                ? evaluation.entry_halted
                : typeof account.entry_halted === 'boolean'
                    ? account.entry_halted
                    : periodHaltStates.some(value => value === true)
                        ? true
                        : periodHaltStates.every(value => value === false)
                            ? false
                            : null;
        const overallStatus = reportedHalt === true
            ? 'New entries halted'
            : reportedHalt === false
                ? 'No entry halt reported'
                : 'Status unavailable';
        setText(els.paperGuardrailStatus, overallStatus);
        els.paperGuardrailStatus.classList.toggle('is-halted', reportedHalt === true);
        els.paperGuardrailStatus.classList.toggle('is-active', reportedHalt === false);

        const watchlist = Array.isArray(data.watchlist) ? data.watchlist : [];
        const count = activeCount(watchlist);
        setText(els.paperWatchCount, `${count} / 50 active`);
        const symbolOptions = supportedWatchlistSymbols(watchlist);
        els.paperSymbolOptions.replaceChildren();
        symbolOptions.forEach(symbol => {
            const option = document.createElement('option');
            option.value = symbol;
            els.paperSymbolOptions.appendChild(option);
        });
        els.paperAddSymbol.disabled = actionInFlight || count >= 50 || symbolOptions.length === 0;
        fillRows(els.paperWatchlist, watchlist, 'No symbols in the watchlist.', 6, (row, item) => {
            cell(row, item.symbol);
            cell(row, money(item.last_price));
            cell(row, timestamp(item.last_bar_at));
            cell(row, item.source);
            cell(row, universeStatusText(item));
            const actionCell = document.createElement('td');
            if (item.active === false) {
                actionCell.textContent = 'Inactive';
            } else {
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'paper-button paper-button-small';
                remove.textContent = `Remove ${display(item.symbol)}`;
                remove.setAttribute('aria-label', `Remove ${display(item.symbol)} from watchlist`);
                remove.disabled = actionInFlight;
                remove.addEventListener('click', () => changeWatchlist(item.symbol, 'remove'));
                actionCell.appendChild(remove);
            }
            row.appendChild(actionCell);
        });

        fillRows(els.paperPositions, data.positions, 'No open positions.', 7, (row, item) => {
            cell(row, item.symbol);
            cell(row, quantity(item.quantity));
            cell(row, money(item.avg_entry_price));
            cell(row, money(item.market_price));
            cell(row, money(item.unrealized_pnl), 'paper-pnl');
            cell(row, money(item.stop_price));
            cell(row, Array.isArray(item.flags) && item.flags.length ? item.flags.map(flag => flag.message).join(' · ') : 'No flags from checks run');
        });
        const rankedSignals = Array.isArray(data.signals)
            ? [...data.signals].sort((a, b) => (number(a.rank) ?? Infinity) - (number(b.rank) ?? Infinity))
            : [];
        fillRows(els.paperSignals, rankedSignals, 'No signals available.', 7, (row, item) => {
            cell(row, item.rank);
            cell(row, item.symbol);
            cell(row, item.score);
            cell(row, item.label);
            cell(row, Array.isArray(item.flags) && item.flags.length ? item.flags.map(flag => flag.message).join(' · ') : 'No flags from checks run');
            cell(row, item.why);
            cell(row, timestamp(item.bar_at));
        });
        const recentTrades = Array.isArray(data.trades)
            ? [...data.trades].sort((a, b) => (new Date(b.created_at).getTime() || 0) - (new Date(a.created_at).getTime() || 0)).slice(0, 10)
            : [];
        setText(els.paperLastPaperTrade, recentTrades.length ? timestamp(recentTrades[0].created_at) : 'No paper trades yet');
        fillRows(els.paperTrades, recentTrades, 'No paper trades yet.', 8, (row, item) => {
            cell(row, timestamp(item.created_at));
            cell(row, item.symbol);
            cell(row, item.side);
            cell(row, quantity(item.quantity));
            cell(row, money(item.price));
            cell(row, money(item.fees));
            cell(row, money(item.slippage));
            cell(row, money(item.net_pnl), 'paper-pnl');
        });

        setText(els.paperUpdated, `Dashboard refreshed ${new Date().toLocaleTimeString()}. Updates every 30 seconds.`);
        els.paperContent.hidden = false;
        els.paperLoading.hidden = true;
        setError('');
    }

    async function fetchDashboard() {
        if (requestInFlight || document.hidden) return;
        requestInFlight = true;
        try {
            const response = await fetch(API, {
                headers: { Accept: 'application/json' },
                cache: 'no-store'
            });
            if (!response.ok) throw new Error(response.status === 404
                ? 'Paper-trading dashboard API is not available on this server yet.'
                : `Paper-trading dashboard request failed (HTTP ${response.status}).`);
            const result = await response.json();
            if (!result || typeof result !== 'object' || !result.account || !result.data) {
                throw new Error('Paper-trading API returned an unexpected response.');
            }
            render(result);
        } catch (error) {
            setError(`${error.message || 'Unable to load paper-trading dashboard.'} Chat remains available; dashboard data will be retried.`);
            setText(els.paperEntryStatus, 'Paper-buy status is unavailable. Dashboard data may be out of date.');
            els.paperAutomation.disabled = true;
            els.paperDataLossHalt.disabled = true;
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            latestDashboard = null;
            els.paperLoading.hidden = true;
        } finally {
            requestInFlight = false;
        }
    }

    async function postAction(path, body, successMessage) {
        if (actionInFlight) return false;
        actionInFlight = true;
        if (latestDashboard) render(latestDashboard);
        try {
            const response = await fetch(`${API}/${path}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(body)
            });
            if (!response.ok) {
                let detail = '';
                try {
                    const result = await response.json();
                    detail = result.error || result.message || '';
                } catch (_) { /* response may not be JSON */ }
                throw new Error(detail || `Paper-trading action failed (HTTP ${response.status}).`);
            }
            setText(els.paperWatchMessage, successMessage || '');
            await fetchDashboard();
            return true;
        } catch (error) {
            setError(`${error.message || 'Paper-trading action failed.'} No change was confirmed.`);
            setText(els.paperWatchMessage, readableText(error.message || 'Action failed.'));
            return false;
        } finally {
            actionInFlight = false;
            if (latestDashboard) render(latestDashboard);
        }
    }

    async function changeWatchlist(symbol, action) {
        if (!symbol || !['add', 'remove'].includes(action)) return;
        await postAction('watchlist', { symbol, action }, `${symbol} ${action === 'add' ? 'added to' : 'removed from'} the watchlist.`);
    }

    els.paperAutomation.addEventListener('click', () => {
        const enabled = latestDashboard?.account?.automation_enabled === true;
        postAction('automation', { enabled: !enabled });
    });
    els.paperDataLossHalt.addEventListener('click', () => {
        const enabled = latestDashboard?.data?.data_loss_halt_enabled;
        if (typeof enabled !== 'boolean') return;
        if (enabled && !window.confirm('Turn off the all-day data-loss halt? New paper buys may occur after lost market updates, making results less reliable.')) return;
        postAction('data-loss-halt', { enabled: !enabled });
    });
    els.paperWatchForm.addEventListener('submit', async event => {
        event.preventDefault();
        const symbol = els.paperSymbol.value.trim().toUpperCase();
        if (!/^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol)) {
            setText(els.paperWatchMessage, 'Enter a valid symbol (1–10 letters, numbers, periods, or hyphens).');
            els.paperSymbol.focus();
            return;
        }
        const watchlist = latestDashboard?.watchlist || [];
        const supportedSymbols = supportedWatchlistSymbols(watchlist);
        if (!supportedSymbols.includes(symbol)) {
            setText(els.paperWatchMessage, 'Choose a symbol from the dated supported universe shown in the suggestions.');
            els.paperSymbol.focus();
            return;
        }
        if (activeCount(watchlist) >= 50) {
            setText(els.paperWatchMessage, 'The watchlist is at its 50-symbol maximum.');
            return;
        }
        if (watchlist.some(item => item.active !== false && String(item.symbol).toUpperCase() === symbol)) {
            setText(els.paperWatchMessage, `${symbol} is already active in the watchlist.`);
            return;
        }
        if (await changeWatchlist(symbol, 'add')) {
            els.paperSymbol.value = '';
        }
    });

    fetchDashboard();
    refreshTimer = window.setInterval(fetchDashboard, POLL_INTERVAL_MS);
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            window.clearInterval(refreshTimer);
        } else {
            fetchDashboard();
            refreshTimer = window.setInterval(fetchDashboard, POLL_INTERVAL_MS);
        }
    });
})();
