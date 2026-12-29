/**
 * TickerTalk Frontend Entrypoint
 *
 * Modular scripts loaded before this file via web/index.html:
 * - /static/js/chart-levels.js
 * - /static/js/analysis-charts.js
 * - /static/js/analysis-cards.js
 * - /static/js/paper-charts.js
 * - /static/js/paper-renderers.js
 * - /static/js/paper-dashboard.js
 */
(function initTickerTalkMain() {
    if (typeof window.initAnalysisCards === 'function' && document.body) {
        window.initAnalysisCards(document);
    }
})();
