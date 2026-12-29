/**
 * Chat Interface Alpine Component
 */
window.registerChatInterfaceComponent = function registerChatInterfaceComponent() {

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
};
