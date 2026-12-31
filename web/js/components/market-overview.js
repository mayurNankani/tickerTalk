/**
 * Market Overview Alpine Component
 */
window.registerMarketOverviewComponent = function registerMarketOverviewComponent() {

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
    displayedMarketSection: null,
    _onHomeDrawerOpen: null,
    
    async init() {
        this._onHomeDrawerOpen = (e) => {
            if (e && e.detail && e.detail.source !== 'market') {
                this.activeMarketSection = null;
            }
        };
        window.addEventListener('home-drawer-open', this._onHomeDrawerOpen);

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
            if (!value) {
                if (this.refreshInterval) {
                    clearInterval(this.refreshInterval);
                }
                if (this._onHomeDrawerOpen) {
                    window.removeEventListener('home-drawer-open', this._onHomeDrawerOpen);
                    this._onHomeDrawerOpen = null;
                }
            }
        });
    },

    applyMarketData(payload) {
        if (!payload) return;
        this.data = payload;
        if (this.activeMarketSection && !this.getSectionItems(this.activeMarketSection).length) {
            this.activeMarketSection = null;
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

    scrollDrawerIntoView(target, delayMs = 280) {
        this.$nextTick(() => {
            if (typeof window.scrollRevealIntoView === 'function') {
                window.scrollRevealIntoView(target, { delayMs });
            }
        });
    },

    toggleSection(section) {
        if (!this.getSectionItems(section).length) {
            return;
        }
        const nextSection = this.activeMarketSection === section ? null : section;
        if (nextSection) {
            this.displayedMarketSection = nextSection;
            this.activeMarketSection = nextSection;
            window.dispatchEvent(new CustomEvent('home-drawer-open', { detail: { source: 'market' } }));
            this.scrollDrawerIntoView('#marketSelectedDrawer', 280);
        } else {
            this.activeMarketSection = null;
        }
    },

    closeOverlay() {
        // Preserve API for buttons that call closeOverlay — simply collapse smoothly
        this.activeMarketSection = null;
    },

    isSectionActive(section) {
        return this.activeMarketSection === section;
    },

    get activeSectionItems() {
        return this.getSectionItems(this.displayedMarketSection);
    },

    get activeSectionLabel() {
        const labels = {
            most_active: 'Most Active',
            gainers: 'Top Gainers',
            movers: 'Top Movers',
            losers: 'Top Losers'
        };
        return labels[this.displayedMarketSection] || '';
    },

    get activeSectionShowVolume() {
        return this.displayedMarketSection === 'most_active';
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
            headline: `The market is trading ${trendLabel}${marketOpen ? ' right now.' : ' today.'}`,
            updatedLabel: this.data.timestamp
                ? `Updated ${formatBrowserLocalTimestamp(this.data.timestamp)}`
                : '',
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
};
