/**
 * Multi-Horizon Buy Recommendations Alpine Component
 * Displays Short-Term (1W), Medium-Term (3M), and Long-Term (6–12M) Buy ideas on the home page.
 */
window.registerBuyRecommendationsComponent = function registerBuyRecommendationsComponent() {

const BUY_RECS_CACHE_KEY = 'tickertalk_buy_recs_v2';
const BUY_RECS_CACHE_MAX_AGE_MS = 30 * 60 * 1000;
const BUY_RECS_STALE_REFRESH_MS = 15 * 60 * 1000;
const WARMING_POLL_DELAY_MS = 3000;
const MAX_WARMING_POLLS = 8;

const HORIZON_TABS = [
    { key: 'short', label: 'Short-Term', timeframe: '1W', weights: '80% Tech · 20% Sent' },
    { key: 'medium', label: 'Medium-Term', timeframe: '3M', weights: '55% Fund · 35% Tech · 10% Sent' },
    { key: 'long', label: 'Long-Term', timeframe: '6–12M', weights: '80% Fund · 20% Tech' },
];

function readCachedBuyRecs() {
    try {
        const raw = localStorage.getItem(BUY_RECS_CACHE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || !parsed.data || !parsed.savedAt) return null;
        const ageMs = Date.now() - Number(parsed.savedAt);
        if (ageMs > BUY_RECS_CACHE_MAX_AGE_MS) return null;
        return { data: parsed.data, ageMs };
    } catch (_) {
        return null;
    }
}

function writeCachedBuyRecs(data) {
    try {
        if (!data || typeof data !== 'object' || data.status !== 'ready') return;
        localStorage.setItem(
            BUY_RECS_CACHE_KEY,
            JSON.stringify({ savedAt: Date.now(), data })
        );
    } catch (_) {
        // ignore storage quota/privacy errors
    }
}

Alpine.data('buyRecommendations', () => ({
    tabs: HORIZON_TABS,
    activePanel: null, // null | 'buy' | 'sell'
    activeHorizon: 'short',
    activeSellHorizon: 'short',
    data: null,
    status: 'loading', // 'loading' | 'warming' | 'ready' | 'unavailable'
    refreshing: false,
    pollTimer: null,
    pollCount: 0,
    refreshInterval: null,

    async init() {
        const cached = readCachedBuyRecs();
        if (cached && cached.data && cached.data.status === 'ready') {
            this.data = cached.data;
            this.status = 'ready';
            if (cached.ageMs > BUY_RECS_STALE_REFRESH_MS) {
                this.loadRecommendations(false);
            }
        } else {
            await this.loadRecommendations(false);
        }

        this.refreshInterval = setInterval(() => {
            this.loadRecommendations(false);
        }, BUY_RECS_STALE_REFRESH_MS);

        this.$watch('$el', (value) => {
            if (!value) {
                this.clearTimers();
            }
        });
    },

    clearTimers() {
        if (this.pollTimer) {
            clearTimeout(this.pollTimer);
            this.pollTimer = null;
        }
        if (this.refreshInterval) {
            clearInterval(this.refreshInterval);
            this.refreshInterval = null;
        }
    },

    async loadRecommendations(forceRefresh = false) {
        if (this.pollTimer) {
            clearTimeout(this.pollTimer);
            this.pollTimer = null;
        }
        if (forceRefresh) {
            this.refreshing = true;
            this.pollCount = 0;
        } else if (!this.data) {
            this.status = 'loading';
        }

        try {
            const payload = await fetchBuyRecommendations(forceRefresh);
            if (!payload || typeof payload !== 'object') {
                if (!this.data) {
                    this.status = 'unavailable';
                }
                return;
            }

            if (payload.status === 'ready') {
                this.data = payload;
                this.status = 'ready';
                this.pollCount = 0;
                writeCachedBuyRecs(payload);
            } else if (payload.status === 'warming') {
                if (!this.data) {
                    this.status = 'warming';
                }
                if (this.pollCount < MAX_WARMING_POLLS) {
                    this.pollCount += 1;
                    this.pollTimer = setTimeout(() => {
                        this.loadRecommendations(false);
                    }, WARMING_POLL_DELAY_MS);
                } else if (!this.data) {
                    this.status = 'unavailable';
                }
            } else {
                if (!this.data) {
                    this.status = 'unavailable';
                }
            }
        } catch (err) {
            console.error('Error loading buy recommendations:', err);
            if (!this.data) {
                this.status = 'unavailable';
            }
        } finally {
            this.refreshing = false;
        }
    },

    togglePanel(panel) {
        this.activePanel = this.activePanel === panel ? null : panel;
    },

    isPanelActive(panel) {
        return this.activePanel === panel;
    },

    selectHorizon(horizonKey) {
        if (this.activeHorizon === horizonKey) return;
        this.activeHorizon = horizonKey;
    },

    selectSellHorizon(horizonKey) {
        if (this.activeSellHorizon === horizonKey) return;
        this.activeSellHorizon = horizonKey;
    },

    handleTabKeydown(event, index) {
        if (event.key === 'ArrowRight') {
            event.preventDefault();
            const next = (index + 1) % this.tabs.length;
            this.activeHorizon = this.tabs[next].key;
            this.$nextTick(() => {
                const el = document.getElementById(`buyRecTab-${this.activeHorizon}`);
                if (el) el.focus();
            });
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            const prev = (index - 1 + this.tabs.length) % this.tabs.length;
            this.activeHorizon = this.tabs[prev].key;
            this.$nextTick(() => {
                const el = document.getElementById(`buyRecTab-${this.activeHorizon}`);
                if (el) el.focus();
            });
        }
    },

    handleSellTabKeydown(event, index) {
        if (event.key === 'ArrowRight') {
            event.preventDefault();
            const next = (index + 1) % this.tabs.length;
            this.activeSellHorizon = this.tabs[next].key;
            this.$nextTick(() => {
                const el = document.getElementById(`sellRecTab-${this.activeSellHorizon}`);
                if (el) el.focus();
            });
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            const prev = (index - 1 + this.tabs.length) % this.tabs.length;
            this.activeSellHorizon = this.tabs[prev].key;
            this.$nextTick(() => {
                const el = document.getElementById(`sellRecTab-${this.activeSellHorizon}`);
                if (el) el.focus();
            });
        }
    },

    analyzePick(item) {
        if (!item || !item.symbol) return;
        window.dispatchEvent(new CustomEvent('analyze-stock', {
            detail: {
                symbol: item.symbol,
                stock: {
                    symbol: item.symbol,
                    name: item.name,
                    price: item.price,
                    change_percent: item.change_percent,
                    logo_url: item.logo_url,
                },
            },
        }));
    },

    get activeItems() {
        if (!this.data || !this.data.horizons) return [];
        return this.data.horizons[this.activeHorizon] || [];
    },

    get activeSellItems() {
        if (!this.data || !this.data.sell_horizons) return [];
        return this.data.sell_horizons[this.activeSellHorizon] || [];
    },

    get activeTabMeta() {
        return this.tabs.find((t) => t.key === this.activeHorizon) || this.tabs[0];
    },

    get activeSellTabMeta() {
        return this.tabs.find((t) => t.key === this.activeSellHorizon) || this.tabs[0];
    },

    getCount(horizonKey) {
        if (!this.data || !this.data.counts) return null;
        const val = this.data.counts[horizonKey];
        return typeof val === 'number' ? val : null;
    },

    getSellCount(horizonKey) {
        if (!this.data || !this.data.sell_counts) return null;
        const val = this.data.sell_counts[horizonKey];
        return typeof val === 'number' ? val : null;
    },

    get totalBuyCount() {
        if (!this.data || !this.data.horizons) return null;
        const unique = new Set();
        for (const list of Object.values(this.data.horizons)) {
            if (Array.isArray(list)) {
                for (const item of list) {
                    if (item && item.symbol) unique.add(item.symbol);
                }
            }
        }
        return unique.size;
    },

    get totalSellCount() {
        if (!this.data || !this.data.sell_horizons) return null;
        const unique = new Set();
        for (const list of Object.values(this.data.sell_horizons)) {
            if (Array.isArray(list)) {
                for (const item of list) {
                    if (item && item.symbol) unique.add(item.symbol);
                }
            }
        }
        return unique.size;
    },

    get updatedLabel() {
        if (!this.data || !this.data.timestamp) return '';
        const formatted = typeof formatBrowserLocalTimestamp === 'function'
            ? formatBrowserLocalTimestamp(this.data.timestamp)
            : this.data.timestamp;
        return this.data.stale ? `Updated ${formatted} · Cached` : `Updated ${formatted}`;
    },

    get disclaimerText() {
        return (this.data && this.data.disclaimer)
            || 'Rule-based signals, not backtested and not personalized investment advice.';
    },

    formatPrice(price) {
        if (typeof price !== 'number' || Number.isNaN(price)) return '—';
        return `$${price.toFixed(2)}`;
    },

    formatChange(pct) {
        if (typeof pct !== 'number' || Number.isNaN(pct)) return '0.00%';
        const sign = pct >= 0 ? '+' : '';
        return `${sign}${pct.toFixed(2)}%`;
    },

    subScorePills(item) {
        const sub = (item && item.sub_scores) || {};
        const pills = [];
        if (typeof sub.fundamental === 'number') {
            pills.push({ label: 'Fund', value: sub.fundamental });
        }
        if (typeof sub.technical === 'number') {
            pills.push({ label: 'Tech', value: sub.technical });
        }
        if (typeof sub.sentiment === 'number') {
            pills.push({ label: 'Sent', value: sub.sentiment });
        }
        return pills;
    },
}));
};
