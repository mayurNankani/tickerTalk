# Local paper-trading MVP

This is a **local paper simulation only**. There are no broker packages, broker connections,
live orders, or execution paths. It uses a fixed $1,000 virtual account and durable SQLite
storage at `~/.tickertalk/paper_trading_v3.sqlite3` (or `PAPER_TRADING_DB_PATH`).
The web process and standalone worker use the same path resolver. An absolute
`PAPER_TRADING_DB_PATH` is used as-is; a relative value is resolved from the repository
root (not the process working directory). If it is unset, both use the home-directory
default above.

Version 3 starts a **new $1,000 account**; it does not migrate or overwrite the prior
`paper_trading.sqlite3` account. Preserve the old database separately. An explicit path
to an older-format database is rejected without modifying it.

## Start the app and collector

1. Create and install the project virtual environment, including `websocket-client`:

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

2. Set `FINNHUB_API_KEY` in `config/.env` or the worker environment. The standalone
   worker explicitly loads the repository's `config/.env`; an already-set process
   environment variable takes precedence. Credentials are not written to status or logs.
   Set `PAPER_TRADING_DB_PATH` in that same file or worker environment to select the
   shared SQLite file.
3. Start both processes together:

   ```bash
   ./scripts/run-local.sh
   ```

Leave that terminal open and press Ctrl+C to stop both. The launcher waits for the paper
API to respond before starting the collector; if either process exits, it reports the error
and stops the other. A running collector does not guarantee a connected feed. Check the
dashboard status for the feed, guardrails and whether automatic buys are paused. New accounts
allow automatic paper buys by default once their data and strategy requirements are met.

For web-only development, `.venv/bin/python web/app.py` still starts just the web app; start
`.venv/bin/python -m scripts.run_paper_trader` separately if needed.

The worker obtains an expiring SQLite process lease; concurrent workers cannot own the feed.
If the lease expires or renewal fails, the worker stops; a long system sleep, another
collector taking an expired lease, or a database problem may require investigation. Restart
the launcher after checking that no other collector is running. While the collector is
stopped, simulated exits and data collection do not run. Restarting retains the existing
automatic-buy setting and does not restore data missed during the interruption.
Creating Flask/Gunicorn app workers does not start this collector. The Flask app factory
registers `init_paper_trading_routes()` from `web.routes.paper_trading_routes`; the web/API
process only serves paper-trading state and controls. Flask's development server and the
provided Gunicorn configuration bind to `127.0.0.1` by default. Do not expose this local-only
simulation API beyond loopback without adding and reviewing an explicit security boundary.

The feed subscribes only to user-active symbols (plus symbols with open positions) and builds
UTC 1-minute OHLCV bars from received Finnhub stock trades. Collection is forward-only:
there is no Yahoo fallback, quote/spread feed, or historical backfill. Missing minutes are
recorded as gaps and never fabricated. Finnhub WebSocket trade-feed entitlement and rate limits
are unverified; the runtime status makes connection errors visible. The built-in NYSE
calendar covers 2026 and 2027, including scheduled early closes; unscheduled closures are
not covered. Years outside that range do not permit new entries.

Database startup errors identify the path setting, permissions, or disk-space checks to make;
the worker does not silently fall back to another database. Do not put secrets in command-line
arguments or logs.

## Simulation assumptions

- Fixed, dated 30-stock high-volume S&P-derived universe as of 2026-12-28; it is not an official
  index constituent file. Only the 30 symbols in `core.paper_trading.universe.SEED_UNIVERSE` can be
  active. Users may remove and later re-add any of those symbols; there are no arbitrary ticker
  replacements. The active-watchlist cap is 30.
- On startup, existing active watchlist entries outside that fixed corpus are deactivated, and
  their pending buy orders are canceled. Their database rows and all historical bars, orders,
  fills, trades, and signals are retained. Existing open out-of-corpus positions remain monitored
  and are flagged for exit; they close only at a subsequent observed trade, with no fabricated
  price. Snapshot watchlist/position records identify `out_of_universe` and `legacy` symbols,
  and positions expose `exit_requested`. Inactive members of the fixed corpus remain in the
  watchlist snapshot so they can be re-added.
- The unvalidated deterministic long-only strategy (`momentum-vwap-15m-v3`) checks entries
  together every 15 minutes after the relevant minute closes and an eight-second grace period.
  At least 80% of active symbols need usable, current bars; a symbol also needs at least 90%
  coverage of elapsed session minutes for its session VWAP. Up to three missing minutes in
  the 31-minute momentum window are tolerated, no more than two consecutively. A candidate
  needs a 30-minute increase of at least 0.75%, a price at least 0.1% above session VWAP,
  and at least half the covered universe above VWAP. The volatility-normalized ranking is
  not a prediction or a probability of profit.
- A one-session VWAP override, when explicitly requested, disables the VWAP entry, breadth,
  coverage and ordinary VWAP exit rules for the current New York market date only. Rolling
  price-data checks, stops, loss limits and end-of-day exits remain active. Such checks are
  recorded under a separate momentum-only strategy version and are not directly comparable
  with normal-strategy results. The override expires automatically at the next market date.
- Risk and exit checks run every minute, and an observed trade crossing a held position's
  stop queues an exit immediately. An ordinary exit requires at least 60 minutes held
  and three consecutive closes at least 0.2% below session VWAP. Stop, loss-limit, removal,
  and scheduled flatten exits do not wait for the minimum hold. Entry checks start after
  the 10:00 New York bar and end after the bar labelled 75 minutes before the scheduled
  close (2:45 PM ET / 11:45 AM PT on regular days); flattening begins 15 minutes before close.
