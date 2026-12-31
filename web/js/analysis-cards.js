/**
 * Analysis Card Interactivity — horizon buttons, detail tabs, disclaimer popover, and toggles.
 */

window.initAnalysisCards = function(rootEl = document) {
    const root = rootEl || document;
    const cards = [];
    if (root && typeof root.matches === 'function' && root.matches('.analysis-block.stock-card')) {
        cards.push(root);
    }
    if (root && typeof root.querySelectorAll === 'function') {
        root.querySelectorAll('.analysis-block.stock-card').forEach(card => {
            if (!cards.includes(card)) cards.push(card);
        });
    }

    cards.forEach(card => {
        if (!card || (card.dataset && card.dataset.cardInit === '1')) return;
        if (card.dataset) card.dataset.cardInit = '1';

        // Eager chart mount for auto-init chart containers
        if (typeof card.querySelectorAll === 'function') {
            card.querySelectorAll('.chart-container[data-auto-init="true"]').forEach(chartDiv => {
                mountChartContainer(chartDiv);
            });
        }

        // Delegated click handler scoped to this card
        card.addEventListener('click', (e) => {
            const target = e && e.target;
            if (!target || typeof target.closest !== 'function') return;

            // 1. Horizon or detail tab click (toggle-to-collapse)
            const tabBtn = target.closest('[role="tab"][data-tab-target]');
            if (tabBtn && card.contains(tabBtn)) {
                const tabGroupEl = tabBtn.closest('[data-tab-group]');
                const groupName = tabGroupEl ? tabGroupEl.getAttribute('data-tab-group') : null;
                const targetId = tabBtn.getAttribute('data-tab-target');
                const panelGroupEl = groupName ? card.querySelector(`[data-panel-group="${groupName}"]`) : null;
                const isSelected = tabBtn.getAttribute('aria-selected') === 'true';

                const siblingTabs = tabGroupEl ? Array.from(tabGroupEl.querySelectorAll('[role="tab"]')) : [];
                const siblingPanels = panelGroupEl ? Array.from(panelGroupEl.querySelectorAll('[role="tabpanel"]')) : [];

                siblingTabs.forEach(tab => {
                    tab.setAttribute('aria-selected', 'false');
                    tab.classList.remove('active');
                });
                siblingPanels.forEach(panel => {
                    panel.hidden = true;
                });

                if (!isSelected) {
                    tabBtn.setAttribute('aria-selected', 'true');
                    tabBtn.classList.add('active');
                    const targetPanel = siblingPanels.find(p => p.id === targetId)
                        || (targetId ? document.getElementById(targetId) : null);
                    if (targetPanel) {
                        targetPanel.hidden = false;
                        if (typeof window.scrollRevealIntoView === 'function') {
                            window.scrollRevealIntoView(targetPanel, { delayMs: 40 });
                        }
                    }
                }
                return;
            }

            // 2. Period button click
            const periodBtn = target.closest('.period-btn[data-period][data-chart-id]');
            if (periodBtn && card.contains(periodBtn)) {
                if (typeof periodBtn.hasAttribute === 'function' && periodBtn.hasAttribute('onclick')) return;
                const chartId = periodBtn.getAttribute('data-chart-id');
                const ticker = periodBtn.getAttribute('data-ticker') || card.getAttribute('data-ticker');
                const period = periodBtn.getAttribute('data-period');
                if (chartId && ticker && period) {
                    loadChartData(chartId, ticker, period, periodBtn);
                }
                return;
            }

            // 3. Chart show/hide toggle click
            const toggleBtn = target.closest('[data-action="toggle-chart"]');
            if (toggleBtn && card.contains(toggleBtn)) {
                if (typeof toggleBtn.hasAttribute === 'function' && toggleBtn.hasAttribute('onclick')) return;
                window.toggleChart(toggleBtn);
                return;
            }

            // 3b. Chart technical levels overlay toggle
            const levelsBtn = target.closest('[data-action="toggle-levels"]');
            if (levelsBtn && card.contains(levelsBtn)) {
                const chartId = levelsBtn.getAttribute('data-chart-id');
                if (chartId) {
                    window.toggleChartLevels(chartId, levelsBtn);
                }
                return;
            }

            // 4. Expand/collapse company description ("More" / "Less")
            const descBtn = target.closest('[data-action="toggle-company-desc"]');
            if (descBtn && card.contains(descBtn)) {
                const wrap = descBtn.closest('.stock-company-desc-wrap');
                if (wrap && wrap.classList) {
                    const willExpand = !wrap.classList.contains('expanded');
                    wrap.classList.toggle('expanded', willExpand);
                    const shortEl = wrap.querySelector('.stock-company-desc:not(.stock-company-desc-full)');
                    const fullEl = wrap.querySelector('.stock-company-desc-full');
                    if (shortEl) shortEl.hidden = willExpand;
                    if (fullEl) fullEl.hidden = !willExpand;
                    descBtn.setAttribute('aria-expanded', willExpand ? 'true' : 'false');
                    descBtn.textContent = willExpand ? 'Less' : 'More';
                    if (willExpand && typeof window.scrollRevealIntoView === 'function') {
                        window.scrollRevealIntoView(fullEl || wrap, { delayMs: 40 });
                    }
                }
                return;
            }

            // 5. Asterisk disclaimer popover toggle
            const discBtn = target.closest('[data-action="toggle-disclaimer"]');
            if (discBtn && card.contains(discBtn)) {
                const wrap = discBtn.closest('.horizon-disclaimer-wrap');
                if (wrap && wrap.classList) {
                    const willOpen = !wrap.classList.contains('open');
                    wrap.classList.toggle('open', willOpen);
                    discBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
                }
                return;
            }

            // Clicking elsewhere inside the card closes any pinned disclaimer popover
            if (typeof card.querySelectorAll === 'function') {
                card.querySelectorAll('.horizon-disclaimer-wrap.open').forEach(wrap => {
                    wrap.classList.remove('open');
                    const trigger = wrap.querySelector('[data-action="toggle-disclaimer"]');
                    if (trigger) trigger.setAttribute('aria-expanded', 'false');
                });
            }
        });

        // Delegated keyboard navigation for tablists within this card
        card.addEventListener('keydown', (e) => {
            const target = e && e.target;
            if (!target || typeof target.closest !== 'function') return;

            const tablist = target.closest('[role="tablist"]');
            if (!tablist || !card.contains(tablist)) return;

            const currentTab = target.closest('[role="tab"]');
            if (!currentTab || !tablist.contains(currentTab)) return;

            const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
            if (!tabs.length) return;

            const idx = tabs.indexOf(currentTab);
            if (idx === -1) return;

            let nextIdx = -1;
            if (e.key === 'ArrowRight') {
                nextIdx = (idx + 1) % tabs.length;
            } else if (e.key === 'ArrowLeft') {
                nextIdx = (idx - 1 + tabs.length) % tabs.length;
            } else if (e.key === 'Home') {
                nextIdx = 0;
            } else if (e.key === 'End') {
                nextIdx = tabs.length - 1;
            } else {
                return;
            }

            e.preventDefault();
            if (tabs[nextIdx] && typeof tabs[nextIdx].focus === 'function') {
                tabs[nextIdx].focus();
            }
        });
    });
};
