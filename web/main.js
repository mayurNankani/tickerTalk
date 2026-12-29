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
                        if (typeof window.initAnalysisCards === 'function') {
                            window.initAnalysisCards(elements.chatOutput);
                        }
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
        // Chart handling & Analysis Card Interactivity
        // ===================================================================
        const chartInstances = window.chartInstances || new Map();
        window.chartInstances = chartInstances;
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
                return {
                    period: parsed.period || chartDiv.getAttribute('data-default-period') || '1d',
                    dates: safeDates,
                    prices: safePrices,
                    volumes: rawVols ? safeVolumes : [],
                    levels: sanitizeChartLevels(parsed.levels)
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
                chartOverlayState.set(chartId, {
                    dates: initial.dates,
                    prices: initial.prices,
                    volumes: initialVolumes,
                    period: initialPeriod,
                    levels,
                    showLevels: Boolean(prev.showLevels)
                });
                if (levels) {
                    ensureLevelsToggleButton(chartDiv, levels);
                }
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

        window.initAnalysisCards = function(rootEl = document) {
            const root = rootEl || document;
            const cards = [];
            if (root && typeof root.matches === 'function' && root.matches('.analysis-block.stock-card')) {
                cards.push(root);
            }
            if (root && typeof root.querySelectorAll === 'function') {
                root.querySelectorAll('.analysis-block.stock-card').forEach(card => {
                    if (!cards.includes(card)) cards.push(card);
                });
            }

            cards.forEach(card => {
                if (!card || (card.dataset && card.dataset.cardInit === '1')) return;
                if (card.dataset) card.dataset.cardInit = '1';

                // Eager chart mount for auto-init chart containers
                if (typeof card.querySelectorAll === 'function') {
                    card.querySelectorAll('.chart-container[data-auto-init="true"]').forEach(chartDiv => {
                        mountChartContainer(chartDiv);
                    });
                }

                // Delegated click handler scoped to this card
                card.addEventListener('click', (e) => {
                    const target = e && e.target;
                    if (!target || typeof target.closest !== 'function') return;

                    // 1. Horizon or detail tab click (toggle-to-collapse)
                    const tabBtn = target.closest('[role="tab"][data-tab-target]');
                    if (tabBtn && card.contains(tabBtn)) {
                        const tabGroupEl = tabBtn.closest('[data-tab-group]');
                        const groupName = tabGroupEl ? tabGroupEl.getAttribute('data-tab-group') : null;
                        const targetId = tabBtn.getAttribute('data-tab-target');
                        const panelGroupEl = groupName ? card.querySelector(`[data-panel-group="${groupName}"]`) : null;
                        const isSelected = tabBtn.getAttribute('aria-selected') === 'true';

                        const siblingTabs = tabGroupEl ? Array.from(tabGroupEl.querySelectorAll('[role="tab"]')) : [];
                        const siblingPanels = panelGroupEl ? Array.from(panelGroupEl.querySelectorAll('[role="tabpanel"]')) : [];

                        siblingTabs.forEach(tab => {
                            tab.setAttribute('aria-selected', 'false');
                            tab.classList.remove('active');
                        });
                        siblingPanels.forEach(panel => {
                            panel.hidden = true;
                        });

                        if (!isSelected) {
                            tabBtn.setAttribute('aria-selected', 'true');
                            tabBtn.classList.add('active');
                            const targetPanel = siblingPanels.find(p => p.id === targetId)
                                || (targetId ? document.getElementById(targetId) : null);
                            if (targetPanel) {
                                targetPanel.hidden = false;
                            }
                        }
                        return;
                    }

                    // 2. Period button click
                    const periodBtn = target.closest('.period-btn[data-period][data-chart-id]');
                    if (periodBtn && card.contains(periodBtn)) {
                        if (typeof periodBtn.hasAttribute === 'function' && periodBtn.hasAttribute('onclick')) return;
                        const chartId = periodBtn.getAttribute('data-chart-id');
                        const ticker = periodBtn.getAttribute('data-ticker') || card.getAttribute('data-ticker');
                        const period = periodBtn.getAttribute('data-period');
                        if (chartId && ticker && period) {
                            loadChartData(chartId, ticker, period, periodBtn);
                        }
                        return;
                    }

                    // 3. Chart show/hide toggle click
                    const toggleBtn = target.closest('[data-action="toggle-chart"]');
                    if (toggleBtn && card.contains(toggleBtn)) {
                        if (typeof toggleBtn.hasAttribute === 'function' && toggleBtn.hasAttribute('onclick')) return;
                        window.toggleChart(toggleBtn);
                        return;
                    }

                    // 3b. Chart technical levels overlay toggle
                    const levelsBtn = target.closest('[data-action="toggle-levels"]');
                    if (levelsBtn && card.contains(levelsBtn)) {
                        const chartId = levelsBtn.getAttribute('data-chart-id');
                        if (chartId) {
                            window.toggleChartLevels(chartId, levelsBtn);
                        }
                        return;
                    }

                    // 4. Expand/collapse company description ("More" / "Less")
                    const descBtn = target.closest('[data-action="toggle-company-desc"]');
                    if (descBtn && card.contains(descBtn)) {
                        const wrap = descBtn.closest('.stock-company-desc-wrap');
                        if (wrap && wrap.classList) {
                            const willExpand = !wrap.classList.contains('expanded');
                            wrap.classList.toggle('expanded', willExpand);
                            const shortEl = wrap.querySelector('.stock-company-desc:not(.stock-company-desc-full)');
                            const fullEl = wrap.querySelector('.stock-company-desc-full');
                            if (shortEl) shortEl.hidden = willExpand;
                            if (fullEl) fullEl.hidden = !willExpand;
                            descBtn.setAttribute('aria-expanded', willExpand ? 'true' : 'false');
                            descBtn.textContent = willExpand ? 'Less' : 'More';
                        }
                        return;
                    }

                    // 5. Asterisk disclaimer popover toggle
                    const discBtn = target.closest('[data-action="toggle-disclaimer"]');
                    if (discBtn && card.contains(discBtn)) {
                        const wrap = discBtn.closest('.horizon-disclaimer-wrap');
                        if (wrap && wrap.classList) {
                            const willOpen = !wrap.classList.contains('open');
                            wrap.classList.toggle('open', willOpen);
                            discBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
                        }
                        return;
                    }

                    // Clicking elsewhere inside the card closes any pinned disclaimer popover
                    if (typeof card.querySelectorAll === 'function') {
                        card.querySelectorAll('.horizon-disclaimer-wrap.open').forEach(wrap => {
                            wrap.classList.remove('open');
                            const trigger = wrap.querySelector('[data-action="toggle-disclaimer"]');
                            if (trigger) trigger.setAttribute('aria-expanded', 'false');
                        });
                    }
                });

                // Delegated keyboard navigation for tablists within this card
                card.addEventListener('keydown', (e) => {
                    const target = e && e.target;
                    if (!target || typeof target.closest !== 'function') return;

                    const tablist = target.closest('[role="tablist"]');
                    if (!tablist || !card.contains(tablist)) return;

                    const currentTab = target.closest('[role="tab"]');
                    if (!currentTab || !tablist.contains(currentTab)) return;

                    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
                    if (!tabs.length) return;

                    const idx = tabs.indexOf(currentTab);
                    if (idx === -1) return;

                    let nextIdx = -1;
                    if (e.key === 'ArrowRight') {
                        nextIdx = (idx + 1) % tabs.length;
                    } else if (e.key === 'ArrowLeft') {
                        nextIdx = (idx - 1 + tabs.length) % tabs.length;
                    } else if (e.key === 'Home') {
                        nextIdx = 0;
                    } else if (e.key === 'End') {
                        nextIdx = tabs.length - 1;
                    } else {
                        return;
                    }

                    e.preventDefault();
                    if (tabs[nextIdx] && typeof tabs[nextIdx].focus === 'function') {
                        tabs[nextIdx].focus();
                    }
                });
            });
        };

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
                if (!chartInstances.has(chartId)) {
                    const initial = readInitialChartData(chartDiv);
                    if (initial) {
                        const prev = chartOverlayState.get(chartId) || {};
                        const levels = initial.levels || prev.levels || null;
                        const initialPeriod = initial.period || '1d';
                        const initialVolumes = Array.isArray(initial.volumes) ? initial.volumes : [];
                        chartOverlayState.set(chartId, {
                            dates: initial.dates,
                            prices: initial.prices,
                            volumes: initialVolumes,
                            period: initialPeriod,
                            levels,
                            showLevels: Boolean(prev.showLevels)
                        });
                        if (levels) {
                            ensureLevelsToggleButton(chartDiv, levels);
                        }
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
                    chartOverlayState.set(chartId, {
                        dates: safeDates,
                        prices: safePrices,
                        volumes: safeVolumes,
                        period,
                        levels,
                        showLevels: Boolean(prev.showLevels)
                    });
                    if (levels && containerEl) {
                        ensureLevelsToggleButton(containerEl, levels);
                    }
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

        function renderChart(chartId, dates, prices, period, attempt = 0, volumes = null) {
            try {
                const canvasEl = document.getElementById('canvas_' + chartId);
                if (!canvasEl) return;

                const ctx = canvasEl.getContext('2d');

                if (chartInstances.has(chartId)) {
                    const inst = chartInstances.get(chartId);
                    try { inst.destroy(); } catch (e) { /* ignore */ }
                    chartInstances.delete(chartId);
                }

                // Enforce fixed height to prevent Chart.js responsive growth loops
                const container = document.getElementById(chartId);
                if (container) {
                    container.style.height = '316px';
                }

                canvasEl.style.height = '300px';
                canvasEl.style.maxHeight = '300px';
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
                canvasEl.height = 300;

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
                if (!levels && container) {
                    const initial = readInitialChartData(container);
                    if (initial && initial.levels) levels = initial.levels;
                }
                const showLevels = Boolean(prevState.showLevels && levels);
                chartOverlayState.set(chartId, {
                    dates,
                    prices,
                    volumes: resolvedVolumes,
                    period,
                    levels,
                    showLevels
                });

                const overlayDatasets = showLevels
                    ? buildLevelOverlayDatasets(dates, levels, isDark).map(ds => Object.assign({ yAxisID: 'y', order: 0 }, ds))
                    : [];
                const hasOverlays = overlayDatasets.length > 0;

                const datasets = [{
                    type: 'line',
                    label: (hasOverlays || hasVolume) ? 'Price' : '',
                    data: prices,
                    yAxisID: 'y',
                    order: 1,
                    borderColor: color,
                    backgroundColor: color + '18',
                    borderWidth: 2,
                    fill: true,
                    tension: 0.4,
                    pointRadius: period === '1d' ? 2 : 0,
                    pointHoverRadius: 5
                }];

                if (hasVolume) {
                    const upBarColor = isDark ? 'rgba(16, 185, 129, 0.34)' : 'rgba(16, 185, 129, 0.28)';
                    const downBarColor = isDark ? 'rgba(239, 68, 68, 0.34)' : 'rgba(239, 68, 68, 0.28)';
                    const volumeColors = resolvedVolumes.map((_, idx) => {
                        const curr = Number(prices[idx]);
                        const prev = idx > 0 ? Number(prices[idx - 1]) : NaN;
                        if (Number.isFinite(curr) && Number.isFinite(prev)) {
                            return curr >= prev ? upBarColor : downBarColor;
                        }
                        return trendPositive ? upBarColor : downBarColor;
                    });
                    datasets.push({
                        type: 'bar',
                        label: 'Volume',
                        data: resolvedVolumes,
                        yAxisID: 'yVolume',
                        isVolumeBar: true,
                        backgroundColor: volumeColors,
                        borderColor: volumeColors,
                        borderWidth: 0,
                        borderRadius: 2,
                        barPercentage: 0.78,
                        categoryPercentage: 0.88,
                        maxBarThickness: 18,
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
                    const bottomPad = range > 0 ? range * 0.30 : Math.max(Math.abs(minPrice) * 0.01, 0.5);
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
                        max: maxVolume * 4.4,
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
                                backgroundColor: isDark ? 'rgba(26,29,39,0.95)' : 'rgba(255,255,255,0.98)',
                                titleColor: isDark ? '#f1f5f9' : '#0f172a',
                                bodyColor: isDark ? '#94a3b8' : '#475569',
                                borderColor: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)',
                                borderWidth: 1,
                                callbacks: {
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
        'paperMode', 'paperAutomation', 'paperEntryStatus', 'paperVwapOverride', 'paperProfileBar', 'paperProfileMeta', 'paperError', 'paperLoading', 'paperContent',
        'paperCash', 'paperEquity', 'paperRealized', 'paperUnrealized', 'paperStartingCash',
        'paperCollector', 'paperFeed', 'paperProvider', 'paperEntitlement',
        'paperLastBar', 'paperLastTrade', 'paperLastPaperTrade', 'paperMarket', 'paperGaps', 'paperStale',
        'paperCycle', 'paperNextCycle', 'paperNotChecked', 'paperFeedMetaDetails',
        'paperPhase', 'paperDays', 'paperTradingDays', 'paperClosedTrades',
        'paperStrategyVersion', 'paperLastEvaluation', 'paperEvaluationWarning', 'paperDataError',
        'paperCohortStatus', 'paperCohortReturn', 'paperCohortDrawdown', 'paperCohortTrades',
        'paperCohortTurnover', 'paperCohortAverageExposure', 'paperCohortCurrentExposure',
        'paperCohortStart', 'paperCohortEnd', 'paperCohortModified',
        'paperCohortModifiedReason', 'paperCashComparator', 'paperEqualWeightComparator',
        'paperEqualWeightCoverage', 'paperCohortCaution', 'paperCohortDetails', 'paperCohortDetailsSummary',
        'paperGuardrailStatus', 'paperDataLossHaltStatus', 'paperDataLossHalt', 'paperDailyStatus', 'paperDailyLoss', 'paperDailyBaseline',
        'paperWeeklyStatus', 'paperWeeklyLoss', 'paperWeeklyBaseline',
        'paperSignalsWatchlistCard', 'paperTabSignals', 'paperSignalsTabCount',
        'paperTabWatchlist', 'paperWatchTabCount', 'paperWatchAnomalyPill',
        'paperPanelSignals', 'paperPanelWatchlist',
        'paperSignalsQualifyingCount', 'paperSignalsBlockedCount', 'paperSignalsAllCount',
        'paperSignalSearch', 'paperSignalsShowAll', 'paperWatchSearch',
        'paperWatchCount', 'paperWatchForm', 'paperSymbol', 'paperSymbolOptions', 'paperAddSymbol',
        'paperWatchMessage', 'paperWatchlist', 'paperPositions', 'paperSignals',
        'paperTrades', 'paperMethodologyDetails', 'paperUpdated',
        'paperAnalysisModal', 'paperAnalysisModalTitle', 'paperAnalysisModalClose', 'paperAnalysisModalBody'
    ].map(id => [id, document.getElementById(id)]));
    let latestDashboard = null;
    let requestInFlight = false;
    let actionInFlight = false;
    let refreshTimer = null;

    const PROFILE_STORAGE_KEY = 'tickertalk_paper_profile_v1';
    const VALID_PROFILES = ['025', '050', '075'];
    const loadSavedProfile = () => {
        try {
            if (typeof localStorage === 'undefined') return '075';
            const saved = localStorage.getItem(PROFILE_STORAGE_KEY);
            return VALID_PROFILES.includes(saved) ? saved : '075';
        } catch (_) {
            return '075';
        }
    };
    const saveProfile = profileId => {
        try {
            if (typeof localStorage !== 'undefined' && VALID_PROFILES.includes(profileId)) {
                localStorage.setItem(PROFILE_STORAGE_KEY, profileId);
            }
        } catch (_) {
            // ignore storage errors
        }
    };

    const uiState = {
        profile: loadSavedProfile(), // '025' | '050' | '075'
        activeTab: 'signals',       // 'signals' | 'watchlist'
        signalFilter: 'top10',      // 'top10' | 'qualifying' | 'blocked' | 'all'
        signalSearch: '',
        watchFilter: 'all',         // 'all' | 'active' | 'inactive' | 'legacy'
        watchSearch: '',
        expandedSignalSymbol: null,
        expandedWatchSymbol: null,
        expandedChartPeriod: '1d',
        cohortUserToggled: false,
        cohortOpen: false,
        feedMetaUserToggled: false,
        feedMetaOpen: true
    };
    const inlineCharts = new Map();
    const inlinePriceCache = new Map();
    const INLINE_CHART_PERIODS = [
        { id: '5m', label: '5m' },
        { id: '15m', label: '15m' },
        { id: '1h', label: '1h' },
        { id: '1d', label: '1D' },
        { id: '5d', label: '5D' },
        { id: '1mo', label: '1M' },
        { id: '3mo', label: '3M' },
        { id: '1y', label: '1Y' }
    ];
    const pendingDisclosureSync = new WeakMap();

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
    const apiUrl = (path = '') => {
        const base = path ? `${API}/${path}` : API;
        return uiState.profile && uiState.profile !== '075'
            ? `${base}?profile=${encodeURIComponent(uiState.profile)}`
            : base;
    };

    const setError = message => {
        if (!els.paperError) return;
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
        if (!tbody) return;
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
    const isBlockingFlag = flag => Boolean(
        flag && (flag.severity === 'blocking' || /^blocked\b/i.test(String(flag.message || '').trim()))
    );
    const isQualifyingSignal = item => Boolean(
        item && (item.qualifies === true || String(item.label || '').trim().toLowerCase() === 'qualifies')
    );
    const isBlockedSignal = item => Boolean(
        item && Array.isArray(item.flags) && item.flags.some(isBlockingFlag)
    );

    function renderFlagsCell(row, flags) {
        const td = document.createElement('td');
        const list = Array.isArray(flags) ? flags.filter(flag => flag && flag.message) : [];
        if (list.length === 0) {
            const none = document.createElement('span');
            none.className = 'paper-flag-none';
            none.textContent = 'None';
            td.appendChild(none);
        } else {
            const wrap = document.createElement('div');
            wrap.className = 'paper-flag-list';
            list.forEach(flag => {
                const pill = document.createElement('span');
                pill.className = `paper-flag-pill ${isBlockingFlag(flag) ? 'is-blocking' : 'is-caution'}`;
                pill.textContent = display(flag.message);
                wrap.appendChild(pill);
            });
            td.appendChild(wrap);
        }
        row.appendChild(td);
        return td;
    }

    function syncDisclosure(detailsEl, desiredOpen, userToggled, userOpen) {
        if (!detailsEl) return;
        const targetOpen = userToggled ? Boolean(userOpen) : Boolean(desiredOpen);
        if (Boolean(detailsEl.open) !== targetOpen) {
            pendingDisclosureSync.set(detailsEl, targetOpen);
            detailsEl.open = targetOpen;
        }
    }

    function applyTabState() {
        const isSignals = uiState.activeTab !== 'watchlist';
        if (els.paperTabSignals) {
            els.paperTabSignals.classList.toggle('is-active', isSignals);
            els.paperTabSignals.setAttribute('aria-selected', String(isSignals));
            els.paperTabSignals.tabIndex = isSignals ? 0 : -1;
        }
        if (els.paperTabWatchlist) {
            els.paperTabWatchlist.classList.toggle('is-active', !isSignals);
            els.paperTabWatchlist.setAttribute('aria-selected', String(!isSignals));
            els.paperTabWatchlist.tabIndex = !isSignals ? 0 : -1;
        }
        if (els.paperPanelSignals) els.paperPanelSignals.hidden = !isSignals;
        if (els.paperPanelWatchlist) els.paperPanelWatchlist.hidden = isSignals;
    }

    function syncFilterChips(selector, attrName, activeValue) {
        if (!root) return;
        root.querySelectorAll(selector).forEach(btn => {
            const isActive = btn.getAttribute(attrName) === activeValue;
            btn.classList.toggle('is-active', isActive);
            btn.setAttribute('aria-pressed', String(isActive));
        });
    }

    function getRankedSignals(data) {
        return Array.isArray(data?.signals)
            ? [...data.signals].sort((a, b) => (number(a.rank) ?? Infinity) - (number(b.rank) ?? Infinity))
            : [];
    }

    function destroyInlineChart(slotKey) {
        const existing = inlineCharts.get(slotKey);
        if (existing && typeof existing.destroy === 'function') {
            existing.destroy();
        }
        inlineCharts.delete(slotKey);
    }

    function openAnalysisModal(symbol) {
        if (!symbol || !els.paperAnalysisModal || !els.paperAnalysisModalBody) return;
        const ticker = String(symbol).trim().toUpperCase();
        setText(els.paperAnalysisModalTitle, `Stock Analysis · ${ticker}`);
        els.paperAnalysisModalBody.innerHTML = `<p class="paper-analysis-modal-loading">Running full analysis for ${ticker}…</p>`;
        els.paperAnalysisModal.hidden = false;

        fetch(`/api/stock-analysis?ticker=${encodeURIComponent(ticker)}`, {
            headers: { Accept: 'application/json' }
        })
            .then(async response => {
                const payload = await response.json().catch(() => ({}));
                if (!response.ok || !payload.html) {
                    throw new Error(payload.error || `Analysis failed (HTTP ${response.status}).`);
                }
                if (els.paperAnalysisModal.hidden) return;
                els.paperAnalysisModalBody.innerHTML = payload.html;
                if (typeof window.initAnalysisCards === 'function') {
                    window.initAnalysisCards(els.paperAnalysisModalBody);
                }
            })
            .catch(err => {
                if (els.paperAnalysisModal.hidden) return;
                els.paperAnalysisModalBody.innerHTML = `<p class="paper-analysis-modal-error">${err.message || 'Unable to load analysis.'}</p>`;
            });
    }

    function closeAnalysisModal() {
        if (!els.paperAnalysisModal) return;
        els.paperAnalysisModal.hidden = true;
        if (els.paperAnalysisModalBody) els.paperAnalysisModalBody.innerHTML = '';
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

    function renderSignalsSection(rankedSignals) {
        const totalCount = rankedSignals.length;
        const qualifyingCount = rankedSignals.filter(isQualifyingSignal).length;
        const blockedCount = rankedSignals.filter(isBlockedSignal).length;

        setText(els.paperSignalsTabCount, String(totalCount));
        setText(els.paperSignalsQualifyingCount, String(qualifyingCount));
        setText(els.paperSignalsBlockedCount, String(blockedCount));
        setText(els.paperSignalsAllCount, String(totalCount));
        syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
        if (els.paperSignalSearch && els.paperSignalSearch.value !== uiState.signalSearch) {
            els.paperSignalSearch.value = uiState.signalSearch;
        }

        const query = uiState.signalSearch.trim().toUpperCase();
        let filtered = rankedSignals;
        if (uiState.signalFilter === 'qualifying') {
            filtered = rankedSignals.filter(isQualifyingSignal);
        } else if (uiState.signalFilter === 'blocked') {
            filtered = rankedSignals.filter(isBlockedSignal);
        }
        if (query) {
            filtered = filtered.filter(item => String(item?.symbol || '').toUpperCase().includes(query));
        } else if (uiState.signalFilter === 'top10') {
            filtered = filtered.slice(0, 10);
        }

        const emptyText = totalCount === 0 ? 'No signals available.' : 'No signals match the current filter.';
        destroyInlineChart('signals');
        fillRows(els.paperSignals, filtered, emptyText, 7, (row, item) => {
            const sym = String(item.symbol || '').toUpperCase();
            const isExpanded = Boolean(sym) && uiState.expandedSignalSymbol === sym;
            row.className = `paper-row-clickable${isExpanded ? ' is-expanded' : ''}`;
            row.addEventListener('click', evt => {
                if (evt && evt.target && typeof evt.target.closest === 'function' && evt.target.closest('button, a')) {
                    return;
                }
                uiState.expandedSignalSymbol = uiState.expandedSignalSymbol === sym ? null : sym;
                renderSignalsSection(getRankedSignals(latestDashboard));
            });
            cell(row, item.rank);
            cell(row, item.symbol);
            cell(row, item.score);
            cell(row, item.label);
            renderFlagsCell(row, item.flags);
            cell(row, item.why);
            cell(row, timestamp(item.bar_at));
        });
        if (uiState.expandedSignalSymbol && els.paperSignals) {
            const idx = filtered.findIndex(item => String(item.symbol || '').toUpperCase() === uiState.expandedSignalSymbol);
            if (idx !== -1 && els.paperSignals.children[idx]) {
                const chartRow = buildExpandedChartRow('signals', uiState.expandedSignalSymbol, 7, () => {
                    uiState.expandedSignalSymbol = null;
                    renderSignalsSection(getRankedSignals(latestDashboard));
                });
                const targetRow = els.paperSignals.children[idx];
                if (targetRow.nextSibling) {
                    els.paperSignals.insertBefore(chartRow, targetRow.nextSibling);
                } else {
                    els.paperSignals.appendChild(chartRow);
                }
            }
        }

        if (els.paperSignalsShowAll) {
            const showButton = uiState.signalFilter === 'top10' && !query && totalCount > 10;
            els.paperSignalsShowAll.hidden = !showButton;
            if (showButton) {
                els.paperSignalsShowAll.textContent = `Show all ${totalCount}`;
            }
        }
    }

    function renderWatchlistSection(watchlist) {
        const list = Array.isArray(watchlist) ? watchlist : [];
        const count = activeCount(list);
        const inactiveCount = list.filter(item => item && item.active === false).length;
        const legacyCount = list.filter(item => item && isOutsideUniverse(item)).length;

        setText(els.paperWatchCount, `${count} / 30 active`);
        setText(els.paperWatchTabCount, `${count}/30`);
        if (els.paperWatchAnomalyPill) {
            const anomalyParts = [];
            if (inactiveCount > 0) anomalyParts.push(`${inactiveCount} inactive`);
            if (legacyCount > 0) anomalyParts.push(`${legacyCount} legacy`);
            els.paperWatchAnomalyPill.textContent = anomalyParts.join(' · ');
            els.paperWatchAnomalyPill.hidden = anomalyParts.length === 0;
        }

        const symbolOptions = supportedWatchlistSymbols(list);
        if (els.paperSymbolOptions) {
            els.paperSymbolOptions.replaceChildren();
            symbolOptions.forEach(symbol => {
                const option = document.createElement('option');
                option.value = symbol;
                els.paperSymbolOptions.appendChild(option);
            });
        }
        if (els.paperAddSymbol) {
            els.paperAddSymbol.disabled = actionInFlight || count >= 30 || symbolOptions.length === 0;
        }

        syncFilterChips('[data-watch-filter]', 'data-watch-filter', uiState.watchFilter);
        if (els.paperWatchSearch && els.paperWatchSearch.value !== uiState.watchSearch) {
            els.paperWatchSearch.value = uiState.watchSearch;
        }

        const query = uiState.watchSearch.trim().toUpperCase();
        let filtered = list;
        if (uiState.watchFilter === 'active') {
            filtered = list.filter(item => item && item.active !== false);
        } else if (uiState.watchFilter === 'inactive') {
            filtered = list.filter(item => item && item.active === false);
        } else if (uiState.watchFilter === 'legacy') {
            filtered = list.filter(item => item && isOutsideUniverse(item));
        }
        if (query) {
            filtered = filtered.filter(item => String(item?.symbol || '').toUpperCase().includes(query));
        }

        const emptyText = list.length === 0 ? 'No symbols in the watchlist.' : 'No watchlist symbols match the current filter.';
        destroyInlineChart('watchlist');
        fillRows(els.paperWatchlist, filtered, emptyText, 6, (row, item) => {
            const sym = String(item.symbol || '').toUpperCase();
            const isExpanded = Boolean(sym) && uiState.expandedWatchSymbol === sym;
            row.className = `paper-row-clickable${isExpanded ? ' is-expanded' : ''}`;
            row.addEventListener('click', evt => {
                if (evt && evt.target && typeof evt.target.closest === 'function' && evt.target.closest('button, a')) {
                    return;
                }
                uiState.expandedWatchSymbol = uiState.expandedWatchSymbol === sym ? null : sym;
                renderWatchlistSection(latestDashboard?.watchlist || []);
            });
            cell(row, item.symbol);
            cell(row, money(item.last_price));
            cell(row, timestamp(item.last_bar_at));
            cell(row, item.source);
            const universeCell = document.createElement('td');
            const pill = document.createElement('span');
            const outside = isOutsideUniverse(item);
            pill.className = outside ? 'paper-pill paper-pill-legacy' : 'paper-pill paper-pill-supported';
            pill.textContent = outside ? 'Legacy' : 'Supported';
            pill.title = universeStatusText(item);
            universeCell.appendChild(pill);
            row.appendChild(universeCell);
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
                remove.addEventListener('click', evt => {
                    if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
                    changeWatchlist(item.symbol, 'remove');
                });
                actionCell.appendChild(remove);
            }
            row.appendChild(actionCell);
        });
        if (uiState.expandedWatchSymbol && els.paperWatchlist) {
            const idx = filtered.findIndex(item => String(item.symbol || '').toUpperCase() === uiState.expandedWatchSymbol);
            if (idx !== -1 && els.paperWatchlist.children[idx]) {
                const chartRow = buildExpandedChartRow('watchlist', uiState.expandedWatchSymbol, 6, () => {
                    uiState.expandedWatchSymbol = null;
                    renderWatchlistSection(latestDashboard?.watchlist || []);
                });
                const targetRow = els.paperWatchlist.children[idx];
                if (targetRow.nextSibling) {
                    els.paperWatchlist.insertBefore(chartRow, targetRow.nextSibling);
                } else {
                    els.paperWatchlist.appendChild(chartRow);
                }
            }
        }
    }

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
        if (elements.status) {
            elements.status.classList.toggle('is-halted', status === 'Entry halted');
            elements.status.classList.toggle('is-active', status === 'Active');
        }
    }

    function render(data) {
        const account = data.account || {};
        const feed = data.data || {};
        const evaluation = data.evaluation || {};
        const guardrails = data.risk_guardrails || evaluation.risk_guardrails || {};
        latestDashboard = data;

        const enabled = account.automation_enabled === true;
        if (els.paperVwapOverride) {
            els.paperVwapOverride.hidden = feed.vwap_disabled_today !== true;
            setText(els.paperVwapOverride, feed.vwap_disabled_today === true
                ? 'Today only: VWAP entry and exit rules are off. Stops, loss limits, and end-of-day exits remain active.'
                : '');
        }
        const dataLossHaltEnabled = feed.data_loss_halt_enabled;
        if (typeof dataLossHaltEnabled === 'boolean') {
            setText(els.paperDataLossHaltStatus, dataLossHaltEnabled
                ? 'All-day data-loss halt: on.'
                : 'All-day data-loss halt: off. Lost updates will not stop new buys for the day.');
            if (els.paperDataLossHaltStatus) {
                els.paperDataLossHaltStatus.classList.toggle('is-warning', dataLossHaltEnabled === false);
            }
            if (els.paperDataLossHalt) {
                els.paperDataLossHalt.textContent = dataLossHaltEnabled
                    ? 'Turn off all-day data-loss halt'
                    : 'Turn on all-day data-loss halt';
                els.paperDataLossHalt.disabled = actionInFlight;
            }
        } else {
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            if (els.paperDataLossHaltStatus) {
                els.paperDataLossHaltStatus.classList.remove('is-warning');
            }
            if (els.paperDataLossHalt) els.paperDataLossHalt.disabled = true;
        }
        if (els.paperMode) {
            els.paperMode.textContent = `${display(account.mode || 'Paper mode')} · ${enabled ? 'automation on' : 'automation off'}`;
        }
        if (els.paperAutomation) {
            els.paperAutomation.textContent = enabled ? 'Pause new buys' : 'Resume new buys';
            els.paperAutomation.setAttribute('aria-pressed', String(enabled));
            els.paperAutomation.disabled = actionInFlight;
        }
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

        const startingCash = number(account.starting_cash ?? 1000);
        setMoney(els.paperCash, account.cash);
        setMoney(els.paperEquity, account.equity);
        setMoney(els.paperRealized, account.realized_pnl);
        const realizedAmt = number(account.realized_pnl);
        if (els.paperRealized && realizedAmt !== null && startingCash !== null && startingCash > 0) {
            const pct = (realizedAmt / startingCash) * 100;
            const sign = pct > 0 ? '+' : '';
            setText(els.paperRealized, `${money(realizedAmt)} (${sign}${pct.toFixed(2)}%)`);
        }
        setMoney(els.paperUnrealized, account.unrealized_pnl);
        setMoney(els.paperStartingCash, account.starting_cash ?? 1000);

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
        if (els.paperDataError) {
            setText(els.paperDataError, feed.error ? `Feed/collector issue: ${readableText(feed.error)}` : '');
            els.paperDataError.hidden = !feed.error;
        }
        const hasFeedIssue = Boolean(feed.error) || feed.connected === false || feed.collector_running === false || stale.length > 0;
        syncDisclosure(els.paperFeedMetaDetails, true, uiState.feedMetaUserToggled, uiState.feedMetaOpen);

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
        if (els.paperCohortCaution) els.paperCohortCaution.hidden = cohortCautions.length === 0;
        syncDisclosure(els.paperCohortDetails, cohortAvailable, uiState.cohortUserToggled, uiState.cohortOpen);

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
        if (els.paperGuardrailStatus) {
            els.paperGuardrailStatus.classList.toggle('is-halted', reportedHalt === true);
            els.paperGuardrailStatus.classList.toggle('is-active', reportedHalt === false);
        }

        applyTabState();
        renderWatchlistSection(data.watchlist);
        fillRows(els.paperPositions, data.positions, 'No open positions.', 7, (row, item) => {
            cell(row, item.symbol);
            cell(row, quantity(item.quantity));
            cell(row, money(item.avg_entry_price));
            cell(row, money(item.market_price));
            cell(row, money(item.unrealized_pnl), 'paper-pnl');
            cell(row, money(item.stop_price));
            renderFlagsCell(row, item.flags);
        });
        renderSignalsSection(getRankedSignals(data));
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
        syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
        if (data.profile && els.paperProfileMeta) {
            setText(
                els.paperProfileMeta,
                `${data.profile.label} · ${data.profile.strategy_version} · independent $1,000 account`
            );
        }
        if (els.paperContent) els.paperContent.hidden = false;
        if (els.paperLoading) els.paperLoading.hidden = true;
        setError('');
    }

    async function fetchDashboard() {
        if (requestInFlight || document.hidden) return;
        requestInFlight = true;
        try {
            const response = await fetch(apiUrl(), {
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
            if (els.paperAutomation) els.paperAutomation.disabled = true;
            if (els.paperDataLossHalt) els.paperDataLossHalt.disabled = true;
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            if (els.paperDataLossHaltStatus) els.paperDataLossHaltStatus.classList.remove('is-warning');
            latestDashboard = null;
            if (els.paperLoading) els.paperLoading.hidden = true;
        } finally {
            requestInFlight = false;
        }
    }

    async function postAction(path, body, successMessage) {
        if (actionInFlight) return false;
        actionInFlight = true;
        if (latestDashboard) render(latestDashboard);
        try {
            const response = await fetch(apiUrl(path), {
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

    const tabButtons = [els.paperTabSignals, els.paperTabWatchlist].filter(Boolean);
    const setActiveTab = (tabName, moveFocus = false) => {
        uiState.activeTab = tabName === 'watchlist' ? 'watchlist' : 'signals';
        applyTabState();
        if (moveFocus) {
            const activeBtn = uiState.activeTab === 'watchlist' ? els.paperTabWatchlist : els.paperTabSignals;
            if (activeBtn && typeof activeBtn.focus === 'function') activeBtn.focus();
        }
    };
    tabButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            setActiveTab(btn.getAttribute('data-paper-tab'));
        });
        btn.addEventListener('keydown', event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            const currentIdx = tabButtons.indexOf(btn);
            if (currentIdx === -1) return;
            event.preventDefault();
            let nextIdx = currentIdx;
            if (event.key === 'ArrowRight') nextIdx = (currentIdx + 1) % tabButtons.length;
            else if (event.key === 'ArrowLeft') nextIdx = (currentIdx - 1 + tabButtons.length) % tabButtons.length;
            else if (event.key === 'Home') nextIdx = 0;
            else if (event.key === 'End') nextIdx = tabButtons.length - 1;
            const nextBtn = tabButtons[nextIdx];
            if (nextBtn) setActiveTab(nextBtn.getAttribute('data-paper-tab'), true);
        });
    });

    if (els.paperAnalysisModalClose) {
        els.paperAnalysisModalClose.addEventListener('click', closeAnalysisModal);
    }
    if (els.paperAnalysisModal) {
        els.paperAnalysisModal.addEventListener('click', evt => {
            if (evt && evt.target === els.paperAnalysisModal) closeAnalysisModal();
        });
    }
    document.addEventListener('keydown', evt => {
        if (evt && evt.key === 'Escape' && els.paperAnalysisModal && !els.paperAnalysisModal.hidden) {
            closeAnalysisModal();
        }
    });

    syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
    root.querySelectorAll('[data-paper-profile]').forEach(btn => {
        btn.addEventListener('click', () => {
            const nextProfile = btn.getAttribute('data-paper-profile') || '075';
            if (nextProfile === uiState.profile) return;
            uiState.profile = nextProfile;
            saveProfile(uiState.profile);
            syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
            fetchDashboard();
        });
    });

    root.querySelectorAll('[data-signal-filter]').forEach(btn => {
        btn.addEventListener('click', () => {
            uiState.signalFilter = btn.getAttribute('data-signal-filter') || 'top10';
            if (latestDashboard) {
                renderSignalsSection(getRankedSignals(latestDashboard));
            } else {
                syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
            }
        });
    });
    if (els.paperSignalSearch) {
        els.paperSignalSearch.addEventListener('input', () => {
            uiState.signalSearch = els.paperSignalSearch.value;
            if (latestDashboard) renderSignalsSection(getRankedSignals(latestDashboard));
        });
    }
    if (els.paperSignalsShowAll) {
        els.paperSignalsShowAll.addEventListener('click', () => {
            uiState.signalFilter = 'all';
            if (latestDashboard) {
                renderSignalsSection(getRankedSignals(latestDashboard));
            } else {
                syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
            }
        });
    }

    root.querySelectorAll('[data-watch-filter]').forEach(btn => {
        btn.addEventListener('click', () => {
            uiState.watchFilter = btn.getAttribute('data-watch-filter') || 'all';
            if (latestDashboard) {
                renderWatchlistSection(latestDashboard.watchlist);
            } else {
                syncFilterChips('[data-watch-filter]', 'data-watch-filter', uiState.watchFilter);
            }
        });
    });
    if (els.paperWatchSearch) {
        els.paperWatchSearch.addEventListener('input', () => {
            uiState.watchSearch = els.paperWatchSearch.value;
            if (latestDashboard) renderWatchlistSection(latestDashboard.watchlist);
        });
    }

    if (els.paperCohortDetails) {
        els.paperCohortDetails.addEventListener('toggle', () => {
            if (pendingDisclosureSync.has(els.paperCohortDetails)) {
                const expected = pendingDisclosureSync.get(els.paperCohortDetails);
                pendingDisclosureSync.delete(els.paperCohortDetails);
                if (Boolean(els.paperCohortDetails.open) === expected) return;
            }
            uiState.cohortUserToggled = true;
            uiState.cohortOpen = Boolean(els.paperCohortDetails.open);
        });
    }
    if (els.paperFeedMetaDetails) {
        els.paperFeedMetaDetails.addEventListener('toggle', () => {
            if (pendingDisclosureSync.has(els.paperFeedMetaDetails)) {
                const expected = pendingDisclosureSync.get(els.paperFeedMetaDetails);
                pendingDisclosureSync.delete(els.paperFeedMetaDetails);
                if (Boolean(els.paperFeedMetaDetails.open) === expected) return;
            }
            uiState.feedMetaUserToggled = true;
            uiState.feedMetaOpen = Boolean(els.paperFeedMetaDetails.open);
        });
    }

    if (els.paperAutomation) {
        els.paperAutomation.addEventListener('click', () => {
            const enabled = latestDashboard?.account?.automation_enabled === true;
            postAction('automation', { enabled: !enabled });
        });
    }
    if (els.paperDataLossHalt) {
        els.paperDataLossHalt.addEventListener('click', () => {
            const enabled = latestDashboard?.data?.data_loss_halt_enabled;
            if (typeof enabled !== 'boolean') return;
            if (enabled && !window.confirm('Turn off the all-day data-loss halt? New paper buys may occur after lost market updates, making results less reliable.')) return;
            postAction('data-loss-halt', { enabled: !enabled });
        });
    }
    if (els.paperWatchForm) {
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
            if (activeCount(watchlist) >= 30) {
                setText(els.paperWatchMessage, 'The watchlist is at its 30-symbol maximum.');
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
    }

    applyTabState();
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
