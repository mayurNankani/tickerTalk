# tickerTalk — Architecture Reference

Comprehensive architectural reference for **tickerTalk** (conversational stock-analysis assistant) and **TickerTradeLab** (local paper-trading system). For a concise contributor/agent cheat sheet, see `AGENTS.md`.

---

## 1. System Overview & Architectural Pattern

tickerTalk follows a **layered, Clean Architecture** design with a **facade + focused submodules** structure introduced so both humans and local coding models (e.g. Cline) can read and edit individual modules cleanly without navigating multi-thousand-line files.

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Browser (Alpine.js + Chart.js)                                         │
│  web/index.html · web/js/components/* · web/js/* · web/styles/*         │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ HTTP (JSON / HTML fragments)
┌───────────────────────────────▼─────────────────────────────────────────┐
│  Presentation & Orchestration (web/)                                    │
│  Routes: stock_routes.py · api_routes.py · paper_trading_routes.py      │
│  Thin Facades → Modular Subpackages:                                    │
│    agent_service.py      ← web/services/agent/*                         │
│    formatting_service.py ← web/services/formatting/*                    │
│    stock_service.py      ← web/services/stock/*                         │
│    llm_service.py        ← web/services/llm/*                           │
│    query_service.py      ← web/services/query/*                         │
│    agent_tools.py        + tool_schemas.py (9 registered tools)         │
└───────────────┬───────────────────────────────────┬─────────────────────┘
                │                                   │
┌───────────────▼───────────────────┐   ┌───────────▼─────────────────────┐
│  Application Use Cases            │   │  Paper Trading Worker Process   │
│  application/use_cases/           │   │  scripts/run_paper_trader.py    │
│    run_stock_analysis.py          │   │  application/paper_trading/     │
│  src/agent_improved.py            │   │    worker.py · engine.py        │
│    ← src/scoring/* · src/tools/*  │   │    service.py · config.py       │
└───────────────┬───────────────────┘   └───────────┬─────────────────────┘
                │                                   │
┌───────────────▼───────────────────────────────────▼─────────────────────┐
│  Adapters (adapters/) — External I/O behind typing.Protocol interfaces  │
│  market_data/ · news/ · sentiment/ · company_lookup/ · paper_trading/   │
└───────────────┬───────────────────────────────────┬─────────────────────┘
                │                                   │
┌───────────────▼───────────────────────────────────▼─────────────────────┐
│  Pure Domain (core/) — ZERO network, Flask, or DB imports               │
│  models/ · analysis/recommendation_engine.py · analysis/technical/      │
│  analysis/market_pulse/ · paper_trading/                                │
└─────────────────────────────────────────────────────────────────────────┘
```

### Facade + Submodule Pattern
Large historical files were split into focused submodules/mixins while keeping top-level files as thin entry points/re-exports for backwards compatibility:
- `web/services/agent_service.py` composes mixins from `web/services/agent/`
- `web/services/formatting_service.py` composes mixins from `web/services/formatting/`
- `web/services/stock_service.py`, `llm_service.py`, `query_service.py` delegate to `stock/`, `llm/`, `query/`
- `adapters/paper_trading/sqlite_repository.py` composes repo mixins from `adapters/paper_trading/repo/`
- `src/agent_improved.py` delegates scoring to `src/scoring/`
- `web/main.js`, `web/components.js`, and `web/style.css` act as thin wrappers/manifests over `web/js/` and `web/styles/`

**Rule:** Add new logic to the relevant submodule, never back into the thin top-level facade.

---

## 2. Module Breakdown

### `core/` — Pure Domain Layer (No I/O)
| Path | Responsibility |
|------|----------------|
| `core/models/` | Immutable/plain dataclasses: `quote`, `price`, `news`, `fundamental`, `technical`, `sentiment`, `recommendation`, `company`, `market`, `market_pulse`, `peer`, `insider`, `ownership`. Do not rename fields. |
| `core/analysis/recommendation_engine.py` | Single source of truth for `WEIGHTS` and `RATING_THRESHOLDS` across short/medium/long horizons. |
| `core/analysis/technical/` | Modular technical engine: `indicators.py`, `_oscillators.py`, `_candles.py`, `levels.py`, `regime.py`, `_horizons.py`, `scoring.py`, `narratives.py`, `models.py`. |
| `core/analysis/market_pulse/` | Market-wide pulse domain logic: `session.py`, `snapshots.py`, `volume.py`, `regime.py`, `assembler.py`. |
| `core/paper_trading/` | Pure trading logic: `strategy.py`, `features.py`, `ranking.py`, `shadow_rankers.py`, `sizing.py`, `exits.py`, `profiles.py`, `universe.py`, `calendar.py`, `constants.py`, `flags.py`, `models.py`, `paths.py`. |

### `adapters/` — External I/O Implementations
Each category defines an `interface.py` (`typing.Protocol`) and one or more concrete adapters.
| Path | Responsibility |
|------|----------------|
| `adapters/market_data/` | Yahoo Finance quotes/history (`yahoo_finance_adapter.py`), screener (`yahoo_finance_screener_adapter.py`), market pulse (`yahoo_market_pulse_adapter.py`), peers, insider, ownership, and Finnhub dividends/insiders. |
| `adapters/news/` | Finnhub company news (`finnhub_adapter.py`). |
| `adapters/sentiment/` | Local FinBERT sentiment scoring (`finbert_adapter.py`, auto-selects MPS → CUDA → CPU). |
| `adapters/company_lookup/` | Company name → ticker resolution (`yahoo_company_lookup_adapter.py`). |
| `adapters/paper_trading/` | `finnhub_feed.py` (websocket trade stream + minute bar aggregator), `daily_context.py`, and `sqlite_repository.py` (facade over `repo/schema.py`, `orders_fills.py`, `risk_metrics.py`, `leases_snapshot.py`, `universe_bars.py`). |

### `application/` & `src/` — Use Cases & Legacy Scoring
| Path | Responsibility |
|------|----------------|
| `application/use_cases/run_stock_analysis.py` | Orchestrates full stock analysis (quote, price history, fundamentals, technicals, news, sentiment, recommendations, peers, insiders, ownership). |
| `application/paper_trading/` | `worker.py` (process owner: websocket thread + lease heartbeat thread + single decision thread), `engine.py` (single-threaded minute/quarter-hour decision engine), `service.py` (read/control facade for Flask), `config.py`. |
| `src/agent_improved.py` + `src/scoring/` | Legacy fundamental/technical scoring (`fundamental.py`, `technical.py`, `horizon_summaries.py`, `constants.py`) still invoked by `StockAnalysisUseCase`. |
| `src/tools/` | Atomic helpers (`web_search.py`, `article_scraper.py`, `finnhub_news.py`, `rss_news.py`, `sentiment_analysis.py`, `fundamental_analysis.py`, `technical_analysis.py`, `company_search.py`). |

### `web/` — Flask Backend & Frontend
| Path | Responsibility |
|------|----------------|
| `web/app.py`, `web/config.py` | Flask app factory (`create_app`), blueprint registration, env config (`config/.env`), `MODEL_MAP`. |
| `web/repositories/stock_repository.py` | Wires concrete adapters into `StockAnalysisUseCase` and services. |
| `web/prompts/agent_system.txt` | System prompt for `AgentService` (`{tool_descriptions}` auto-injected from `tool_schemas.py`). |
| `web/services/agent/` | `routing.py`, `tool_call_parser.py`, `ticker_guard.py`, `analysis_flows.py`, `recovery.py`, `market_pulse.py`, `market_pulse_format.py`, `indicator_context.py`, `postprocess.py`, `turn_lifecycle.py`, `patterns.py`. |
| `web/services/formatting/` | `recommendations.py`, `technical.py`, `price_chart.py`, `detail_tabs.py`, `comparison.py`, `market_pulse.py`, `text_utils.py`, `constants.py`. |
| `web/services/stock/` | `ticker_resolver.py`, `analysis_hydrator.py`, `market_data.py`. |
| `web/services/llm/` | `model_catalog.py` (Ollama `/api/tags` discovery + defaults), `formatting.py`, plus `llm_service.py` (Ollama & Gemini HTTP calls). |
| `web/services/query/` | `article_matcher.py` (follow-up article matching), `comparison_helper.py`. |
| `web/js/` | Alpine.js components (`components/chat-interface.js`, `market-overview.js`, `stock-chart.js`, `stock-modal.js`, `theme-toggle.js`, `scroll-indicator.js`), analysis/chart modules (`analysis-cards.js`, `analysis-charts.js`, `chart-levels.js`, `chart-renderer.js`), and paper dashboard (`paper-dashboard.js`, `paper-renderers.js`, `paper-charts.js`). |
| `web/styles/` | Modular CSS loaded in exact cascade order by `web/style.css` (`base`, `chat`, `market-overview`, `modal`, `analysis-card-layout`, `analysis-card-controls`, `technical`, `paper-dashboard`, `paper-tables`, `market-pulse`). |

---

## 3. Core Flows

### A. Conversational Chat & Tool Loop (`/chat`)
1. Browser sends `POST /chat` with `{message, model, ...}` (supports client-side cancellation via Stop button).
2. `stock_routes.py` delegates to `AgentService.run()`.
3. `AgentService` loads plain-text `session["conversation_history"]`, runs intent/routing checks (`routing.py`), and attaches a ticker guard hint (`ticker_guard.py`) when a company or symbol is detected.
4. Prompt-based agent loop (max 5 iterations, `MAX_TOOL_ITERATIONS`):
   - Sends messages to `LLMService` (Ollama or Gemini).
   - `tool_call_parser.py` extracts `<tool_call>{"name": "...", "args": {...}}</tool_call>`.
   - `ticker_guard.py` corrects/validates ticker arguments before execution.
   - `ToolExecutor` (`agent_tools.py`) executes the tool and returns structured text + side-channel artifacts (e.g. `analysis_html`, URLs for citations).
   - Loop terminates on a plain-text reply or after recovery guards (`recovery.py`) ensure analysis/market-pulse requests still render full cards if the model skipped tool calls.
5. `FormattingService` renders HTML cards (`analysis_html`) containing `<div class='analysis-block' data-ticker='TICKER'>`.
6. Response returns `{reply, tool_updates, analysis_html}` (and plain-text turn summary is appended to `session["conversation_history"]`).
7. Browser renders `analysis_html` and lazily fetches `/api/price-history` to draw Chart.js price + volume + key-level charts.

### B. Market Pulse Q&A
- General market queries ("how is the market doing today?", "S&P 500 breadth") route to `get_market_pulse` (or fast-path in `web/services/agent/market_pulse.py`).
- `YahooMarketPulseAdapter` fetches index/ETF/sector/volatility snapshots.
- `core/analysis/market_pulse/` computes session phase, relative volume, breadth, and market regime, then `web/services/formatting/market_pulse.py` renders the market pulse card.

### C. TickerTradeLab Paper Trading
- **Process separation:** The Flask web app **never** spawns or owns the trading collector. The collector runs as a standalone process (`scripts/run_paper_trader.py` or alongside the web app via `./scripts/run-local.sh`).
- **Worker threading (`application/paper_trading/worker.py`):**
  1. Websocket thread (`FinnhubTradeFeed`) receives live trades and enqueues them.
  2. Lease heartbeat thread maintains an exclusive SQLite writer lease.
  3. Main decision thread runs `PaperTradingEngine` (strictly single-threaded): aggregates finalized 1-minute bars, evaluates exits/risk limits every completed minute, evaluates ranked entries across the watchlist on quarter-hour boundaries, and simulates fills only on trades timestamped after decisions.
- **Shadow rankers (`core/paper_trading/shadow_rankers.py`):** Evaluates alternative ranking strategies alongside the active strategy for offline comparison (`scripts/evaluate_paper_shadow_rankers.py`).
- **Web dashboard:** `paper_trading_routes.py` reads per-profile SQLite databases via `PaperTradingService` and exposes read/control endpoints to `/paper-trading` (`web/js/paper-*.js`).

---

## 4. Registered Agent Tools (`web/services/tool_schemas.py`)

| Tool | Purpose |
|------|---------|
| `resolve_ticker` | Resolves company name or ticker to a validated symbol (verified via `get_quote()`, `price is not None`). |
| `run_full_analysis` | Runs `StockAnalysisUseCase` (quote, fundamentals, technicals, news, FinBERT sentiment, horizon recommendations) and produces the full analysis card. |
| `get_stock_snapshot` | Fast quote, valuation, and key stats snapshot without running full analysis. |
| `get_news` | Latest Finnhub company news with source URLs. |
| `get_price_history` | Historical OHLCV series for charting (`1d` → `5m`, `5d` → `15m`, `1mo`+ → `1d`). |
| `get_earnings` | Earnings history and upcoming dates. |
| `get_technical_setup` | Modular technical analysis (regime, oscillators, candle patterns, support/resistance levels, horizon setups). |
| `get_market_pulse` | Broad market regime, major indices, sector performance, and volume pulse. |
| `web_search` | DuckDuckGo fallback search for general/recent web context. |

---

## 5. Recommendation Weights & Scoring

Defined solely in `core/analysis/recommendation_engine.py`:

| Horizon | Fundamental | Technical | Sentiment |
|---------|-------------|-----------|-----------|
| Short | 0.00 | 0.80 | 0.20 |
| Medium | 0.55 | 0.35 | 0.10 |
| Long | 0.80 | 0.20 | 0.00 |

- **Rating thresholds:** `>= 70.0` → `buy`, `>= 40.0` → `hold`, `< 40.0` → `sell`.

---

## 6. HTTP Endpoints & Key Contracts

### Routes
- **Pages & Chat (`web/routes/stock_routes.py`):**
  - `GET /` — Main chat & analysis SPA
  - `GET /paper-trading` — TickerTradeLab dashboard
  - `POST /chat` — Conversational agent turn
  - `POST /chat/reset` — Clear chat session history
- **Stock & App API (`web/routes/api_routes.py`):**
  - `GET /api/models` — Available LLM models (Ollama discovery + defaults)
  - `GET /api/price-history` — Chart OHLCV data
  - `GET /api/logo/<symbol>` — Company logo lookup
  - `GET /api/market-overview` — Market overview banner data
  - `GET /api/stock-info` — Quick stock snapshot
  - `GET /api/stock-analysis` — Structured stock analysis
  - `GET /api/health` — Health check
- **Paper Trading API (`web/routes/paper_trading_routes.py`):**
  - `GET /api/paper-trading` — Full dashboard snapshot (supports `?profile=`)
  - `GET /api/paper-trading/status` — Collector & lease status
  - `POST /api/paper-trading/automation` — Pause/resume automated entries
  - `POST /api/paper-trading/watchlist` — Update watched symbols
  - `POST /api/paper-trading/data-loss-halt` — Acknowledge/clear data-loss halt

### Critical Invariants
- **Session history:** `session["conversation_history"]` stores **plain text only** (never HTML blobs).
- **DOM contract:** Analysis cards must preserve `<div class='analysis-block' data-ticker='TICKER'>` — JS chart handlers and follow-up context rely on `data-ticker`.
- **Ticker validation:** Never accept a resolved ticker without verifying `get_quote()` returns a non-null `price`. Do not weaken `_build_ticker_hint` / `_correct_ticker_arg` in `web/services/agent/ticker_guard.py`.
- **Article matching:** Do not lower overlap thresholds in `web/services/query/article_matcher.py` (`find_matching_article`).
- **General info vs. analysis guard:** General company-info questions should not trigger full recommendation cards unless analysis/recommendation intent is clear.

---

## 7. External Services & Configuration

Configuration is loaded from `config/.env` via `web/config.py` (existing environment variables take precedence).

| Service | Role | Key Env Vars |
|---------|------|--------------|
| **Ollama** | Default local LLM inference & `/api/tags` model discovery | `LLM_PROVIDER=ollama`, `OLLAMA_URL`, `OLLAMA_THINK`, `LLM_TIMEOUT` |
| **Google Gemini** | Optional cloud LLM provider | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_TIMEOUT` |
| **Yahoo Finance (`yfinance`)** | Quotes, OHLCV history, fundamentals, market pulse, screener, company lookup | — |
| **Finnhub** | Company news, logos, dividends/insiders, live paper-trading trade websocket | `FINNHUB_API_KEY` |
| **FinBERT** | Local financial news sentiment (`adapters/sentiment/finbert_adapter.py`) | — |
| **DuckDuckGo** | Web search fallback (`web_search` tool) | — |

---

## 8. Extension Guide

- **Add a new agent tool:**
  1. Add JSON schema in `web/services/tool_schemas.py`.
  2. Implement handler and register it in `web/services/agent_tools.py` (the tool description is auto-injected into `web/prompts/agent_system.txt`).
  3. Add unit tests in `tests/unit/`.
- **Add a new external data adapter:**
  1. Implement the `Protocol` in `adapters/<category>/interface.py`.
  2. Wire it in `web/repositories/stock_repository.py` and/or `application/use_cases/run_stock_analysis.py`.
- **Add UI behavior or styles:**
  - Add JS to the matching module under `web/js/` (or a new component in `web/js/components/`).
  - Add CSS to the matching file under `web/styles/` (and register in `web/style.css` if adding a new stylesheet).
