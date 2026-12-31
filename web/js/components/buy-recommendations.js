/**
 * Multi-Horizon Buy Recommendations Alpine Component
 * Displays Short-Term (1W), Medium-Term (3M), and Long-Term (6–12M) Buy ideas on the home page.
 */
window.registerBuyRecommendationsComponent = function registerBuyRecommendationsComponent() {

const BUY_RECS_CACHE_KEY = 'tickertalk_buy_recs_v4';
const BUY_RECS_CACHE_MAX_AGE_MS = 30 * 60 * 1000;
const BUY_RECS_STALE_REFRESH_MS = 15 * 60 * 1000;
const WARMING_POLL_DELAY_MS = 3000;
const MAX_WARMING_POLLS = 8;

const HORIZON_TABS = [
    { key: 'short', label: 'Short-Term', timeframe: '1W', weights: '80% Tech · 20% Sent' },
    { key: 'medium', label: 'Medium-Term', timeframe: '3M', weights: '55% Fund · 35% Tech · 10% Sent' },
    { key: 'long', label: 'Long-Term', timeframe: '6–12M', weights: '80% Fund · 20% Tech' },
];

const HORIZON_WEIGHT_CONFIG = {
    short: [
        { key: 'technical', label: 'Technical', weight: 0.80, detailKey: 'technical_summary' },
        { key: 'sentiment', label: 'Sentiment', weight: 0.20, detailKey: 'sentiment_summary' },
    ],
    medium: [
        { key: 'fundamental', label: 'Fundamental', weight: 0.55, detailKey: 'fundamental_summary' },
        { key: 'technical', label: 'Technical', weight: 0.35, detailKey: 'technical_summary' },
        { key: 'sentiment', label: 'Sentiment', weight: 0.10, detailKey: 'sentiment_summary' },
    ],
    long: [
        { key: 'fundamental', label: 'Fundamental', weight: 0.80, detailKey: 'fundamental_summary' },
        { key: 'technical', label: 'Technical', weight: 0.20, detailKey: 'technical_summary' },
    ],
};

const RATING_THRESHOLD_TEXT = 'BUY ≥ 70 · HOLD 40–69 · SELL < 40';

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
    selectedPick: null,
    data: null,
    status: 'loading', // 'loading' | 'warming' | 'ready' | 'unavailable'
    refreshing: false,
    pollTimer: null,
    pollCount: 0,
    refreshInterval: null,
    _onHomeDrawerOpen: null,

    async init() {
        this._onHomeDrawerOpen = (e) => {
            if (e && e.detail && e.detail.source !== 'recs') {
                this.activePanel = null;
                this.selectedPick = null;
            }
        };
        window.addEventListener('home-drawer-open', this._onHomeDrawerOpen);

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
        if (this._onHomeDrawerOpen) {
            window.removeEventListener('home-drawer-open', this._onHomeDrawerOpen);
            this._onHomeDrawerOpen = null;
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
                this.syncSelectedPick();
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

    syncSelectedPick() {
        if (!this.selectedPick) return;
        const pool = this.selectedPick.rating === 'sell'
            ? this.activeSellItems
            : (this.selectedPick.rating === 'watchlist' ? this.activeWatchlistItems : this.activeItems);
        const match = pool.find(
            (item) => item && item.symbol === this.selectedPick.symbol
        );
        this.selectedPick = match || null;
    },

    scrollDrawerIntoView(target, delayMs = 280) {
        this.$nextTick(() => {
            if (typeof window.scrollRevealIntoView === 'function') {
                window.scrollRevealIntoView(target, { delayMs });
            }
        });
    },

    togglePanel(panel) {
        const nextPanel = this.activePanel === panel ? null : panel;
        this.activePanel = nextPanel;
        this.selectedPick = null;
        if (nextPanel) {
            window.dispatchEvent(new CustomEvent('home-drawer-open', { detail: { source: 'recs' } }));
            const drawerSelector = nextPanel === 'buy' ? '#buyRecsCollapsible' : '#sellRecsCollapsible';
            this.scrollDrawerIntoView(drawerSelector, 280);
        }
    },

    isPanelActive(panel) {
        return this.activePanel === panel;
    },

    selectHorizon(horizonKey) {
        if (this.activeHorizon === horizonKey) return;
        this.activeHorizon = horizonKey;
        this.selectedPick = null;
        if (this.activeItems.length > 0) {
            this.scrollDrawerIntoView('#buyRecsCollapsible .buy-recs-grid', 60);
        }
    },

    selectSellHorizon(horizonKey) {
        if (this.activeSellHorizon === horizonKey) return;
        this.activeSellHorizon = horizonKey;
        this.selectedPick = null;
        if (this.activeSellItems.length > 0) {
            this.scrollDrawerIntoView('#sellRecsCollapsible .buy-recs-grid', 60);
        }
    },

    handleTabKeydown(event, index) {
        if (event.key === 'ArrowRight') {
            event.preventDefault();
            const next = (index + 1) % this.tabs.length;
            this.activeHorizon = this.tabs[next].key;
            this.selectedPick = null;
            this.$nextTick(() => {
                const el = document.getElementById(`buyRecTab-${this.activeHorizon}`);
                if (el) el.focus();
            });
            if (this.activeItems.length > 0) {
                this.scrollDrawerIntoView('#buyRecsCollapsible .buy-recs-grid', 60);
            }
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            const prev = (index - 1 + this.tabs.length) % this.tabs.length;
            this.activeHorizon = this.tabs[prev].key;
            this.selectedPick = null;
            this.$nextTick(() => {
                const el = document.getElementById(`buyRecTab-${this.activeHorizon}`);
                if (el) el.focus();
            });
            if (this.activeItems.length > 0) {
                this.scrollDrawerIntoView('#buyRecsCollapsible .buy-recs-grid', 60);
            }
        }
    },

    handleSellTabKeydown(event, index) {
        if (event.key === 'ArrowRight') {
            event.preventDefault();
            const next = (index + 1) % this.tabs.length;
            this.activeSellHorizon = this.tabs[next].key;
            this.selectedPick = null;
            this.$nextTick(() => {
                const el = document.getElementById(`sellRecTab-${this.activeSellHorizon}`);
                if (el) el.focus();
            });
            if (this.activeSellItems.length > 0) {
                this.scrollDrawerIntoView('#sellRecsCollapsible .buy-recs-grid', 60);
            }
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            const prev = (index - 1 + this.tabs.length) % this.tabs.length;
            this.activeSellHorizon = this.tabs[prev].key;
            this.selectedPick = null;
            this.$nextTick(() => {
                const el = document.getElementById(`sellRecTab-${this.activeSellHorizon}`);
                if (el) el.focus();
            });
            if (this.activeSellItems.length > 0) {
                this.scrollDrawerIntoView('#sellRecsCollapsible .buy-recs-grid', 60);
            }
        }
    },

    isPickSelected(item) {
        if (!this.selectedPick || !item) return false;
        return (
            this.selectedPick.symbol === item.symbol &&
            this.selectedPick.rating === item.rating &&
            (this.selectedPick.horizon || '') === (item.horizon || '')
        );
    },

    inspectPick(item) {
        if (!item || !item.symbol) return;
        if (this.isPickSelected(item)) {
            this.selectedPick = null;
        } else {
            this.selectedPick = item;
            const breakdownSelector = item.rating === 'sell' ? '#sellRecBreakdown' : '#buyRecBreakdown';
            this.scrollDrawerIntoView(breakdownSelector, 280);
        }
    },

    buildScoreBreakdown(item) {
        if (!item) return null;
        const horizon = item.horizon
            || (item.rating === 'sell' ? this.activeSellHorizon : this.activeHorizon)
            || 'short';
        const config = HORIZON_WEIGHT_CONFIG[horizon] || HORIZON_WEIGHT_CONFIG.short;
        const sub = (item && item.sub_scores) || {};
        const details = (item && item.score_details) || {};
        const effWeights = (item && item.effective_weights) || null;

        const components = config
            .map((cfg) => {
                const rawScore = sub[cfg.key];
                const hasScore = typeof rawScore === 'number' && !Number.isNaN(rawScore);
                const effW = effWeights && typeof effWeights[cfg.key] === 'number'
                    ? effWeights[cfg.key]
                    : (effWeights ? 0 : cfg.weight);
                const isRenormalizedOut = Boolean(effWeights && effW === 0 && cfg.key === 'sentiment');
                const isNeutralFallback = !hasScore && !isRenormalizedOut;
                const score = hasScore ? Math.max(0, Math.min(100, rawScore)) : 50;
                const weightPct = Math.round(effW * 100);
                const contribution = +(score * effW).toFixed(1);
                const rawSummary = typeof details[cfg.detailKey] === 'string'
                    ? details[cfg.detailKey].trim()
                    : '';
                const summary = rawSummary || (
                    isRenormalizedOut
                        ? 'Sentiment unavailable — weight re-normalized across active factors'
                        : (isNeutralFallback && cfg.key === 'sentiment'
                            ? 'Neutral default (50) — no recent news sentiment'
                            : '')
                );

                return {
                    key: cfg.key,
                    label: cfg.label,
                    score,
                    weightPct,
                    contribution,
                    summary,
                    isNeutralFallback: isNeutralFallback || isRenormalizedOut,
                    isRenormalizedOut,
                };
            });

        const activeComps = components.filter((c) => c.weightPct > 0);
        const totalContribution = activeComps.reduce((acc, comp) => acc + comp.contribution, 0);
        const compositeScore = typeof item.score === 'number' && !Number.isNaN(item.score)
            ? item.score
            : totalContribution;
        const formulaParts = activeComps.map(
            (comp) => `${comp.score} × ${comp.weightPct}% (${comp.contribution.toFixed(1)})`
        );
        const formulaText = `${formulaParts.join(' + ')} = ${compositeScore.toFixed(1)}`;
        const hasAnySummary = components.some((comp) => Boolean(comp.summary));

        return {
            components,
            formulaText,
            thresholdText: RATING_THRESHOLD_TEXT,
            hasAnySummary,
            guardrail: item.guardrail || null,
            confidenceTier: item.confidence_tier || null,
            confidence: typeof item.confidence === 'number' ? Math.round(item.confidence) : null,
        };
    },

    get selectedBreakdown() {
        return this.selectedPick ? this.buildScoreBreakdown(this.selectedPick) : null;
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

    get activeWatchlistItems() {
        if (!this.data || !this.data.watchlist_horizons) return [];
        return this.data.watchlist_horizons[this.activeHorizon] || [];
    },

    get marketRegime() {
        if (!this.data || !this.data.market_regime) return null;
        return this.data.market_regime;
    },

    get marketRegimeSummary() {
        const reg = this.marketRegime;
        if (!reg) return '';
        const bits = [];
        if (typeof reg.vix_level === 'number') {
            bits.push(`VIX ${reg.vix_level.toFixed(1)}`);
        }
        if (reg.spy_above_sma200 === true) {
            bits.push('SPY > 200D SMA');
        } else if (reg.spy_above_sma200 === false) {
            bits.push('SPY < 200D SMA');
        }
        return bits.join(' · ');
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
