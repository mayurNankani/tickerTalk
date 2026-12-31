/**
 * Paper-Trading Dashboard — DOM renderers for signals, watchlist, guardrails, and summary cards.
 */

window.createPaperRenderers = function createPaperRenderers(ctx) {
    const {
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
        changeWatchlist
    } = ctx;

    function renderFlagsCell(row, flags) {
        const td = document.createElement('td');
        const list = Array.isArray(flags) ? flags.filter(flag => flag && flag.message) : [];
        if (list.length === 0) {
            const none = document.createElement('span');
            none.className = 'paper-flag-none';
            none.textContent = 'None';
            td.appendChild(none);
        } else {
            const wrap = document.createElement('div');
            wrap.className = 'paper-flag-list';
            list.forEach(flag => {
                const pill = document.createElement('span');
                pill.className = `paper-flag-pill ${isBlockingFlag(flag) ? 'is-blocking' : 'is-caution'}`;
                pill.textContent = display(flag.message);
                wrap.appendChild(pill);
            });
            td.appendChild(wrap);
        }
        row.appendChild(td);
        return td;
    }

    function syncDisclosure(detailsEl, desiredOpen, userToggled, userOpen) {
        if (!detailsEl) return;
        const targetOpen = userToggled ? Boolean(userOpen) : Boolean(desiredOpen);
        if (Boolean(detailsEl.open) !== targetOpen) {
            pendingDisclosureSync.set(detailsEl, targetOpen);
            detailsEl.open = targetOpen;
        }
    }

    function applyTabState() {
        const isSignals = uiState.activeTab !== 'watchlist';
        if (els.paperTabSignals) {
            els.paperTabSignals.classList.toggle('is-active', isSignals);
            els.paperTabSignals.setAttribute('aria-selected', String(isSignals));
            els.paperTabSignals.tabIndex = isSignals ? 0 : -1;
        }
        if (els.paperTabWatchlist) {
            els.paperTabWatchlist.classList.toggle('is-active', !isSignals);
            els.paperTabWatchlist.setAttribute('aria-selected', String(!isSignals));
            els.paperTabWatchlist.tabIndex = !isSignals ? 0 : -1;
        }
        if (els.paperPanelSignals) els.paperPanelSignals.hidden = !isSignals;
        if (els.paperPanelWatchlist) els.paperPanelWatchlist.hidden = isSignals;
    }

    function syncFilterChips(selector, attrName, activeValue) {
        if (!root) return;
        root.querySelectorAll(selector).forEach(btn => {
            const isActive = btn.getAttribute(attrName) === activeValue;
            btn.classList.toggle('is-active', isActive);
            btn.setAttribute('aria-pressed', String(isActive));
        });
    }

    function getRankedSignals(data) {
        return Array.isArray(data?.signals)
            ? [...data.signals].sort((a, b) => (number(a.rank) ?? Infinity) - (number(b.rank) ?? Infinity))
            : [];
    }


    function renderSignalsSection(rankedSignals) {
        const totalCount = rankedSignals.length;
        const qualifyingCount = rankedSignals.filter(isQualifyingSignal).length;
        const blockedCount = rankedSignals.filter(isBlockedSignal).length;

        setText(els.paperSignalsTabCount, String(totalCount));
        setText(els.paperSignalsQualifyingCount, String(qualifyingCount));
        setText(els.paperSignalsBlockedCount, String(blockedCount));
        setText(els.paperSignalsAllCount, String(totalCount));
        syncFilterChips('[data-signal-filter]', 'data-signal-filter', uiState.signalFilter);
        if (els.paperSignalSearch && els.paperSignalSearch.value !== uiState.signalSearch) {
            els.paperSignalSearch.value = uiState.signalSearch;
        }

        const query = uiState.signalSearch.trim().toUpperCase();
        let filtered = rankedSignals;
        if (uiState.signalFilter === 'qualifying') {
            filtered = rankedSignals.filter(isQualifyingSignal);
        } else if (uiState.signalFilter === 'blocked') {
            filtered = rankedSignals.filter(isBlockedSignal);
        }
        if (query) {
            filtered = filtered.filter(item => String(item?.symbol || '').toUpperCase().includes(query));
        } else if (uiState.signalFilter === 'top10') {
            filtered = filtered.slice(0, 10);
        }

        const emptyText = totalCount === 0 ? 'No signals available.' : 'No signals match the current filter.';
        destroyInlineChart('signals');
        fillRows(els.paperSignals, filtered, emptyText, 7, (row, item) => {
            const sym = String(item.symbol || '').toUpperCase();
            const isExpanded = Boolean(sym) && uiState.expandedSignalSymbol === sym;
            row.className = `paper-row-clickable${isExpanded ? ' is-expanded' : ''}`;
            row.addEventListener('click', evt => {
                if (evt && evt.target && typeof evt.target.closest === 'function' && evt.target.closest('button, a')) {
                    return;
                }
                const expanding = uiState.expandedSignalSymbol !== sym;
                uiState.expandedSignalSymbol = expanding ? sym : null;
                renderSignalsSection(getRankedSignals(runtimeState.latestDashboard));
                if (expanding && els.paperSignals && typeof window.scrollRevealIntoView === 'function') {
                    const expandedRowEl = els.paperSignals.querySelector('.paper-chart-row');
                    if (expandedRowEl) {
                        window.scrollRevealIntoView(expandedRowEl, { delayMs: 60, bottomMargin: 32 });
                    }
                }
            });
            cell(row, item.rank);
            cell(row, item.symbol);
            cell(row, item.score);
            cell(row, item.label);
            renderFlagsCell(row, item.flags);
            cell(row, item.why);
            cell(row, timestamp(item.bar_at));
        });
        if (uiState.expandedSignalSymbol && els.paperSignals) {
            const idx = filtered.findIndex(item => String(item.symbol || '').toUpperCase() === uiState.expandedSignalSymbol);
            if (idx !== -1 && els.paperSignals.children[idx]) {
                const chartRow = buildExpandedChartRow('signals', uiState.expandedSignalSymbol, 7, () => {
                    uiState.expandedSignalSymbol = null;
                    renderSignalsSection(getRankedSignals(runtimeState.latestDashboard));
                });
                const targetRow = els.paperSignals.children[idx];
                if (targetRow.nextSibling) {
                    els.paperSignals.insertBefore(chartRow, targetRow.nextSibling);
                } else {
                    els.paperSignals.appendChild(chartRow);
                }
            }
        }

        if (els.paperSignalsShowAll) {
            const showButton = uiState.signalFilter === 'top10' && !query && totalCount > 10;
            els.paperSignalsShowAll.hidden = !showButton;
            if (showButton) {
                els.paperSignalsShowAll.textContent = `Show all ${totalCount}`;
            }
        }
    }

    function renderWatchlistSection(watchlist) {
        const list = Array.isArray(watchlist) ? watchlist : [];
        const count = activeCount(list);
        const inactiveCount = list.filter(item => item && item.active === false).length;
        const legacyCount = list.filter(item => item && isOutsideUniverse(item)).length;

        setText(els.paperWatchCount, `${count} / 30 active`);
        setText(els.paperWatchTabCount, `${count}/30`);
        if (els.paperWatchAnomalyPill) {
            const anomalyParts = [];
            if (inactiveCount > 0) anomalyParts.push(`${inactiveCount} inactive`);
            if (legacyCount > 0) anomalyParts.push(`${legacyCount} legacy`);
            els.paperWatchAnomalyPill.textContent = anomalyParts.join(' · ');
            els.paperWatchAnomalyPill.hidden = anomalyParts.length === 0;
        }

        const symbolOptions = supportedWatchlistSymbols(list);
        if (els.paperSymbolOptions) {
            els.paperSymbolOptions.replaceChildren();
            symbolOptions.forEach(symbol => {
                const option = document.createElement('option');
                option.value = symbol;
                els.paperSymbolOptions.appendChild(option);
            });
        }
        if (els.paperAddSymbol) {
            els.paperAddSymbol.disabled = runtimeState.actionInFlight || count >= 30 || symbolOptions.length === 0;
        }

        syncFilterChips('[data-watch-filter]', 'data-watch-filter', uiState.watchFilter);
        if (els.paperWatchSearch && els.paperWatchSearch.value !== uiState.watchSearch) {
            els.paperWatchSearch.value = uiState.watchSearch;
        }

        const query = uiState.watchSearch.trim().toUpperCase();
        let filtered = list;
        if (uiState.watchFilter === 'active') {
            filtered = list.filter(item => item && item.active !== false);
        } else if (uiState.watchFilter === 'inactive') {
            filtered = list.filter(item => item && item.active === false);
        } else if (uiState.watchFilter === 'legacy') {
            filtered = list.filter(item => item && isOutsideUniverse(item));
        }
        if (query) {
            filtered = filtered.filter(item => String(item?.symbol || '').toUpperCase().includes(query));
        }

        const emptyText = list.length === 0 ? 'No symbols in the watchlist.' : 'No watchlist symbols match the current filter.';
        destroyInlineChart('watchlist');
        fillRows(els.paperWatchlist, filtered, emptyText, 6, (row, item) => {
            const sym = String(item.symbol || '').toUpperCase();
            const isExpanded = Boolean(sym) && uiState.expandedWatchSymbol === sym;
            row.className = `paper-row-clickable${isExpanded ? ' is-expanded' : ''}`;
            row.addEventListener('click', evt => {
                if (evt && evt.target && typeof evt.target.closest === 'function' && evt.target.closest('button, a')) {
                    return;
                }
                const expanding = uiState.expandedWatchSymbol !== sym;
                uiState.expandedWatchSymbol = expanding ? sym : null;
                renderWatchlistSection(runtimeState.latestDashboard?.watchlist || []);
                if (expanding && els.paperWatchlist && typeof window.scrollRevealIntoView === 'function') {
                    const expandedRowEl = els.paperWatchlist.querySelector('.paper-chart-row');
                    if (expandedRowEl) {
                        window.scrollRevealIntoView(expandedRowEl, { delayMs: 60, bottomMargin: 32 });
                    }
                }
            });
            cell(row, item.symbol);
            cell(row, money(item.last_price));
            cell(row, timestamp(item.last_bar_at));
            cell(row, item.source);
            const universeCell = document.createElement('td');
            const pill = document.createElement('span');
            const outside = isOutsideUniverse(item);
            pill.className = outside ? 'paper-pill paper-pill-legacy' : 'paper-pill paper-pill-supported';
            pill.textContent = outside ? 'Legacy' : 'Supported';
            pill.title = universeStatusText(item);
            universeCell.appendChild(pill);
            row.appendChild(universeCell);
            const actionCell = document.createElement('td');
            if (item.active === false) {
                actionCell.textContent = 'Inactive';
            } else {
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'paper-button paper-button-small';
                remove.textContent = `Remove ${display(item.symbol)}`;
                remove.setAttribute('aria-label', `Remove ${display(item.symbol)} from watchlist`);
                remove.disabled = runtimeState.actionInFlight;
                remove.addEventListener('click', evt => {
                    if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
                    changeWatchlist(item.symbol, 'remove');
                });
                actionCell.appendChild(remove);
            }
            row.appendChild(actionCell);
        });
        if (uiState.expandedWatchSymbol && els.paperWatchlist) {
            const idx = filtered.findIndex(item => String(item.symbol || '').toUpperCase() === uiState.expandedWatchSymbol);
            if (idx !== -1 && els.paperWatchlist.children[idx]) {
                const chartRow = buildExpandedChartRow('watchlist', uiState.expandedWatchSymbol, 6, () => {
                    uiState.expandedWatchSymbol = null;
                    renderWatchlistSection(runtimeState.latestDashboard?.watchlist || []);
                });
                const targetRow = els.paperWatchlist.children[idx];
                if (targetRow.nextSibling) {
                    els.paperWatchlist.insertBefore(chartRow, targetRow.nextSibling);
                } else {
                    els.paperWatchlist.appendChild(chartRow);
                }
            }
        }
    }

    function renderGuardrailPeriod(elements, period, expectedLimit) {
        const status = period?.entry_halted === true || period?.status === 'entry halted'
            ? 'Entry halted'
            : period?.entry_halted === false || period?.status === 'active'
                ? 'Active'
                : 'Unknown';
        const baseline = number(period?.baseline_equity);
        const equity = number(period?.equity);
        const lossLimit = number(period?.loss_limit) ?? expectedLimit;
        let lossFraction = number(period?.loss_fraction);
        if (lossFraction === null && baseline !== null && baseline > 0 && equity !== null) {
            lossFraction = Math.max(0, (baseline - equity) / baseline);
        }
        const lossAmount = baseline !== null && lossFraction !== null
            ? baseline * lossFraction
            : null;
        const limitAmount = baseline !== null ? baseline * lossLimit : null;

        setText(elements.status, status);
        setText(elements.loss, lossFraction === null
            ? '—'
            : `${money(lossAmount)} (${percentage(lossFraction)}) · ${percentage(lossLimit)} limit${limitAmount === null ? '' : ` (${money(limitAmount)})`}`);
        setText(elements.baseline, baseline === null
            ? 'Not established'
            : `${money(baseline)}${period?.period ? ` · ${display(period.period)}` : ''}`);
        if (elements.status) {
            elements.status.classList.toggle('is-halted', status === 'Entry halted');
            elements.status.classList.toggle('is-active', status === 'Active');
        }
    }

    function render(data) {
        const account = data.account || {};
        const feed = data.data || {};
        const evaluation = data.evaluation || {};
        const guardrails = data.risk_guardrails || evaluation.risk_guardrails || {};
        runtimeState.latestDashboard = data;

        const enabled = account.automation_enabled === true;
        if (els.paperVwapOverride) {
            els.paperVwapOverride.hidden = feed.vwap_disabled_today !== true;
            setText(els.paperVwapOverride, feed.vwap_disabled_today === true
                ? 'Today only: VWAP entry and exit rules are off. Stops, loss limits, and end-of-day exits remain active.'
                : '');
        }
        const dataLossHaltEnabled = feed.data_loss_halt_enabled;
        if (typeof dataLossHaltEnabled === 'boolean') {
            setText(els.paperDataLossHaltStatus, dataLossHaltEnabled
                ? 'All-day data-loss halt: on.'
                : 'All-day data-loss halt: off. Lost updates will not stop new buys for the day.');
            if (els.paperDataLossHaltStatus) {
                els.paperDataLossHaltStatus.classList.toggle('is-warning', dataLossHaltEnabled === false);
            }
            if (els.paperDataLossHalt) {
                els.paperDataLossHalt.textContent = dataLossHaltEnabled
                    ? 'Turn off all-day data-loss halt'
                    : 'Turn on all-day data-loss halt';
                els.paperDataLossHalt.disabled = runtimeState.actionInFlight;
            }
        } else {
            setText(els.paperDataLossHaltStatus, 'All-day data-loss halt status is unavailable.');
            if (els.paperDataLossHaltStatus) {
                els.paperDataLossHaltStatus.classList.remove('is-warning');
            }
            if (els.paperDataLossHalt) els.paperDataLossHalt.disabled = true;
        }
        if (els.paperMode) {
            els.paperMode.textContent = `${display(account.mode || 'Paper mode')} · ${enabled ? 'automation on' : 'automation off'}`;
        }
        if (els.paperAutomation) {
            els.paperAutomation.textContent = enabled ? 'Pause new buys' : 'Resume new buys';
            els.paperAutomation.setAttribute('aria-pressed', String(enabled));
            els.paperAutomation.disabled = runtimeState.actionInFlight;
        }
        if (!enabled) {
            setText(els.paperEntryStatus, 'New paper buys are paused.');
        } else if (feed.collector_running !== true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but the collector is not running.');
        } else if (feed.connected !== true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but the market feed is disconnected.');
        } else if (guardrails.entry_halted === true) {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled, but a risk or data guardrail has halted new entries.');
        } else {
            setText(els.paperEntryStatus, 'Automatic paper buys are enabled and the feed is connected. Trades still require an open market and qualifying data.');
        }

        const startingCash = number(account.starting_cash ?? 1000);
        setMoney(els.paperCash, account.cash);
        setMoney(els.paperEquity, account.equity);
        setMoney(els.paperRealized, account.realized_pnl);
        const realizedAmt = number(account.realized_pnl);
        if (els.paperRealized && realizedAmt !== null && startingCash !== null && startingCash > 0) {
            const pct = (realizedAmt / startingCash) * 100;
            const sign = pct > 0 ? '+' : '';
            setText(els.paperRealized, `${money(realizedAmt)} (${sign}${pct.toFixed(2)}%)`);
        }
        setMoney(els.paperUnrealized, account.unrealized_pnl);
        setMoney(els.paperStartingCash, account.starting_cash ?? 1000);

        setText(els.paperCollector, feed.collector_running === true ? 'Running' : feed.collector_running === false ? 'Stopped' : 'Unknown');
        setText(els.paperFeed, feed.connected === true ? 'Connected' : feed.connected === false ? 'Disconnected' : 'Unknown');
        setText(els.paperProvider, display(feed.provider));
        setText(els.paperEntitlement, feed.entitlement_note
            ? readableText(feed.entitlement_note)
            : 'Not reported — provider entitlement is not verified.');
        setText(els.paperLastBar, timestamp(feed.last_bar_at));
        setText(els.paperLastTrade, timestamp(feed.last_trade_at));
        setText(els.paperMarket, display(feed.market_status));
        setText(els.paperGaps, display(feed.gap_count));
        const stale = Array.isArray(feed.stale_symbols) ? feed.stale_symbols : [];
        setText(els.paperStale, stale.length ? stale.join(', ') : 'None reported');
        const cycle = data.cycle || {};
        setText(els.paperCycle, `${display(cycle.status_label)}${cycle.covered != null ? ` · ${cycle.covered} of ${activeCount(data.watchlist)} stocks current` : ''}${cycle.reason ? ` · ${cycle.reason}` : ''}`);
        setText(els.paperNextCycle, timestamp(cycle.next_at));
        setText(els.paperNotChecked, data.not_checked || 'Not checked: news, earnings dates, company financials, live bid-ask spread, trading halts, stock splits, unscheduled market closures.');
        if (els.paperDataError) {
            setText(els.paperDataError, feed.error ? `Feed/collector issue: ${readableText(feed.error)}` : '');
            els.paperDataError.hidden = !feed.error;
        }
        const hasFeedIssue = Boolean(feed.error) || feed.connected === false || feed.collector_running === false || stale.length > 0;
        syncDisclosure(els.paperFeedMetaDetails, true, uiState.feedMetaUserToggled, uiState.feedMetaOpen);

        setText(els.paperPhase, display(evaluation.phase));
        setText(els.paperDays, display(evaluation.days_collected));
        setText(els.paperTradingDays, display(evaluation.trading_days_collected));
        setText(els.paperClosedTrades, `${display(evaluation.closed_trades)} / ${display(evaluation.target_closed_trades ?? 100)}`);
        setText(els.paperStrategyVersion, display(account.strategy_version));
        setText(els.paperLastEvaluation, timestamp(evaluation.last_persisted_evaluation_at));
        setText(els.paperEvaluationWarning, evaluation.warning
            ? readableText(evaluation.warning)
            : 'Strategy evaluation status is separate from collector, feed, entitlement, and data-quality status.');

        const metrics = evaluation.strategy_metrics && typeof evaluation.strategy_metrics === 'object'
            ? evaluation.strategy_metrics
            : {};
        const screeningTarget = metrics.screening_target || {};
        const cohortAvailable = metrics.available === true;
        if (cohortAvailable) {
            setText(els.paperCohortStatus, 'Frozen-cohort screening data available · simulated results, not proof of profitability.');
        } else if (evaluation.phase === 'operational_shakeout' || metrics.phase === 'operational_shakeout') {
            setText(els.paperCohortStatus, 'Operational shakeout — frozen-cohort metrics are not yet available.');
        } else {
            setText(els.paperCohortStatus, 'Frozen-cohort evaluation is not yet available; metrics may be awaiting a post-freeze observation.');
        }
        setText(els.paperCohortReturn, cohortAvailable
            ? availablePercentage(metrics.net_return)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortDrawdown, cohortAvailable
            ? `${availableMoney(metrics.max_drawdown)} · ${availablePercentage(metrics.max_drawdown_percent)}`
            : 'Not available — no measurable frozen period');
        const closedTrades = number(metrics.closed_trades);
        const closedTradeTarget = number(screeningTarget.closed_trades)
            ?? number(evaluation.target_closed_trades);
        setText(els.paperCohortTrades, closedTrades === null
            ? `Not available${closedTradeTarget === null ? '' : ` · target ${closedTradeTarget} (screening only)`}`
            : `${closedTrades}${closedTradeTarget === null ? '' : ` / ${closedTradeTarget} (screening target only)`}`);
        setText(els.paperCohortTurnover, cohortAvailable
            ? availableMoney(metrics.turnover)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortAverageExposure, cohortAvailable
            ? availableMoney(metrics.average_exposure)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortCurrentExposure, cohortAvailable
            ? availableMoney(metrics.current_exposure)
            : 'Not available — no measurable frozen period');
        setText(els.paperCohortStart, timestamp(metrics.start_at) === '—' ? 'Not available' : timestamp(metrics.start_at));
        setText(els.paperCohortEnd, timestamp(metrics.end_at) === '—' ? 'Not available' : timestamp(metrics.end_at));
        setText(els.paperCohortModified, typeof metrics.cohort_modified === 'boolean'
            ? (metrics.cohort_modified ? 'Yes' : 'No')
            : 'Not available');
        setText(els.paperCohortModifiedReason, metrics.cohort_modified === true
            ? (metrics.modified_reason ? readableText(metrics.modified_reason) : 'Reason not reported')
            : metrics.cohort_modified === false
                ? 'None reported'
                : 'Not available');

        const cashComparator = metrics.cash_comparator;
        setText(els.paperCashComparator, cashComparator
            ? availablePercentage(cashComparator.return)
            : 'Not available');
        const equalWeight = metrics.equal_weight_comparator;
        setText(els.paperEqualWeightComparator, equalWeight
            ? availablePercentage(equalWeight.return)
            : 'Not available');
        let coverageComplete = typeof equalWeight?.coverage_complete === 'boolean'
            ? equalWeight.coverage_complete
            : null;
        const coveredSymbols = number(equalWeight?.covered_symbols);
        const universeSize = number(equalWeight?.universe_size);
        if (coverageComplete === null && coveredSymbols !== null && universeSize !== null) {
            coverageComplete = coveredSymbols === universeSize;
        }
        let coverageText = 'Not available';
        if (coveredSymbols !== null && universeSize !== null) {
            coverageText = `${coveredSymbols} / ${universeSize} symbols · ${
                coverageComplete === true ? 'complete' : coverageComplete === false ? 'incomplete' : 'completeness unknown'
            }`;
        } else if (coverageComplete !== null) {
            coverageText = coverageComplete ? 'Complete' : 'Incomplete';
        }
        setText(els.paperEqualWeightCoverage, coverageText);

        const cohortCautions = [];
        if (metrics.cohort_modified === true) {
            cohortCautions.push(`Caution: this cohort was modified and is non-comparable. Reason: ${
                metrics.modified_reason ? readableText(metrics.modified_reason) : 'not reported'
            }.`);
        }
        if (coverageComplete === false) {
            cohortCautions.push(`Caution: equal-weight benchmark coverage is partial (${coveredSymbols ?? 'unknown'} of ${universeSize ?? 'unknown'} frozen-universe symbols); its return is not a complete-universe result.`);
        } else if (coverageComplete === null) {
            cohortCautions.push('Caution: equal-weight benchmark coverage completeness is unavailable; do not treat its return as a complete-universe result.');
        }
        setText(els.paperCohortCaution, cohortCautions.join(' '));
        if (els.paperCohortCaution) els.paperCohortCaution.hidden = cohortCautions.length === 0;
        syncDisclosure(els.paperCohortDetails, cohortAvailable, uiState.cohortUserToggled, uiState.cohortOpen);

        renderGuardrailPeriod({
            status: els.paperDailyStatus,
            loss: els.paperDailyLoss,
            baseline: els.paperDailyBaseline
        }, guardrails.daily, 0.01);
        renderGuardrailPeriod({
            status: els.paperWeeklyStatus,
            loss: els.paperWeeklyLoss,
            baseline: els.paperWeeklyBaseline
        }, guardrails.weekly, 0.02);
        const periodHaltStates = [guardrails.daily?.entry_halted, guardrails.weekly?.entry_halted];
        const reportedHalt = typeof guardrails.entry_halted === 'boolean'
            ? guardrails.entry_halted
            : typeof evaluation.entry_halted === 'boolean'
                ? evaluation.entry_halted
                : typeof account.entry_halted === 'boolean'
                    ? account.entry_halted
                    : periodHaltStates.some(value => value === true)
                        ? true
                        : periodHaltStates.every(value => value === false)
                            ? false
                            : null;
        const overallStatus = reportedHalt === true
            ? 'New entries halted'
            : reportedHalt === false
                ? 'No entry halt reported'
                : 'Status unavailable';
        setText(els.paperGuardrailStatus, overallStatus);
        if (els.paperGuardrailStatus) {
            els.paperGuardrailStatus.classList.toggle('is-halted', reportedHalt === true);
            els.paperGuardrailStatus.classList.toggle('is-active', reportedHalt === false);
        }

        applyTabState();
        renderWatchlistSection(data.watchlist);
        fillRows(els.paperPositions, data.positions, 'No open positions.', 7, (row, item) => {
            cell(row, item.symbol);
            cell(row, quantity(item.quantity));
            cell(row, money(item.avg_entry_price));
            cell(row, money(item.market_price));
            cell(row, money(item.unrealized_pnl), 'paper-pnl');
            cell(row, money(item.stop_price));
            renderFlagsCell(row, item.flags);
        });
        renderSignalsSection(getRankedSignals(data));
        const recentTrades = Array.isArray(data.trades)
            ? [...data.trades].sort((a, b) => (new Date(b.created_at).getTime() || 0) - (new Date(a.created_at).getTime() || 0)).slice(0, 10)
            : [];
        setText(els.paperLastPaperTrade, recentTrades.length ? timestamp(recentTrades[0].created_at) : 'No paper trades yet');
        fillRows(els.paperTrades, recentTrades, 'No paper trades yet.', 8, (row, item) => {
            cell(row, timestamp(item.created_at));
            cell(row, item.symbol);
            cell(row, item.side);
            cell(row, quantity(item.quantity));
            cell(row, money(item.price));
            cell(row, money(item.fees));
            cell(row, money(item.slippage));
            cell(row, money(item.net_pnl), 'paper-pnl');
        });

        setText(els.paperUpdated, `Dashboard refreshed ${new Date().toLocaleTimeString()}. Updates every 30 seconds.`);
        syncFilterChips('[data-paper-profile]', 'data-paper-profile', uiState.profile);
        if (data.profile && els.paperProfileMeta) {
            setText(
                els.paperProfileMeta,
                `${data.profile.label} · ${data.profile.strategy_version} · independent $1,000 account`
            );
        }
        if (els.paperContent) els.paperContent.hidden = false;
        if (els.paperLoading) els.paperLoading.hidden = true;
        setError('');
    }


    return {
        renderFlagsCell,
        syncDisclosure,
        applyTabState,
        syncFilterChips,
        getRankedSignals,
        renderSignalsSection,
        renderWatchlistSection,
        renderGuardrailPeriod,
        render
    };
};
