// ===================================================================
// Local paper-trading dashboard
// ===================================================================
(() => {
    const root = document.getElementById('paperDashboard');
    if (!root || !document.body.classList.contains('paper-page')) return;

    const API = '/api/paper-trading';
    const POLL_INTERVAL_MS = 30000;
    const els = Object.fromEntries([
        'paperMode', 'paperAutomation', 'paperEntryStatus', 'paperVwapOverride', 'paperProfileBar', 'paperProfileMeta', 'paperError', 'paperLoading', 'paperContent',
        'paperCash', 'paperEquity', 'paperRealized', 'paperUnrealized', 'paperStartingCash',
        'paperCollector', 'paperFeed', 'paperProvider', 'paperEntitlement',
        'paperLastBar', 'paperLastTrade', 'paperLastPaperTrade', 'paperMarket', 'paperGaps', 'paperStale',
        'paperCycle', 'paperNextCycle', 'paperNotChecked', 'paperFeedMetaDetails',
        'paperPhase', 'paperDays', 'paperTradingDays', 'paperClosedTrades',
        'paperStrategyVersion', 'paperLastEvaluation', 'paperEvaluationWarning', 'paperDataError',
        'paperCohortStatus', 'paperCohortReturn', 'paperCohortDrawdown', 'paperCohortTrades',
        'paperCohortTurnover', 'paperCohortAverageExposure', 'paperCohortCurrentExposure',
        'paperCohortStart', 'paperCohortEnd', 'paperCohortModified',
        'paperCohortModifiedReason', 'paperCashComparator', 'paperEqualWeightComparator',
        'paperEqualWeightCoverage', 'paperCohortCaution', 'paperCohortDetails', 'paperCohortDetailsSummary',
        'paperGuardrailStatus', 'paperDataLossHaltStatus', 'paperDataLossHalt', 'paperDailyStatus', 'paperDailyLoss', 'paperDailyBaseline',
        'paperWeeklyStatus', 'paperWeeklyLoss', 'paperWeeklyBaseline',
        'paperSignalsWatchlistCard', 'paperTabSignals', 'paperSignalsTabCount',
        'paperTabWatchlist', 'paperWatchTabCount', 'paperWatchAnomalyPill',
        'paperPanelSignals', 'paperPanelWatchlist',
        'paperSignalsQualifyingCount', 'paperSignalsBlockedCount', 'paperSignalsAllCount',
        'paperSignalSearch', 'paperSignalsShowAll', 'paperWatchSearch',
        'paperWatchCount', 'paperWatchForm', 'paperSymbol', 'paperSymbolOptions', 'paperAddSymbol',
        'paperWatchMessage', 'paperWatchlist', 'paperPositions', 'paperSignals',
        'paperTrades', 'paperMethodologyDetails', 'paperUpdated',
        'paperAnalysisModal', 'paperAnalysisModalTitle', 'paperAnalysisModalClose', 'paperAnalysisModalBody'
    ].map(id => [id, document.getElementById(id)]));
    const runtimeState = {
        latestDashboard: null,
        requestInFlight: false,
        actionInFlight: false,
        refreshTimer: null
    };

    const PROFILE_STORAGE_KEY = 'tickertalk_paper_profile_v1';
    const VALID_PROFILES = ['025', '050', '075', 'vwap_pullback', 'orb_rvol', 'vwap_reversion', 'defensive_rs'];
    const loadSavedProfile = () => {
        try {
            if (typeof localStorage === 'undefined') return '075';
            const saved = localStorage.getItem(PROFILE_STORAGE_KEY);
            return VALID_PROFILES.includes(saved) ? saved : '075';
        } catch (_) {
            return '075';
        }
    };
    const saveProfile = profileId => {
        try {
            if (typeof localStorage !== 'undefined' && VALID_PROFILES.includes(profileId)) {
                localStorage.setItem(PROFILE_STORAGE_KEY, profileId);
            }
        } catch (_) {
            // ignore storage errors
        }
    };

    const uiState = {
        profile: loadSavedProfile(), // '025' | '050' | '075'
        activeTab: 'signals',       // 'signals' | 'watchlist'
        signalFilter: 'top10',      // 'top10' | 'qualifying' | 'blocked' | 'all'
        signalSearch: '',
        watchFilter: 'all',         // 'all' | 'active' | 'inactive' | 'legacy'
        watchSearch: '',
        expandedSignalSymbol: null,
        expandedWatchSymbol: null,
        expandedChartPeriod: '1d',
        cohortUserToggled: false,
        cohortOpen: false,
        feedMetaUserToggled: false,
        feedMetaOpen: true
    };
    const inlineCharts = new Map();
    const inlinePriceCache = new Map();
    const INLINE_CHART_PERIODS = [
        { id: '5m', label: '5m' },
        { id: '15m', label: '15m' },
        { id: '1h', label: '1h' },
        { id: '1d', label: '1D' },
        { id: '5d', label: '5D' },
        { id: '1mo', label: '1M' },
        { id: '3mo', label: '3M' },
        { id: '1y', label: '1Y' }
    ];
    const pendingDisclosureSync = new WeakMap();

    const number = value => value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
        ? null : Number(value);
    const money = value => {
        const numeric = number(value);
        return numeric === null ? '—' : new Intl.NumberFormat(undefined, {
            style: 'currency', currency: 'USD'
        }).format(numeric);
    };
    const quantity = value => {
        const numeric = number(value);
        return numeric === null ? '—' : new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 }).format(numeric);
    };
    const readableText = value => {
        let text = String(value).replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
        if (String(value).includes('_') && text && text === text.toUpperCase()) {
            text = text.toLowerCase();
        }
        return text.replace(/^[a-z]/, character => character.toUpperCase());
    };
    const display = value => value === null || value === undefined || value === ''
        ? '—' : readableText(value);
    const percentage = value => {
        const numeric = number(value);
        return numeric === null ? '—' : `${new Intl.NumberFormat(undefined, {
            style: 'percent', maximumFractionDigits: 2
        }).format(numeric)}`;
    };
    const availableMoney = value => number(value) === null ? 'Not available' : money(value);
    const availablePercentage = value => number(value) === null ? 'Not available' : percentage(value);
    const timestamp = value => {
        if (!value) return '—';
        const date = new Date(value);
        return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
    };
    const setText = (element, value) => { if (element) element.textContent = value; };
    const setMoney = (element, value) => {
        setText(element, money(value));
        if (element) {
            const amount = number(value);
            element.classList.toggle('is-positive', amount !== null && amount > 0);
            element.classList.toggle('is-negative', amount !== null && amount < 0);
        }
    };
    const apiUrl = (path = '') => {
        const base = path ? `${API}/${path}` : API;
        return uiState.profile && uiState.profile !== '075'
            ? `${base}?profile=${encodeURIComponent(uiState.profile)}`
            : base;
    };

    const setError = message => {
        if (!els.paperError) return;
        els.paperError.textContent = message ? readableText(message) : '';
        els.paperError.hidden = !message;
    };
    const cell = (row, value, className = '') => {
        const td = document.createElement('td');
        td.textContent = display(value);
        if (className) {
            td.className = className;
            if (className === 'paper-pnl') {
                const amount = number(value);
                if (amount > 0) td.classList.add('is-positive');
                if (amount < 0) td.classList.add('is-negative');
            }
        }
        row.appendChild(td);
        return td;
    };
    const fillRows = (tbody, items, emptyText, columns, renderItem) => {
        if (!tbody) return;
        tbody.replaceChildren();
        if (!Array.isArray(items) || items.length === 0) {
            const row = document.createElement('tr');
            const td = cell(row, emptyText);
            td.colSpan = columns;
            tbody.appendChild(row);
            return;
        }
        items.forEach(item => {
            const row = document.createElement('tr');
            renderItem(row, item);
            tbody.appendChild(row);
        });
    };
    const activeCount = watchlist => (Array.isArray(watchlist) ? watchlist : [])
        .filter(item => item && item.active !== false).length;
    const isOutsideUniverse = item => {
        if (!item || typeof item !== 'object') return false;
        const status = String(item.universe_status || '').toLowerCase();
        return item.out_of_universe === true
            || item.outside_universe === true
            || item.in_universe === false
            || item.universe_eligible === false
            || item.supported_universe === false
            || item.in_supported_universe === false
            || ['out_of_universe', 'outside_universe', 'unsupported'].includes(status);
    };
    const supportedWatchlistSymbols = watchlist => [...new Set(
        (Array.isArray(watchlist) ? watchlist : [])
            .filter(item => item && !isOutsideUniverse(item) && typeof item.symbol === 'string')
            .map(item => item.symbol.trim().toUpperCase())
            .filter(symbol => /^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol))
    )].sort();
    const universeStatusText = item => isOutsideUniverse(item)
        ? 'Outside supported universe — legacy holding/status'
        : 'In dated supported universe';
    const isBlockingFlag = flag => Boolean(
        flag && (flag.severity === 'blocking' || /^blocked\b/i.test(String(flag.message || '').trim()))
    );
    const isQualifyingSignal = item => Boolean(
        item && (item.qualifies === true || String(item.label || '').trim().toLowerCase() === 'qualifies')
    );
    const isBlockedSignal = item => Boolean(
        item && Array.isArray(item.flags) && item.flags.some(isBlockingFlag)
    );


    const paperCharts = window.createPaperCharts({
        els,
        uiState,
        inlineCharts,
        inlinePriceCache,
        INLINE_CHART_PERIODS,
        display,
        setText
    });
    const {
        destroyInlineChart,
        openAnalysisModal,
        closeAnalysisModal,
        loadInlinePriceChart,
        buildExpandedChartRow
    } = paperCharts;

    const paperRenderers = window.createPaperRenderers({
        root,
        els,
        runtimeState,
        uiState,
        pendingDisclosureSync,
        number,
        money,
        quantity,
        readableText,
        display,
        percentage,
        availableMoney,
        availablePercentage,
        timestamp,
        setText,
        setMoney,
        setError,
        cell,
        fillRows,
        activeCount,
        isOutsideUniverse,
        supportedWatchlistSymbols,
        universeStatusText,
        isBlockingFlag,
        isQualifyingSignal,
        isBlockedSignal,
        destroyInlineChart,
        buildExpandedChartRow,
        changeWatchlist: (symbol, action) => changeWatchlist(symbol, action)
    });
    const {
        applyTabState,
        syncFilterChips,
        getRankedSignals,
        renderSignalsSection,
        renderWatchlistSection,
        render
    } = paperRenderers;

    async function fetchDashboard() {
        if (runtimeState.requestInFlight || document.hidden) return;
        runtimeState.requestInFlight = true;
        try {
            const response = await fetch(apiUrl(), {
                headers: { Accept: 'application/json' },
                cache: 'no-store'
            });
            if (!response.ok) throw new Error(response.status === 404
                ? 'Paper-trading dashboard API is not available on this server yet.'
                : `Paper-trading dashboard request failed (HTTP ${response.status}).`);
            const result = await response.json();
            if (!result || typeof result !== 'object' || !result.account || !result.data) {
                throw new Error('Paper-trading API returned an unexpected response.');
            }
            render(result);
        } catch (error) {
            setError(`${error.message || 'Unable to load paper-trading dashboard.'} Chat remains available; dashboard data will be retried.`);
            setText(els.paperEntryStatus, 'Paper-buy status is unavailable. Dashboard data may be out of date.');
            if (els.paperAutomation) els.paperAutomation.disabled = true;
            if (els.paperDataLossHalt) els.paperDataLossHalt.disabled = true;
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            if (els.paperDataLossHaltStatus) els.paperDataLossHaltStatus.classList.remove('is-warning');
            runtimeState.latestDashboard = null;
            if (els.paperLoading) els.paperLoading.hidden = true;
        } finally {
            runtimeState.requestInFlight = false;
        }
    }

    async function postAction(path, body, successMessage) {
        if (runtimeState.actionInFlight) return false;
        runtimeState.actionInFlight = true;
        if (runtimeState.latestDashboard) render(runtimeState.latestDashboard);
        try {
            const response = await fetch(apiUrl(path), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(body)
            });
            if (!response.ok) {
                let detail = '';
                try {
                    const result = await response.json();
                    detail = result.error || result.message || '';
                } catch (_) { /* response may not be JSON */ }
                throw new Error(detail || `Paper-trading action failed (HTTP ${response.status}).`);
            }
            setText(els.paperWatchMessage, successMessage || '');
            await fetchDashboard();
            return true;
        } catch (error) {
            setError(`${error.message || 'Paper-trading action failed.'} No change was confirmed.`);
            setText(els.paperWatchMessage, readableText(error.message || 'Action failed.'));
            return false;
        } finally {
            runtimeState.actionInFlight = false;
            if (runtimeState.latestDashboard) render(runtimeState.latestDashboard);
        }
    }

    async function changeWatchlist(symbol, action) {
        if (!symbol || !['add', 'remove'].includes(action)) return;
        await postAction('watchlist', { symbol, action }, `${symbol} ${action === 'add' ? 'added to' : 'removed from'} the watchlist.`);
    }

    const tabButtons = [els.paperTabSignals, els.paperTabWatchlist].filter(Boolean);
    const setActiveTab = (tabName, moveFocus = false) => {
        uiState.activeTab = tabName === 'watchlist' ? 'watchlist' : 'signals';
        applyTabState();
        if (moveFocus) {
            const activeBtn = uiState.activeTab === 'watchlist' ? els.paperTabWatchlist : els.paperTabSignals;
            if (activeBtn && typeof activeBtn.focus === 'function') activeBtn.focus();
        }
    };
    tabButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            setActiveTab(btn.getAttribute('data-paper-tab'));
        });
        btn.addEventListener('keydown', event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            const currentIdx = tabButtons.indexOf(btn);
            if (currentIdx === -1) return;
            event.preventDefault();
            let nextIdx = currentIdx;
            if (event.key === 'ArrowRight') nextIdx = (currentIdx + 1) % tabButtons.length;
            else if (event.key === 'ArrowLeft') nextIdx = (currentIdx - 1 + tabButtons.length) % tabButtons.length;
            else if (event.key === 'Home') nextIdx = 0;
            else if (event.key === 'End') nextIdx = tabButtons.length - 1;
            const nextBtn = tabButtons[nextIdx];
            if (nextBtn) setActiveTab(nextBtn.getAttribute('data-paper-tab'), true);
        });
    });

    if (els.paperAnalysisModalClose) {
        els.paperAnalysisModalClose.addEventListener('click', closeAnalysisModal);
    }
    if (els.paperAnalysisModal) {
        els.paperAnalysisModal.addEventListener('click', evt => {
            if (evt && evt.target === els.paperAnalysisModal) closeAnalysisModal();
        });
    }
    document.addEventListener('keydown', evt => {
        if (evt && evt.key === 'Escape' && els.paperAnalysisModal && !els.paperAnalysisModal.hidden) {
            closeAnalysisModal();
        }
    });

    syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
    root.querySelectorAll('[data-paper-profile]').forEach(btn => {
        btn.addEventListener('click', () => {
            const nextProfile = btn.getAttribute('data-paper-profile') || '075';
            if (nextProfile === uiState.profile) return;
            uiState.profile = nextProfile;
            saveProfile(uiState.profile);
            syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
            fetchDashboard();
        });
    });

    root.querySelectorAll('[data-signal-filter]').forEach(btn => {
        btn.addEventListener('click', () => {
            uiState.signalFilter = btn.getAttribute('data-signal-filter') || 'top10';
            if (runtimeState.latestDashboard) {
                renderSignalsSection(getRankedSignals(runtimeState.latestDashboard));
            } else {
                syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
            }
        });
    });
    if (els.paperSignalSearch) {
        els.paperSignalSearch.addEventListener('input', () => {
            uiState.signalSearch = els.paperSignalSearch.value;
            if (runtimeState.latestDashboard) renderSignalsSection(getRankedSignals(runtimeState.latestDashboard));
        });
    }
    if (els.paperSignalsShowAll) {
        els.paperSignalsShowAll.addEventListener('click', () => {
            uiState.signalFilter = 'all';
            if (runtimeState.latestDashboard) {
                renderSignalsSection(getRankedSignals(runtimeState.latestDashboard));
            } else {
                syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
            }
        });
    }

    root.querySelectorAll('[data-watch-filter]').forEach(btn => {
        btn.addEventListener('click', () => {
            uiState.watchFilter = btn.getAttribute('data-watch-filter') || 'all';
            if (runtimeState.latestDashboard) {
                renderWatchlistSection(runtimeState.latestDashboard.watchlist);
            } else {
                syncFilterChips('[data-watch-filter]', 'data-watch-filter', uiState.watchFilter);
            }
        });
    });
    if (els.paperWatchSearch) {
        els.paperWatchSearch.addEventListener('input', () => {
            uiState.watchSearch = els.paperWatchSearch.value;
            if (runtimeState.latestDashboard) renderWatchlistSection(runtimeState.latestDashboard.watchlist);
        });
    }

    if (els.paperCohortDetails) {
        els.paperCohortDetails.addEventListener('toggle', () => {
            if (pendingDisclosureSync.has(els.paperCohortDetails)) {
                const expected = pendingDisclosureSync.get(els.paperCohortDetails);
                pendingDisclosureSync.delete(els.paperCohortDetails);
                if (Boolean(els.paperCohortDetails.open) === expected) return;
            }
            uiState.cohortUserToggled = true;
            uiState.cohortOpen = Boolean(els.paperCohortDetails.open);
            if (uiState.cohortOpen && typeof window.scrollRevealIntoView === 'function') {
                window.scrollRevealIntoView(els.paperCohortDetails, { delayMs: 40, bottomMargin: 32 });
            }
        });
    }
    if (els.paperFeedMetaDetails) {
        els.paperFeedMetaDetails.addEventListener('toggle', () => {
            if (pendingDisclosureSync.has(els.paperFeedMetaDetails)) {
                const expected = pendingDisclosureSync.get(els.paperFeedMetaDetails);
                pendingDisclosureSync.delete(els.paperFeedMetaDetails);
                if (Boolean(els.paperFeedMetaDetails.open) === expected) return;
            }
            uiState.feedMetaUserToggled = true;
            uiState.feedMetaOpen = Boolean(els.paperFeedMetaDetails.open);
            if (uiState.feedMetaOpen && typeof window.scrollRevealIntoView === 'function') {
                window.scrollRevealIntoView(els.paperFeedMetaDetails, { delayMs: 40, bottomMargin: 32 });
            }
        });
    }
    if (els.paperMethodologyDetails) {
        els.paperMethodologyDetails.addEventListener('toggle', () => {
            if (els.paperMethodologyDetails.open && typeof window.scrollRevealIntoView === 'function') {
                window.scrollRevealIntoView(els.paperMethodologyDetails, { delayMs: 40, bottomMargin: 32 });
            }
        });
    }

    if (els.paperAutomation) {
        els.paperAutomation.addEventListener('click', () => {
            const enabled = runtimeState.latestDashboard?.account?.automation_enabled === true;
            postAction('automation', { enabled: !enabled });
        });
    }
    if (els.paperDataLossHalt) {
        els.paperDataLossHalt.addEventListener('click', () => {
            const enabled = runtimeState.latestDashboard?.data?.data_loss_halt_enabled;
            if (typeof enabled !== 'boolean') return;
            if (enabled && !window.confirm('Turn off the all-day data-loss halt? New paper buys may occur after lost market updates, making results less reliable.')) return;
            postAction('data-loss-halt', { enabled: !enabled });
        });
    }
    if (els.paperWatchForm) {
        els.paperWatchForm.addEventListener('submit', async event => {
            event.preventDefault();
            const symbol = els.paperSymbol.value.trim().toUpperCase();
            if (!/^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol)) {
                setText(els.paperWatchMessage, 'Enter a valid symbol (1–10 letters, numbers, periods, or hyphens).');
                els.paperSymbol.focus();
                return;
            }
            const watchlist = runtimeState.latestDashboard?.watchlist || [];
            const supportedSymbols = supportedWatchlistSymbols(watchlist);
            if (!supportedSymbols.includes(symbol)) {
                setText(els.paperWatchMessage, 'Choose a symbol from the dated supported universe shown in the suggestions.');
                els.paperSymbol.focus();
                return;
            }
            if (activeCount(watchlist) >= 30) {
                setText(els.paperWatchMessage, 'The watchlist is at its 30-symbol maximum.');
                return;
            }
            if (watchlist.some(item => item.active !== false && String(item.symbol).toUpperCase() === symbol)) {
                setText(els.paperWatchMessage, `${symbol} is already active in the watchlist.`);
                return;
            }
            if (await changeWatchlist(symbol, 'add')) {
                els.paperSymbol.value = '';
            }
        });
    }

    applyTabState();
    fetchDashboard();
    runtimeState.refreshTimer = window.setInterval(fetchDashboard, POLL_INTERVAL_MS);
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            window.clearInterval(runtimeState.refreshTimer);
        } else {
            fetchDashboard();
            runtimeState.refreshTimer = window.setInterval(fetchDashboard, POLL_INTERVAL_MS);
        }
    });
})();