- Fills require an observed trade after the decision. Buys expire after three minutes;
  exit orders remain pending. A combined spread-plus-slippage assumption of 25 basis
  points is applied adversely on each side; commission is zero. These are assumptions,
  not measured spreads or guaranteed execution. By default, disconnects, queue overflow,
  or a late update for an already finalized session minute halt new entries for the rest
  of that day. The dashboard can disable this all-day halt until re-enabled; this increases
  the risk of unreliable simulation results. Lost updates still cancel pending buys, and
  stale-price, missing-data, and other entry checks remain in force. Re-enabling the halt
  on a day when data was lost blocks entries and cancels pending buys again.
- At most five positions and five new entries per day, with one entry per symbol per day.
  Fractional quantities are rounded down to four decimals and the minimum order is $25.
  Sizing targets 0.2% of equity in estimated stop risk per position and 1% across open
  positions, including assumed exit cost, subject to a 20% position cap and a 40% sector
  cap where the sector is known. The fixed-at-entry stop is
  `clamp(2 × one-minute volatility × sqrt(60), 1%, 2.5%)`. This is not ATR protection
  or a guaranteed loss limit. Gaps, missing trades, and late fills can produce larger losses.
- Persisted equity-loss guardrails take a baseline at the first processed session-minute check in each
  America/New_York calendar day and Monday-start week (timestamps originate in UTC). A loss of
  1% from that daily baseline or 2% from that weekly baseline latches entry halt for the
  corresponding period, cancels pending buys, and queues exits for execution at subsequent
  observed trades. The daily/weekly baseline and breach are stored in SQLite. Entry-halt status,
  baseline, measured loss, and limits are exposed in `risk_guardrails`. These are simulation
  guardrails, not guarantees; stale marks and price gaps can delay or worsen exits. No exit price
  is fabricated. Exits and intraday flattening continue when automation is disabled; automation
  controls new entries only. Missing/stale bars prevent ordinary strategy decisions/executions.
- Point-in-time features and later 15-, 30-, and 60-minute and close outcomes are recorded
  separately; missing outcomes remain missing. A shadow-ranker interface exists, but no ML
  model is trained or used to select trades.

## Evaluation protocol

- The first **five complete observed trading dates are operations-only**. Their fills, P&L,
  turnover, and drawdown are not strategy evidence. A date is marked complete only after
  collected opening and final scheduled New York minute bars have both been observed. This
  checks session endpoints, not uninterrupted feed coverage; gaps remain material.
- The frozen cohort starts at the first completed, locally observed point on a later trading
  date, only after five such complete dates. SQLite durably snapshots its timestamp, start
  equity, strategy version, currently eligible watchlist universe, and any holdings at that
  instant. The first-five-day records are retained, but are excluded from frozen-period
  strategy return, drawdown, turnover, exposure, and post-freeze closed-trade counts. Start
  holdings are identified separately because shakeout may have left positions open.
- Metrics remain unavailable until a later frozen-period equity point exists. Once available,
  net return and drawdown use only frozen-period equity marks, with execution costs already
  represented by fills and conservative liquidation marking. Turnover, exposure, and closed
  trades are likewise frozen-period only. The cash comparator uses the same start equity and
  frozen timestamps, assumes no interest, and has no trading cost.
- The equal-weight buy-and-hold comparator uses the frozen eligible-symbol snapshot and the
  same frozen date interval. Its cost assumption is applied adversely on both entry and exit.
  Prices are forward-only: each eligible symbol uses its first collected price at/after cohort
  start and last price by cohort end. The API reports covered versus eligible symbols; partial
  coverage is explicitly incomplete and must not be mistaken for a complete-universe result.
- Watchlist edits and automation-setting changes while the cohort is running, or a later
  strategy-version change, durably flag the cohort as modified and give the reason. The
  frozen universe remains unchanged for its benchmark; new watchlist symbols do not silently
  enter that baseline. Legacy out-of-corpus migration also flags an existing cohort as modified.
  The cohort is not silently reset. Preserve its history and treat a modified cohort as
  non-comparable rather than asserting it stayed frozen.
- Future screening targets are **40–60+ completed future trading dates and about 100 closed
  post-freeze trades**. These are minimum screening targets, not a significance test, and do
  not establish profitability. No history is backfilled, no profitability claims are made,
  and market-data entitlement is not verified.

## API contract

The new blueprint exposes `GET /api/paper-trading`, optional
`GET /api/paper-trading/status`, and POST operations:

- `/api/paper-trading/automation` with `{"enabled": true|false}`
- `/api/paper-trading/watchlist` with `{"symbol":"AAPL","action":"add"|"remove"}`

Invalid inputs return JSON errors with 4xx status. The response includes account, collector/data
status, watchlist, positions, latest signals, fills/trades, equity history, and evaluation
status. Evaluation reports operations-only status through the five complete observed dates,
then frozen-cohort-only metrics and the two same-period comparators described above. All P&L
and performance values are simulated and include the configured adverse execution cost. Watchlist
adds accept only fixed-universe symbols; a syntactically valid ticker outside that corpus returns
HTTP 400 with its dated supported-universe explanation. Inactive corpus entries are still listed
in the watchlist snapshot. Existing out-of-universe positions are marked as legacy/out-of-universe
and remain monitored through their requested exits.
