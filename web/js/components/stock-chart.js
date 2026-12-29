/**
 * Stock Chart Alpine Component
 */
window.registerStockChartComponent = function registerStockChartComponent() {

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
};
