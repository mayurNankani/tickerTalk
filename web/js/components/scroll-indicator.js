/**
 * Scroll Indicator Alpine Component
 */
window.registerScrollIndicatorComponent = function registerScrollIndicatorComponent() {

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
};
