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
};
