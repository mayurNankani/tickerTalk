/**
 * Stock Modal Alpine Component
 */
window.registerStockModalComponent = function registerStockModalComponent() {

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
        const stockSnapshot = this.currentStock ? { ...this.currentStock } : null;
        const symbol = this.stock.symbol;
        this.close();
        // Wait for next tick to ensure modal is closed
        await this.$nextTick();
        // Dispatch custom event that chat interface will listen to
        window.dispatchEvent(new CustomEvent('analyze-stock', {
            detail: { symbol, stock: stockSnapshot }
        }));
    }
}));
};
