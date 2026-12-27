# tickerTalk

Last updated: 2026-05-17 — Commit-ready

## Overview
tickerTalk is a Flask chat app for stock analysis. A local LLM decides which tools to call, the tools fetch live market/news data, and the backend returns a rich analysis card with the chart, heatmap badges, news, and horizon recommendations.

## What the current UI shows
The chat response can include three pieces at once:
1. Tool chips that show which tools ran.
2. `analysis_html`, which renders the card with the chart toggle and heatmap badges.
3. A plain-text reply from the assistant.

The UI also includes:
- A Stop button that cancels an in-flight request.
- Inline source citations when news/web search tools are used.
- Time Horizon Recommendations shown before news in the analysis card.
- 5 news items shown by default, with a "View all news (N)" toggle for the rest.

## Architecture
| Layer | Role |
|-------|------|
| `core/` | Pure recommendation logic and domain models |
| `adapters/` | Yahoo Finance, Finnhub, FinBERT, and company lookup wrappers |
| `application/` | `StockAnalysisUseCase` orchestration |
| `web/` | Flask routes, agent loop, HTML formatting, and browser UI |

## Current recommendation flow
1. User asks for analysis or a follow-up in the browser.
2. `AgentService` builds the prompt and calls `LLMService.generate_raw()`.
3. The LLM emits `<tool_call>` blocks.
4. `ToolExecutor` resolves the ticker and runs full analysis.
5. `FormattingService` renders the analysis card.
6. The browser displays the card plus the assistant reply.

If the model skips tools on an analysis-style request, the backend now forces the full analysis path so the chart and heatmap still appear.

General company questions are guarded to avoid unnecessary full-analysis cards.

## Multi-horizon weights
| Horizon | Fundamental | Technical | Sentiment |
|---------|-------------|-----------|-----------|
| Short | 0.00 | 0.80 | 0.20 |
| Medium | 0.55 | 0.35 | 0.10 |
| Long | 0.80 | 0.20 | 0.00 |

## Run locally
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Add FINNHUB_API_KEY to config/.env, or export it in your shell.
./scripts/run-local.sh
```

The app has separate pages: stock analysis and chat at `http://127.0.0.1:5001/`, and the
paper-trading dashboard at `http://127.0.0.1:5001/paper-trading`. Use the header navigation
to switch between them.

## Local paper trading
Paper trading is a separate **local simulation only**: no broker connection or live order
execution is available. The local launcher above starts the web app and collector together.
Leave the terminal open; press Ctrl+C to stop both. If either process exits unexpectedly, the
launcher reports the error and stops the other. The dashboard shows whether automatic buys are
enabled, the collector is running, and the feed is connected.

The web app and collector remain separate processes. For web-only development, run
`.venv/bin/python web/app.py`; in that mode the collector must be started separately with
`.venv/bin/python -m scripts.run_paper_trader`.

The collector uses forward-only Finnhub WebSocket trades; Finnhub Free entitlement and rate
limits are not verified by this project. The account is stored locally in SQLite
(`~/.tickertalk/paper_trading_v3.sqlite3` by default; configure `PAPER_TRADING_DB_PATH` to change
it). Read [PAPER_TRADING.md](PAPER_TRADING.md) for strategy assumptions, risk controls,
collector status, and the shakeout/frozen-cohort evaluation protocol before starting the
collector. New accounts have automatic paper entries enabled by default; they can be paused
from the dashboard. The provided app and Gunicorn configurations bind to loopback by default.

## Test and format
```bash
pytest tests/unit
black . && isort . && ruff check .
```

## Environment variables
- `FINNHUB_API_KEY` is required for news and the paper-trading collector.
- `SECRET_KEY` signs Flask sessions.
- `LLM_PROVIDER` defaults to `ollama`.
- `OLLAMA_URL` points at the local Ollama chat endpoint.

## Notes
- Session history is plain text only.
- `data-ticker` on the analysis card is the authoritative ticker for follow-ups.
- Repetitive follow-up prompts are rewritten into context-aware suggestions.
- `src/agent.py` and `src/mcp_orchestrator.py` are legacy references only.
