# AGENTS.md — tickerTalk Contributor & AI Agent Guide

**tickerTalk** is a conversational stock-analysis assistant (Flask + Alpine.js + Chart.js + Ollama/Gemini + FinBERT) with **TickerTradeLab** paper trading.

Codebase was refactored into small, focused modules so local models (e.g., Cline) can edit individual files cleanly. **Put new code in the focused submodules, not back into the thin top-level facades.** For deeper architecture, request flows, and API details, see `ARCHITECTURE.md`.

---

## Repository Map

```
core/                       # Pure domain — NO I/O, HTTP, or DB imports
  models/                   # Dataclasses (quote, price, news, technical, market_pulse, ...)
  analysis/
    recommendation_engine.py  # Single source of truth for WEIGHTS & rating thresholds
    technical/              # Modular technical engine (indicators, _oscillators, _candles, levels, regime, _horizons, scoring, narratives)
    market_pulse/           # Market regime, session, snapshots, volume, assembler
  paper_trading/            # Strategy, features, ranking, shadow_rankers, sizing, exits, profiles, calendar

adapters/                   # External I/O implementations (one Protocol per category)
  market_data/              # Yahoo Finance, screener, market pulse, peers, insider, ownership, dividends
  news/                     # Finnhub news
  sentiment/                # FinBERT (MPS → CUDA → CPU)
  company_lookup/           # Yahoo ticker lookup
  paper_trading/
    sqlite_repository.py    # Thin facade over repo/ (schema, orders_fills, risk_metrics, leases_snapshot, universe_bars)

application/
  use_cases/run_stock_analysis.py  # Main stock analysis orchestrator
  paper_trading/            # engine.py, service.py, worker.py, config.py

src/                        # Legacy scoring & atomic tools (still used by StockAnalysisUseCase)
  agent_improved.py         # Facade over src/scoring/ (fundamental, technical, horizon_summaries, constants)
  tools/                    # Atomic tools (web_search, article_scraper, finnhub_news, rss_news, sentiment, etc.)

web/                        # Flask + Alpine.js presentation layer
  app.py, config.py         # App factory + MODEL_MAP / env config
  prompts/agent_system.txt  # Agent system prompt ({tool_descriptions} auto-injected)
  repositories/stock_repository.py
  routes/                   # stock_routes.py (/, /chat, /paper-trading), api_routes.py (/api/*), paper_trading_routes.py
  services/                 # Thin facades backed by modular subpackages:
    agent_service.py        # ← services/agent/ (routing, tool_call_parser, ticker_guard, analysis_flows, recovery, market_pulse, indicator_context, postprocess, turn_lifecycle)
    agent_tools.py          # ToolExecutor for the 9 tools in tool_schemas.py
    formatting_service.py   # ← services/formatting/ (recommendations, technical, price_chart, detail_tabs, comparison, market_pulse, text_utils)
    stock_service.py        # ← services/stock/ (ticker_resolver, analysis_hydrator, market_data)
    llm_service.py          # ← services/llm/ (Ollama/Gemini, model_catalog, formatting)
    query_service.py        # ← services/query/ (article_matcher, comparison_helper)
  index.html                # Single-page UI
  js/                       # Modular frontend: components/ (Alpine), analysis-*.js, chart-*.js, paper-*.js (main.js & components.js are thin wrappers)
  styles/                   # Modular CSS imported in cascade order by web/style.css

tests/unit/                 # Pytest unit tests
scripts/                    # run-local.sh, run_local.py, run_paper_trader.py, evaluators
```

---

## Agent & Tooling Flow

- **Chat entry:** `web/routes/stock_routes.py` (`/chat`) → `AgentService.run()` (`web/services/agent_service.py`).
- **App tool-call parser:** `web/services/agent/tool_call_parser.py` (max 5 iterations). Do NOT use the app's internal tool-call format when calling Cline tools.
- **Registered tools (`web/services/tool_schemas.py`):** `resolve_ticker`, `run_full_analysis`, `get_stock_snapshot`, `get_news`, `get_price_history`, `get_earnings`, `get_technical_setup`, `get_market_pulse`, `web_search`.
- **Add a tool:** Add schema in `web/services/tool_schemas.py` → implement handler & register in `web/services/agent_tools.py` (auto-injected into the system prompt).
- **Add an adapter:** Implement Protocol in `adapters/<category>/interface.py` → wire in `web/repositories/stock_repository.py` and/or `StockAnalysisUseCase`.

---

## Key Invariants (Do Not Break)

- **Keep `core/` pure:** No network, Flask, or DB imports inside `core/`. Do not rename `core/models/` dataclass fields.
- **Keep files small:** Add new helpers to the relevant submodule (`services/agent/`, `services/formatting/`, `adapters/paper_trading/repo/`, `web/js/`, `web/styles/`) rather than growing facade files.
- **Ticker validation:** Always validate resolved tickers via `get_quote()` (`price is not None`). Do not weaken `_build_ticker_hint` / `_correct_ticker_arg` in `web/services/agent/ticker_guard.py`.
- **Weights:** Edit recommendation weights only in `core/analysis/recommendation_engine.py` (`WEIGHTS`: short `0.80T/0.20S`, medium `0.55F/0.35T/0.10S`, long `0.80F/0.20T`).
- **Session & DOM contracts:**
  - `session["conversation_history"]` stores **plain text only** (never HTML blobs).
  - `FormattingService` must keep `<div class='analysis-block' data-ticker='TICKER'>` — JS chart handlers depend on `data-ticker`.
- **Article matching:** Do not lower overlap thresholds in `web/services/query/article_matcher.py` (`find_matching_article`).
- **Price intervals:** `1d` → `5m`, `5d` → `15m`, `1mo`+ → `1d`.

---

## Common Commands

```bash
# Run locally (web app on [http://127.0.0.1:5001](http://127.0.0.1:5001))
./scripts/run-local.sh          # or: source .venv/bin/activate && python web/app.py

# Run unit tests
.venv/bin/pytest tests/unit

# Lint & format (Python 3.11, line-length 100)
.venv/bin/ruff check .
.venv/bin/black .
```