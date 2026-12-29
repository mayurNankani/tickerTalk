/**
 * Alpine.js Components
 * Each component is registered using Alpine.data()
 * Wrapped in alpine:init event to ensure Alpine is loaded
 */

function registerAlpineComponents() {

const DEFAULT_MODELS = [
    { id: 'gemma3:latest', label: 'Gemma 3' },
    { id: 'llama3:latest', label: 'Llama 3' },
    { id: 'qwen3.6:latest', label: 'Qwen 3.6' }
];

const INDEX_SUGGESTIONS = [
    { symbol: '^GSPC', name: 'S&P 500' },
    { symbol: '^IXIC', name: 'Nasdaq Composite' },
    { symbol: '^DJI', name: 'Dow Jones' },
    { symbol: '^RUT', name: 'Russell 2000' },
    { symbol: '^FTSE', name: 'FTSE 100' },
    { symbol: '^N225', name: 'Nikkei 225' },
    { symbol: '^HSI', name: 'Hang Seng' },
    { symbol: '^KS11', name: 'KOSPI' },
    { symbol: '^SSEC', name: 'Shanghai Composite' },
    { symbol: '^BVSP', name: 'Bovespa' },
    { symbol: '^AORD', name: 'ASX 200' },
    { symbol: '^GSPTSE', name: 'TSX' }
];

function renderMarketPulseReplyHtml(content) {
    const raw = String(content || '').trim();
    if (!raw) return '';

    const citationMatch = raw.match(/<div\s+class=["']citations["'][^>]*>[\s\S]*$/i);
    const mainRaw = citationMatch ? raw.slice(0, citationMatch.index).trim() : raw;
    const citationsHtml = citationMatch ? citationMatch[0] : '';

    const withLinks = mainRaw.replace(
        /\[([^\]]+)\]\((https?:\/\/[^\s)<>"']+)\)/g,
        (_, text, url) => `<a href="${url}" target="_blank" rel="noopener">${text}</a>`
    );
    const mainHtml = (typeof processMarkdown === 'function'
        ? processMarkdown(withLinks)
        : withLinks)
        .replace(/(<(?:ul|ol)>)\s*<br\s*\/?>/gi, '$1')
        .replace(/<br\s*\/?>\s*(<\/(?:ul|ol)>)/gi, '$1')
        .replace(/(<\/li>)\s*<br\s*\/?>\s*(<li>)/gi, '$1$2');

    return `${mainHtml}${citationsHtml}`;
}

// ===================================================================
// Chat Interface Component
// ===================================================================

Alpine.data('chatInterface', () => ({
    chatHistory: [],
    input: '',
    loading: false,
    requestController: null,
    availableModels: [...DEFAULT_MODELS],
    modelSelect: DEFAULT_MODELS[0].id,
    userChangedModel: false,
    indexInput: '',
    indexSuggestionsOpen: false,
    indexActiveSuggestion: -1,
    indexError: '',
    indexLoading: false,

    get filteredIndexSuggestions() {
        const query = this.indexInput.trim().toLowerCase();
        if (!query) return INDEX_SUGGESTIONS;
        return INDEX_SUGGESTIONS.filter(({ symbol, name }) =>
            `${symbol} ${name}`.toLowerCase().includes(query)
        );
    },

    updateIndexSuggestionPlacement() {
        this.$nextTick(() => {
            requestAnimationFrame(() => {
                const input = this.$refs.indexInput;
                const dropdown = document.getElementById('indexSuggestions');
                if (!input || !dropdown || !this.indexSuggestionsOpen) return;

                const inputRect = input.getBoundingClientRect();
                const dropdownHeight = Math.min(dropdown.scrollHeight, 220);
                const spaceBelow = window.innerHeight - inputRect.bottom - 6;
                const spaceAbove = inputRect.top - 6;
                dropdown.classList.toggle(
                    'above',
                    spaceBelow < dropdownHeight && spaceAbove > spaceBelow
                );
            });
        });
    },

    async loadModels() {
        if (typeof fetchAvailableModels !== 'function') return;

        const data = await fetchAvailableModels();
        if (!data || !Array.isArray(data.models)) {
            return;
        }

        const seen = new Set();
        const normalized = [];
        for (const m of data.models) {
            if (!m || typeof m.id !== 'string') continue;
            const id = m.id.trim();
            if (!id || seen.has(id)) continue;
            seen.add(id);
            const label = (typeof m.label === 'string' && m.label.trim())
                ? m.label.trim()
                : id;
            normalized.push({ id, label });
        }

        if (!normalized.length) {
            return;
        }

        const defaultModel = typeof data.default_model === 'string'
            ? data.default_model.trim()
            : '';
        const targetModel = (
            this.userChangedModel
            && normalized.some(m => m.id === this.modelSelect)
        )
            ? this.modelSelect
            : (normalized.some(m => m.id === defaultModel)
                ? defaultModel
                : normalized[0].id);

        this.availableModels = normalized;
        this.modelSelect = targetModel;
        this.$nextTick(() => {
            this.modelSelect = targetModel;
            const selectEl = this.$el?.querySelector?.('.model-select-wrap select');
            if (selectEl && selectEl.value !== targetModel) {
                selectEl.value = targetModel;
            }
        });
    },
    
    init() {
        this.loadModels();

        // Focus input on load and sync initial select value after x-for renders
        this.$nextTick(() => {
            const selectEl = this.$el?.querySelector?.('.model-select-wrap select');
            if (selectEl && selectEl.value !== this.modelSelect) {
                selectEl.value = this.modelSelect;
            }
            this.$refs.chatInput?.focus();
        });
        
        // Listen for analyze-stock events from modal
        window.addEventListener('analyze-stock', (e) => {
            if (e.detail) {
                this.sendMessage(`Analyze ${e.detail}`);
            }
        });
    },
    
    async sendMessage(message = null) {
        const userMessage = message || this.input.trim();
        if (!userMessage || this.loading) return;
        
        // Clear input immediately
        this.input = '';
        
        // Add user message
        this.chatHistory.push({ role: 'user', content: userMessage });
        this.clearEmptyState();
        
        // Show loading
        this.loading = true;
        this.requestController = new AbortController();
        this.$nextTick(() => this.scrollToBottom());
        
        try {
            const data = await sendChatMessage(
                this.chatHistory,
                this.modelSelect,
                this.requestController.signal
            );
            
            // Handle response
            this.handleChatResponse(data);
            
        } catch (error) {
            if (error.name === 'AbortError') {
                this.chatHistory.push({
                    role: 'assistant',
                    content: '<span style="color: var(--text-2);">Processing stopped.</span>'
                });
            } else {
                console.error('Error:', error);
                this.chatHistory.push({
                    role: 'assistant',
                    content: '<span style="color: #e74c3c;">Sorry, something went wrong. Please try again.</span>'
                });
            }
        } finally {
            this.loading = false;
            this.requestController = null;
            this.$nextTick(() => {
                this.scrollToBottom();
                this.$refs.chatInput?.focus();
            });
        }
    },

    moveIndexSelection(direction) {
        const count = this.filteredIndexSuggestions.length;
        if (!count) return;
        this.indexActiveSuggestion = Math.max(
            0,
            Math.min(count - 1, this.indexActiveSuggestion + direction)
        );
    },

    async submitIndex(suggestion = null) {
        if (this.loading || this.indexLoading) return;

        const raw = suggestion
            ? `${suggestion.symbol}|${suggestion.name}`
            : this.indexInput.trim();
        if (!raw) return;

        let symbol;
        let friendly;
        let knownIndex = INDEX_SUGGESTIONS.find(({ symbol, name }) =>
            raw.toLowerCase() === symbol.toLowerCase()
            || raw.toLowerCase() === name.toLowerCase()
        );
        if (!knownIndex) {
            knownIndex = INDEX_SUGGESTIONS.find(({ symbol, name }) =>
                symbol.toLowerCase().includes(raw.toLowerCase())
                || name.toLowerCase().includes(raw.toLowerCase())
            );
        }

        if (knownIndex) {
            ({ symbol, name: friendly } = knownIndex);
        } else if (raw.includes('|')) {
            const [first, second] = raw.split('|').map(value => value.trim());
            if (first.startsWith('^') || /^[A-Z0-9.]{1,6}$/i.test(first)) {
                symbol = first;
                friendly = second || first;
            } else {
                symbol = second;
                friendly = first || second;
            }
        } else {
            const symbolMatch = raw.match(/\^[A-Z0-9.]{1,10}/i);
            symbol = symbolMatch ? symbolMatch[0] : raw.toUpperCase();
            friendly = symbolMatch ? raw.replace(symbolMatch[0], '').trim() || symbol : raw;
        }

        if (!symbol) {
            this.indexError = 'Enter a valid index symbol or choose one from the list.';
            return;
        }

        this.indexLoading = true;
        this.indexError = '';
        try {
            const history = await fetchPriceHistory(symbol, '1d');
            const hasPriceHistory = Array.isArray(history.dates)
                && history.dates.length > 0
                && Array.isArray(history.prices)
                && history.prices.length > 0;
            if (!hasPriceHistory) {
                this.indexError = `No intraday price data found for ${symbol}. Try a Yahoo-style index symbol such as ^GSPC.`;
                return;
            }

            if (this.chatHistory.length > 0 && !window.confirm(
                'Starting a new index search will clear your current conversation. Continue?'
            )) {
                return;
            }

            this.chatHistory = [];
            this.indexInput = '';
            this.indexSuggestionsOpen = false;
            try { await fetch('/chat/reset', { method: 'POST' }); } catch (_) {}
            await this.sendMessage(`index:${symbol}|${friendly}`);
        } catch (error) {
            console.error('Unable to validate index symbol:', error);
            this.indexError = 'Could not validate the index symbol. Please try again.';
        } finally {
            this.indexLoading = false;
        }
    },
    
    handleChatResponse(data) {
        // If analysis HTML provided, add it
        if (data.analysis_html) {
            this.chatHistory.push({
                role: 'assistant',
                content: data.analysis_html,
                isAnalysis: true,
                toolUpdates: data.tool_updates
            });
            // Initialize analysis cards and collapsible sections after DOM update
            this.$nextTick(() => {
                try { if (typeof initAnalysisCards === 'function') initAnalysisCards(); } catch (e) { console.warn('initAnalysisCards failed', e); }
                try { initCollapsibles(); } catch (e) { console.warn('initCollapsibles failed', e); }
                this.scrollToBottom();
            });
        } else if (data.market_pulse_html) {
            this.chatHistory.push({
                role: 'assistant',
                content: data.reply || '',
                marketPulseHtml: data.market_pulse_html,
                isMarketPulse: true,
                toolUpdates: data.tool_updates || [],
                analyzeTicker: ''
            });
            this.$nextTick(() => this.scrollToBottom());
            return;
        }
        
        // Add conversational reply if present
        if (data.reply && !data.analysis_html) {
            this.chatHistory.push({
                role: 'assistant',
                content: data.reply,
                toolUpdates: data.tool_updates,
                analyzeTicker: (typeof data.analyze_ticker === 'string' ? data.analyze_ticker.trim() : '')
            });
            this.$nextTick(() => this.scrollToBottom());
        } else if (data.reply && data.analysis_html) {
            // Store reply but don't display if analysis already shown
            // (Already handled by backend logic)
        }
    },
    
    stopProcessing() {
        if (this.requestController) {
            this.requestController.abort();
        }
    },
    
    reset() {
        if (this.loading) return;
        this.chatHistory = [];
        this.input = '';
        fetch('/chat/reset', { method: 'POST' }).catch(() => {});
        this.$nextTick(() => {
            this.$refs.chatInput?.focus();
        });
    },
    
    clearEmptyState() {
        // Let Alpine handle this via x-show
    },
    
    scrollToBottom() {
        requestAnimationFrame(() => {
            window.scrollTo({
                top: Math.max(document.documentElement.scrollHeight, document.body.scrollHeight),
                behavior: 'smooth'
            });
        });
    },
    
    formatMessage(msg) {
        if (msg && msg.marketPulseHtml) {
            const replyHtml = renderMarketPulseReplyHtml(msg.content);
            const replyBlock = replyHtml
                ? `<div class="market-pulse-reply">${replyHtml}</div>`
                : '';
            return `
                <div class="message">
                    <div class="avatar agent-avatar">T</div>
                    <div class="message-body">
                        <div class="message-label">TickerTalk</div>
                        <div class="message-content agent market-pulse-message">
                            ${msg.marketPulseHtml}
                            ${replyBlock}
                        </div>
                    </div>
                </div>
            `;
        }
        return formatMessage(msg.role, msg.content);
    },
    
    hasMessages() {
        return this.chatHistory.length > 0;
    },
    
    handleKeydown(e) {
        if (e.key === 'Escape' && !this.loading) {
            this.reset();
        }
    }
}));

// ===================================================================
// Theme Toggle Component
// ===================================================================

Alpine.data('themeToggle', () => ({
    theme: 'dark',
    
    init() {
        document.documentElement.setAttribute('data-theme', this.theme);
    },
    
    toggle() {
        this.theme = this.theme === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', this.theme);
        
        // Update any existing charts
        this.updateChartColors();
    },
    
    get icon() {
        return this.theme === 'dark' ? '☀️' : '🌙';
    },
    
    updateChartColors() {
        const chartInstances = window.chartInstances || new Map();
        const isDark = this.theme === 'dark';
        const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
        const tickColor = isDark ? '#64748b' : '#94a3b8';
        const tooltipBg = isDark ? 'rgba(26,29,39,0.95)' : 'rgba(255,255,255,0.98)';
        const tooltipTitle = isDark ? '#f1f5f9' : '#0f172a';
        const tooltipBody = isDark ? '#94a3b8' : '#475569';
        const tooltipBorder = isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)';
        
        chartInstances.forEach((chart) => {
            if (!chart || !chart.options) return;
            if (chart.options.scales) {
                ['x', 'y'].forEach(axis => {
                    const axisCfg = chart.options.scales[axis];
                    if (axisCfg) {
                        if (axisCfg.grid) axisCfg.grid.color = gridColor;
                        if (axisCfg.ticks) axisCfg.ticks.color = tickColor;
                    }
                });
            }
            if (chart.options.plugins && chart.options.plugins.tooltip) {
                const tooltip = chart.options.plugins.tooltip;
                tooltip.backgroundColor = tooltipBg;
                tooltip.titleColor = tooltipTitle;
                tooltip.bodyColor = tooltipBody;
                tooltip.borderColor = tooltipBorder;
            }
            if (typeof chart.update === 'function') {
                chart.update('none');
            }
        });
    }
}));

// ===================================================================
// Market Overview Component
// ===================================================================

const MARKET_OVERVIEW_CACHE_KEY = 'tickertalk_market_overview_v1';
const MARKET_OVERVIEW_CACHE_MAX_AGE_MS = 15 * 60 * 1000;

function readCachedMarketOverview() {
    try {
        const raw = localStorage.getItem(MARKET_OVERVIEW_CACHE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || !parsed.data || !parsed.savedAt) return null;
        if (Date.now() - Number(parsed.savedAt) > MARKET_OVERVIEW_CACHE_MAX_AGE_MS) return null;
        return parsed.data;
    } catch (_) {
        return null;
    }
}

function writeCachedMarketOverview(data) {
    try {
        if (!data || typeof data !== 'object') return;
        localStorage.setItem(
            MARKET_OVERVIEW_CACHE_KEY,
            JSON.stringify({ savedAt: Date.now(), data })
        );
    } catch (_) {
        // ignore storage quota/privacy errors
    }
}

Alpine.data('marketOverview', () => ({
    data: null,
    loading: false,
    refreshInterval: null,
    activeMarketSection: null,
    
    async init() {
        // Hydrate immediately from localStorage so the Live Session Summary
        // renders on frame 1 without a blank pause, then refresh in background.
        const cached = readCachedMarketOverview();
        if (cached) {
            this.applyMarketData(cached);
        }
        await this.loadMarketData();
        
        // Auto-refresh every 5 minutes
        this.refreshInterval = setInterval(() => {
            this.loadMarketData();
        }, 5 * 60 * 1000);
        
        // Cleanup on unmount
        this.$watch('$el', (value) => {
            if (!value && this.refreshInterval) {
                clearInterval(this.refreshInterval);
            }
        });
    },

    applyMarketData(payload) {
        if (!payload) return;
        this.data = payload;
        if (this.activeMarketSection && !this.getSectionItems(this.activeMarketSection).length) {
            this.activeMarketSection = null;
        }
        if (!this.activeMarketSection) {
            if ((this.mostActive || []).length) {
                this.activeMarketSection = 'most_active';
            } else if ((this.gainers || []).length) {
                this.activeMarketSection = 'gainers';
            } else if ((this.movers || []).length) {
                this.activeMarketSection = 'movers';
            } else if ((this.losers || []).length) {
                this.activeMarketSection = 'losers';
            }
        }
    },
    
    async loadMarketData() {
        this.loading = true;
        try {
            const fresh = await fetchMarketOverview();
            if (fresh) {
                this.applyMarketData(fresh);
                writeCachedMarketOverview(fresh);
            }
        } catch (err) {
            console.error('Error loading market overview:', err);
        } finally {
            this.loading = false;
        }
    },

    getSectionItems(section) {
        switch (section) {
            case 'most_active':
                return this.mostActive;
            case 'gainers':
                return this.gainers;
            case 'movers':
                return this.movers;
            case 'losers':
                return this.losers;
            default:
                return [];
        }
    },

    toggleSection(section) {
        if (!this.getSectionItems(section).length) {
            return;
        }
        // Lock the document scroll during the DOM changes to eliminate any
        // visual jump. This uses the common "body position:fixed" trick:
        // capture the current scroll, fix body position, perform the toggle,
        // then restore the scroll and body positioning after the transition.
        const prevScroll = window.scrollY || window.pageYOffset || 0;
        const prevActive = document.activeElement;
        const prevBodyPosition = document.body.style.position || '';
        const prevBodyTop = document.body.style.top || '';
        const prevBodyWidth = document.body.style.width || '';

        try {
            document.body.classList.add('scroll-locked');
            document.body.style.position = 'fixed';
            document.body.style.left = '0';
            document.body.style.top = `-${prevScroll}px`;
            document.body.style.width = '100%';
        } catch (e) {
            // ignore
        }

        this.activeMarketSection = this.activeMarketSection === section ? null : section;

        const restoreDelay = 400; // match Alpine collapse timing
        setTimeout(() => {
            try {
                document.body.classList.remove('scroll-locked');
                document.body.style.position = prevBodyPosition;
                document.body.style.left = '';
                document.body.style.top = prevBodyTop;
                document.body.style.width = prevBodyWidth;
                window.scrollTo({ top: prevScroll, behavior: 'auto' });
                if (prevActive && typeof prevActive.focus === 'function') {
                    prevActive.focus({ preventScroll: true });
                }
            } catch (e) {
                // ignore
            }
        }, restoreDelay);
    },

    closeOverlay() {
        // Preserve API for buttons that call closeOverlay — simply collapse
        this.activeMarketSection = null;
        try { document.body.classList.remove('scroll-locked'); } catch (e) {}
    },

    isSectionActive(section) {
        return this.activeMarketSection === section;
    },

    get activeSectionItems() {
        return this.getSectionItems(this.activeMarketSection);
    },

    get activeSectionLabel() {
        const labels = {
            most_active: 'Most Active',
            gainers: 'Top Gainers',
            movers: 'Top Movers',
            losers: 'Top Losers'
        };
        return labels[this.activeMarketSection] || '';
    },

    get activeSectionShowVolume() {
        return this.activeMarketSection === 'most_active';
    },
    
    get hasData() {
        return this.data !== null;
    },
    
    get mostActive() {
        return this.data?.most_active || [];
    },
    
    get gainers() {
        return this.data?.gainers || [];
    },
    
    get movers() {
        return this.data?.movers || [];
    },
    
    get losers() {
        return this.data?.losers || [];
    },
    
    get indices() {
        return this.data?.indices || [];
    },
    
    get marketSummary() {
        if (!this.data) return null;
        
        const indices = this.indices.filter(Boolean);
        const movers = this.movers.filter(Boolean);
        const losers = this.losers.filter(Boolean);
        
        if (!indices.length && !movers.length && !losers.length) {
            return null;
        }
        
        const marketOpen = isMarketOpenNow();
        const trendScore = indices.length ? averageChange(indices) : averageChange(movers.concat(losers));
        const trendPositive = trendScore >= 0;
        const trendLabel = trendPositive ? 'higher' : 'lower';
        
        const leadingMover = movers.slice().sort((a, b) => 
            Math.abs(b.change_percent || 0) - Math.abs(a.change_percent || 0)
        )[0];
        const leadingLoser = losers[0];
        
        return {
            marketOpen,
            trendPositive,
            trendLabel,
            indices,
            leadingMover,
            leadingLoser,
            timestamp: this.data.timestamp
        };
    },
    
    formatCardHTML(item, showVolume = false) {
        const isPositive = item.change_percent >= 0;
        const changeIcon = isPositive ? '▲' : '▼';
        const changeClass = isPositive ? 'positive' : 'negative';
        const volumeDisplay = item.volume ? formatVolume(item.volume) : 'N/A';
        
        const logoHTML = item.logo_url
            ? `<img src="${item.logo_url}" alt="${item.symbol}" class="market-card-logo" onerror="this.style.display='none'"/>`
            : '';
        
        let metricsHTML = `
            <div class="market-card-price">$${item.price.toFixed(2)}</div>
            <div class="market-card-change ${changeClass}" title="Volume: ${volumeDisplay}">
                <span>${changeIcon}</span>
                <span class="market-card-change-value">${isPositive ? '+' : ''}${item.change_percent.toFixed(2)}%</span>
            </div>
        `;
        
        if (showVolume) {
            metricsHTML += `<div class="market-card-volume">Vol: ${volumeDisplay}</div>`;
        }
        
        return `
            <div class="market-card-header">
                <div class="market-card-main">
                    <div class="market-card-symbol">${item.symbol}</div>
                    <div class="market-card-name">${item.name}</div>
                </div>
                ${logoHTML}
            </div>
            <div class="market-card-metrics">
                ${metricsHTML}
            </div>
        `;
    },
    
    // Utility function references for template use
    prettyIndexName(symbol) {
        return prettyIndexName(symbol);
    },
    
    formatSignedPercent(value) {
        return formatSignedPercent(value);
    },
    
    formatBrowserLocalTimestamp(timestamp) {
        return formatBrowserLocalTimestamp(timestamp);
    }
}));

// ===================================================================
// Stock Modal Component
// ===================================================================

const _OWNERSHIP_CACHE_TTL_MS = 5 * 60 * 1000;
const _ownershipCache = new Map();
const _ownershipInFlight = new Map();

function _extractOwnershipPayload(data) {
    const ownership = (data && (data.ownership || (data.get && typeof data.get === 'function' && data.get('ownership')))) || null;
    if (!ownership || typeof ownership !== 'object') return null;
    const allNull = Object.values(ownership).every(v => v === null || v === undefined || v === '');
    return allNull ? null : ownership;
}

function _getCachedOwnership(symbol) {
    const key = String(symbol || '').trim().toUpperCase();
    if (!key) return null;
    const entry = _ownershipCache.get(key);
    if (!entry) return null;
    if (Date.now() - entry.at > _OWNERSHIP_CACHE_TTL_MS) {
        _ownershipCache.delete(key);
        return null;
    }
    return entry.data;
}

function fetchStockOwnership(symbol) {
    const key = String(symbol || '').trim().toUpperCase();
    if (!key || key.startsWith('^')) return Promise.resolve(null);

    const cached = _getCachedOwnership(key);
    if (cached !== null) return Promise.resolve(cached);

    if (_ownershipInFlight.has(key)) {
        return _ownershipInFlight.get(key);
    }

    const req = fetch(`/api/stock-info?symbol=${encodeURIComponent(key)}`)
        .then(r => (r.ok ? r.json() : null))
        .then(data => {
            const ownership = _extractOwnershipPayload(data);
            if (ownership) {
                _ownershipCache.set(key, { data: ownership, at: Date.now() });
                return ownership;
            }
            return null;
        })
        .catch(() => null)
        .finally(() => {
            _ownershipInFlight.delete(key);
        });

    _ownershipInFlight.set(key, req);
    return req;
}

window.prefetchStockOwnership = function(symbol) {
    fetchStockOwnership(symbol).catch(() => {});
};

Alpine.data('stockModal', () => ({
    isOpen: false,
    currentStock: null,
    ownershipLoading: false,
    _openSeq: 0,

    open(item) {
        const seq = ++this._openSeq;
        const symbol = String((item && item.symbol) || '').trim().toUpperCase();
        const isIdx = symbol.startsWith('^');
        const cached = isIdx ? null : (item && item.ownership ? item.ownership : _getCachedOwnership(symbol));

        this.currentStock = { ...(item || {}), ownership: cached || null };
        this.ownershipLoading = !isIdx && !cached;
        this.isOpen = true;
        document.body.style.overflow = 'hidden';

        if (isIdx || cached) return;

        fetchStockOwnership(symbol)
            .then(ownership => {
                if (seq !== this._openSeq || !this.currentStock) return;
                this.currentStock = { ...this.currentStock, ownership: ownership || {} };
            })
            .finally(() => {
                if (seq === this._openSeq) {
                    this.ownershipLoading = false;
                }
            });
    },

    close() {
        this._openSeq++;
        this.isOpen = false;
        this.ownershipLoading = false;
        this.currentStock = null;
        document.body.style.overflow = 'auto';
    },

    get isIndex() {
        return String((this.currentStock && this.currentStock.symbol) || '').trim().startsWith('^');
    },

    get showOwnershipSection() {
        return Boolean(this.currentStock && !this.isIndex);
    },

    ownershipDisplay(field) {
        const own = this.currentStock && this.currentStock.ownership;
        const val = own && own[field];
        if (!val || val === 'N/A' || val === 'Ownership data unavailable') {
            return 'Unavailable';
        }
        return val;
    },

    isOwnershipUnavailable(field) {
        if (this.ownershipLoading) return false;
        const own = this.currentStock && this.currentStock.ownership;
        const val = own && own[field];
        return !val || val === 'N/A' || val === 'Ownership data unavailable';
    },
    
    get stock() {
        return this.currentStock || {};
    },
    
    get isPositive() {
        return (this.stock.change_percent || 0) >= 0;
    },
    
    get changeIcon() {
        return this.isPositive ? '▲' : '▼';
    },
    
    get changeClass() {
        return this.isPositive ? 'positive' : 'negative';
    },
    
    get changeText() {
        const percent = this.stock.change_percent || 0;
        return `${percent >= 0 ? '+' : ''}${percent.toFixed(2)}%`;
    },
    
    get formattedMarketCap() {
        return formatMarketCap(this.stock.market_cap);
    },
    
    get formattedVolume() {
        return this.stock.volume ? formatVolume(this.stock.volume) : 'N/A';
    },
    
    async analyze() {
        const symbol = this.stock.symbol;
        this.close();
        // Wait for next tick to ensure modal is closed
        await this.$nextTick();
        // Dispatch custom event that chat interface will listen to
        window.dispatchEvent(new CustomEvent('analyze-stock', { detail: symbol }));
    }
}));

// ===================================================================
// Chart Component
// ===================================================================

Alpine.data('stockChart', (ticker) => ({
    ticker: ticker,
    chartId: `chart_${ticker}_${Date.now()}`,
    visible: false,
    loading: false,
    currentPeriod: '1d',
    chartInstance: null,
    
    init() {
        if (!window.chartInstances) {
            window.chartInstances = new Map();
        }
    },
    
    async toggle() {
        this.visible = !this.visible;
        
        if (this.visible && !this.chartInstance) {
            await this.loadChart(this.currentPeriod);
        }
    },
    
    async changePeriod(period) {
        if (this.currentPeriod === period) return;
        this.currentPeriod = period;
        await this.loadChart(period);
    },
    
    async loadChart(period) {
        this.loading = true;
        
        try {
            const data = await fetchPriceHistory(this.ticker, period);
            
            if (data && data.dates && data.prices) {
                this.renderChart(data.dates, data.prices, period, data.volumes || []);
            }
        } catch (err) {
            console.error('Error loading chart:', err);
        } finally {
            this.loading = false;
        }
    },
    
    renderChart(dates, prices, period, volumes = []) {
        const canvasId = `canvas_${this.chartId}`;
        const canvas = document.getElementById(canvasId);
        if (!canvas) return;
        
        const ctx = canvas.getContext('2d');
        
        // Destroy existing chart
        if (this.chartInstance) {
            try {
                this.chartInstance.destroy();
            } catch (e) {
                console.error('Error destroying chart:', e);
            }
        }
        
        // Chart configuration
        const isDark = document.documentElement.getAttribute('data-theme') !== 'light';
        const gridColor = isDark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
        const tickColor = isDark ? '#64748b' : '#94a3b8';
        const trendPositive = prices[prices.length - 1] >= prices[0];
        const color = trendPositive ? '#10b981' : '#ef4444';
        const safeVolumes = Array.isArray(volumes)
            ? dates.map((_, idx) => {
                const v = idx < volumes.length ? Number(volumes[idx]) : NaN;
                return Number.isFinite(v) && v >= 0 ? v : null;
            })
            : [];
        const positiveVolumes = safeVolumes.filter(v => typeof v === 'number' && v > 0);
        const hasVolume = positiveVolumes.length > 0;
        const maxVolume = hasVolume ? Math.max(...positiveVolumes) : 0;

        const formatVol = (val) => {
            const num = Number(val);
            if (!Number.isFinite(num) || num < 0) return '—';
            if (num >= 1e9) return `${(num / 1e9).toFixed(2)}B`;
            if (num >= 1e6) return `${(num / 1e6).toFixed(2)}M`;
            if (num >= 1e3) return `${(num / 1e3).toFixed(1)}K`;
            return Math.round(num).toLocaleString();
        };

        const datasets = [{
            type: 'line',
            label: hasVolume ? 'Price' : '',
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
            const upBar = isDark ? 'rgba(16, 185, 129, 0.34)' : 'rgba(16, 185, 129, 0.28)';
            const downBar = isDark ? 'rgba(239, 68, 68, 0.34)' : 'rgba(239, 68, 68, 0.28)';
            const volColors = safeVolumes.map((_, idx) => {
                const curr = Number(prices[idx]);
                const prev = idx > 0 ? Number(prices[idx - 1]) : NaN;
                if (Number.isFinite(curr) && Number.isFinite(prev)) {
                    return curr >= prev ? upBar : downBar;
                }
                return trendPositive ? upBar : downBar;
            });
            datasets.push({
                type: 'bar',
                label: 'Volume',
                data: safeVolumes,
                yAxisID: 'yVolume',
                isVolumeBar: true,
                backgroundColor: volColors,
                borderColor: volColors,
                borderWidth: 0,
                borderRadius: 2,
                barPercentage: 0.78,
                categoryPercentage: 0.88,
                maxBarThickness: 18,
                order: 2
            });
        }

        const validPrices = prices.filter(p => typeof p === 'number' && Number.isFinite(p));
        const yScale = {
            position: 'left',
            beginAtZero: false,
            grid: { color: gridColor },
            ticks: {
                color: tickColor,
                callback: (value) => '$' + Number(value).toFixed(2)
            }
        };
        if (hasVolume && validPrices.length > 0) {
            const minP = Math.min(...validPrices);
            const maxP = Math.max(...validPrices);
            const range = maxP - minP;
            yScale.suggestedMin = Math.max(0, minP - (range > 0 ? range * 0.30 : Math.max(Math.abs(minP) * 0.01, 0.5)));
            yScale.suggestedMax = maxP + (range > 0 ? range * 0.06 : Math.max(Math.abs(maxP) * 0.005, 0.25));
        }

        const scales = {
            y: yScale,
            x: {
                grid: { color: gridColor },
                ticks: {
                    color: tickColor,
                    maxRotation: 45,
                    minRotation: 45,
                    maxTicksLimit: period === '1d' ? 10 : (period === '5d' ? 5 : 8)
                }
            }
        };
        if (hasVolume) {
            scales.yVolume = {
                type: 'linear',
                position: 'right',
                display: false,
                beginAtZero: true,
                min: 0,
                max: maxVolume * 4.4,
                grid: { display: false }
            };
        }
        
        this.chartInstance = new Chart(ctx, {
            type: 'line',
            data: {
                labels: dates,
                datasets
            },
            options: {
                responsive: true,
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
                            label: (context) => {
                                const y = context.parsed && context.parsed.y;
                                if (y == null) return '';
                                if (context.dataset && context.dataset.isVolumeBar) {
                                    return 'Volume: ' + formatVol(y);
                                }
                                return (hasVolume ? 'Price: ' : '') + '$' + Number(y).toFixed(2);
                            }
                        }
                    }
                },
                scales
            }
        });
        
        window.chartInstances.set(this.chartId, this.chartInstance);
    },
    
    get toggleButtonText() {
        return this.visible ? 'Hide Chart ▲' : 'Show Chart ▼';
    }
}));

// ===================================================================
// Scroll Indicator Component
// ===================================================================

Alpine.data('scrollIndicator', () => ({
    visible: false,
    
    init() {
        window.addEventListener('scroll', () => {
            this.checkScroll();
        }, { passive: true });
    },
    
    checkScroll() {
        const scrollHeight = Math.max(
            document.documentElement.scrollHeight,
            document.body.scrollHeight
        );
        const distFromBottom = scrollHeight - window.scrollY - window.innerHeight;
        this.visible = distFromBottom > 200;
    },
    
    scrollToBottom() {
        requestAnimationFrame(() => {
            window.scrollTo({
                top: Math.max(document.documentElement.scrollHeight, document.body.scrollHeight),
                behavior: 'smooth'
            });
        });
    }
}));

} // End registerAlpineComponents

if (window.Alpine && typeof window.Alpine.data === 'function') {
    try {
        registerAlpineComponents();
    } catch (e) {
        console.error('Failed to register Alpine components:', e);
    }
} else {
    document.addEventListener('alpine:init', registerAlpineComponents);
}

// After registering components, re-initialize Alpine tree so elements using x-data callable factories
// (e.g., those that were parsed earlier) are re-bound to the real implementations.
function tryReinitAlpine() {
    try {
        if (window.Alpine && typeof window.Alpine.initTree === 'function') {
            window.Alpine.initTree(document.body);
        }
    } catch (e) {
        console.warn('Alpine re-init failed:', e);
    }
}

// If Alpine is already present, schedule a re-init after a short delay to allow registration.
setTimeout(tryReinitAlpine, 50);
