/**
 * Theme Toggle Alpine Component
 */
window.registerThemeToggleComponent = function registerThemeToggleComponent() {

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
};
