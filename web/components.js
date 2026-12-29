/**
 * Alpine.js Components Bootstrap
 * Registers each modular Alpine.data() component from web/js/components/.
 */

function registerAlpineComponents() {
    if (typeof window.registerChatInterfaceComponent === 'function') {
        window.registerChatInterfaceComponent();
    }
    if (typeof window.registerThemeToggleComponent === 'function') {
        window.registerThemeToggleComponent();
    }
    if (typeof window.registerMarketOverviewComponent === 'function') {
        window.registerMarketOverviewComponent();
    }
    if (typeof window.registerBuyRecommendationsComponent === 'function') {
        window.registerBuyRecommendationsComponent();
    }
    if (typeof window.registerStockModalComponent === 'function') {
        window.registerStockModalComponent();
    }
    if (typeof window.registerStockChartComponent === 'function') {
        window.registerStockChartComponent();
    }
    if (typeof window.registerScrollIndicatorComponent === 'function') {
        window.registerScrollIndicatorComponent();
    }
}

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
