"""Agent Tools
Defines the tools available to the stock analysis agent, including
their JSON schemas (for Ollama tool calling) and executor functions.
"""
from __future__ import annotations
import json
from typing import Any, Dict, List, Tuple
from repositories.stock_repository import IStockRepository
from src.tools.web_search import ddg_search
from services.tool_schemas import TOOL_SCHEMAS


# ---------------------------------------------------------------------------
# Tool executors — called by the agent loop
# Returns: (result_text, user_facing_label)
# ---------------------------------------------------------------------------

class ToolExecutor:
    def __init__(self, repository: IStockRepository, stock_service, formatting_service=None):
        self.repository = repository
        self.stock_service = stock_service
        self.formatter = formatting_service

    def execute(self, tool_name: str, args: Dict[str, Any]) -> Tuple[str, str]:
        """Execute a tool by name. Returns (result_json_str, user_label)."""
        handlers = {
            "resolve_ticker": self._resolve_ticker,
            "run_full_analysis": self._run_full_analysis,
            "get_stock_snapshot": self._get_stock_snapshot,
            "get_technical_setup": self._get_technical_setup,
            "get_news": self._get_news,
            "get_price_history": self._get_price_history,
            "get_earnings": self._get_earnings,
            "get_market_pulse": self._get_market_pulse,
            "web_search": self._web_search,
        }
        handler = handlers.get(tool_name)
        if not handler:
            return json.dumps({"error": f"Unknown tool: {tool_name}"}), f"Unknown tool: {tool_name}"
        return handler(args)

    def _resolve_ticker(self, args: Dict) -> Tuple[str, str]:
        name = args.get("company_name", "")
        label = f"🔍 Resolving ticker for '{name}'..."
        candidate = name.strip().upper()

        # If input looks like a ticker or ^-prefixed index symbol,
        # validate it directly first — avoids fuzzy-search returning the wrong stock.
        import re as _re
        if _re.fullmatch(r'(?:\^[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,2})?|[A-Z0-9]{1,6}(?:\.[A-Z]{1,2})?)', candidate):
            quote = self.repository.get_quote(candidate)
            if quote.get("status") == "ok" and quote.get("data", {}).get("price") is not None:
                data = quote.get("data", {})
                return json.dumps({
                    "ticker": candidate,
                    "company_name": data.get("name") or candidate,
                }), label

        # Fall back to fuzzy company name search
        match = self.repository.search_company(name)
        if not match:
            return json.dumps({"error": f"Could not resolve ticker for '{name}'"}), label
        result = {"ticker": match["symbol"], "company_name": match.get("long_name") or match.get("short_name") or name}
        return json.dumps(result), label

    def _run_full_analysis(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper()
        label = f"📊 Running full analysis for {ticker}..."
        try:
            from services.stock_service import StockAnalysisService
            analysis = self.stock_service.get_analysis(ticker, ticker)
            recs = analysis.recommendations or {}
            quote = analysis.quote or {}
            quote_data = quote.get("data", {})

            short = recs.get("short_term", {}) or {}
            medium = recs.get("medium_term", {}) or {}
            long_ = recs.get("long_term", {}) or {}
            fundamental = recs.get("fundamental", {}) or {}
            technical = recs.get("technical", {}) or {}
            sentiment = recs.get("sentiment", {}) or {}

            news_list = analysis.news.get("news", [])[:5]
            news_lines = [f"- {a.get('headline', '')}" for a in news_list]

            # Render the full HTML card using FormattingService (includes chart,
            # heatmap badges, logo, expandable sections).
            rendered_html = ""
            if self.formatter:
                try:
                    rendered_html = self.formatter.format_analysis_html(analysis)
                except Exception as fmt_err:
                    import traceback
                    print(f"[Agent] FormattingService error: {fmt_err}")
                    traceback.print_exc()

            technical_brief = recs.get("technical_brief")
            if technical_brief is None and isinstance(technical, dict):
                technical_brief = technical.get("technical_brief")

            result = {
                "ticker": ticker,
                "company_name": analysis.company_name,
                "company_description": getattr(analysis, "company_description", ""),
                "price": quote_data.get("price") if isinstance(quote_data, dict) else None,
                "currency": (quote_data.get("currency") if isinstance(quote_data, dict) else None) or "USD",
                "recommendations": {
                    "short_term": {"label": short.get("label"), "summary": short.get("summary"), "score": short.get("score")},
                    "medium_term": {"label": medium.get("label"), "summary": medium.get("summary"), "score": medium.get("score")},
                    "long_term": {"label": long_.get("label"), "summary": long_.get("summary"), "score": long_.get("score")},
                    "fundamental": {"summary": fundamental.get("summary"), "score": fundamental.get("score")},
                    "technical": {"summary": technical.get("summary"), "score": technical.get("score")},
                    "sentiment": {"summary": sentiment.get("summary"), "score": sentiment.get("score")},
                },
                "recent_news_headlines": news_lines,
                "analysis_html": rendered_html,
            }
            if isinstance(technical_brief, dict):
                result["technical_brief"] = technical_brief
            return json.dumps(result), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label

    def _get_stock_snapshot(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper()
        label = f"⚡ Fetching live snapshot for {ticker}..."
        try:
            import math
            import yfinance as yf
            t = yf.Ticker(ticker)
            try:
                fi = t.fast_info
            except Exception:
                fi = None
            try:
                raw_info = t.info or {}
                info = raw_info if isinstance(raw_info, dict) else {}
            except Exception:
                info = {}

            def _clean(v):
                """Replace NaN/inf with None so json.dumps produces valid JSON."""
                if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                    return None
                return v

            def _clean_text(v) -> str | None:
                if not isinstance(v, str):
                    return None
                text = " ".join(v.split()).strip()
                return text or None

            def _truncate_summary(text: str | None, limit: int = 500) -> str | None:
                if not text:
                    return None
                if len(text) <= limit:
                    return text
                snippet = text[:limit]
                for sep in (". ", "! ", "? "):
                    idx = snippet.rfind(sep)
                    if idx >= int(limit * 0.6):
                        return snippet[: idx + 1].strip()
                cut = snippet.rsplit(" ", 1)[0].rstrip(" ,;:-") if " " in snippet else snippet
                return (cut or snippet).strip() + "..."

            def _fi_or_info(fi_key: str, *info_keys: str):
                if fi is not None:
                    try:
                        val = _clean(getattr(fi, fi_key))
                        if val is not None:
                            return val
                    except Exception:
                        pass
                    try:
                        raw = fi.get(fi_key) if hasattr(fi, "get") else fi[fi_key]
                        val = _clean(raw)
                        if val is not None:
                            return val
                    except Exception:
                        pass
                for key in info_keys:
                    val = _clean(info.get(key))
                    if val is not None:
                        return val
                return None

            company_name = info.get("shortName") or info.get("longName") or ticker
            currency = info.get("currency") or "USD"
            price = _fi_or_info("last_price", "regularMarketPrice", "currentPrice")
            week_52_high = _fi_or_info("year_high", "fiftyTwoWeekHigh")
            week_52_low = _fi_or_info("year_low", "fiftyTwoWeekLow")
            avg_volume_3m = _fi_or_info(
                "three_month_average_volume",
                "averageDailyVolume3Month",
                "averageVolume",
            )
            sector = _clean_text(info.get("sector"))
            industry = _clean_text(info.get("industry"))
            business_summary = _truncate_summary(
                _clean_text(info.get("longBusinessSummary"))
                or _clean_text(info.get("description"))
            )

            if price is None:
                try:
                    quote = self.repository.get_quote(ticker)
                    if isinstance(quote, dict) and quote.get("status") == "ok":
                        qdata = quote.get("data") or {}
                        if isinstance(qdata, dict):
                            price = _clean(qdata.get("price"))
                            if company_name == ticker and qdata.get("name"):
                                company_name = qdata["name"]
                            if not info.get("currency") and qdata.get("currency"):
                                currency = qdata["currency"]
                except Exception:
                    pass

            result = {
                "ticker": ticker,
                "company_name": company_name,
                "price": price,
                "currency": currency,
                "sector": sector,
                "industry": industry,
                "business_summary": business_summary,
                "trailing_pe": _clean(info.get("trailingPE")),
                "forward_pe": _clean(info.get("forwardPE")),
                "market_cap": _clean(info.get("marketCap")),
                "52w_high": week_52_high,
                "52w_low": week_52_low,
                "avg_volume_3m": avg_volume_3m,
                "dividend_yield": _clean(info.get("dividendYield")),
                "eps": _clean(info.get("trailingEps")),
            }
            # Try to include ownership breakdown if available from repository or yfinance info
            ownership = {}
            try:
                if hasattr(self.repository, 'get_ownership_breakdown'):
                    ownership = self.repository.get_ownership_breakdown(ticker) or {}
                else:
                    insider = info.get('heldPercentInsiders')
                    institutional = info.get('heldPercentInstitutions')
                    if insider is not None or institutional is not None:
                        try:
                            insider_val = float(insider) if insider is not None else 0.0
                            inst_val = float(institutional) if institutional is not None else 0.0
                            retail_val = max(0.0, 1.0 - insider_val - inst_val)
                            def _fmt(v):
                                return f"{v * 100:.1f}%"
                            ownership = {
                                'institutional': _fmt(inst_val),
                                'retail': _fmt(retail_val),
                                'insider': _fmt(insider_val),
                            }
                        except Exception:
                            ownership = {}
            except Exception:
                ownership = {}

            result['ownership'] = ownership
            return json.dumps(result), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label

    def _get_technical_setup(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper().strip()
        label = f"📐 Analyzing technical setup for {ticker}..."
        try:
            setup = self.stock_service.get_technical_setup(ticker)
            if not isinstance(setup, dict):
                return json.dumps({"ticker": ticker, "error": "Technical setup unavailable"}), label
            if setup.get("error") and not setup.get("technical_brief"):
                return json.dumps({"ticker": ticker, "error": setup["error"]}), label
            brief = setup.get("technical_brief")
            if isinstance(brief, dict):
                return json.dumps(brief), label
            return json.dumps({"ticker": ticker, "error": "Technical setup unavailable"}), label
        except Exception as e:
            return json.dumps({"ticker": ticker, "error": str(e)}), label

    def _get_news(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper()
        label = f"📰 Fetching latest news for {ticker}..."
        try:
            news_data = self.repository.get_news(ticker)
            articles = news_data.get("news", [])[:5]
            result = {"ticker": ticker, "articles": articles}
            return json.dumps(result), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label

    def _get_price_history(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper()
        period = args.get("period", "1mo")
        label = f"📈 Fetching {period} price history for {ticker}..."
        try:
            history = self.repository.get_price_history(ticker, period)
            dates = history.get("dates", [])
            prices = history.get("prices", [])
            if prices:
                result = {
                    "ticker": ticker,
                    "period": period,
                    "start_price": prices[0],
                    "end_price": prices[-1],
                    "high": max(p for p in prices if p is not None),
                    "low": min(p for p in prices if p is not None),
                    "change_pct": round((prices[-1] - prices[0]) / prices[0] * 100, 2) if prices[0] else None,
                    "data_points": len(prices),
                }
            else:
                result = {"ticker": ticker, "period": period, "error": "No price data available"}
            return json.dumps(result), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label

    def _get_earnings(self, args: Dict) -> Tuple[str, str]:
        ticker = args.get("ticker", "").upper()
        label = f"💰 Fetching earnings data for {ticker}..."
        try:
            earnings = self.repository.get_earnings(ticker)
            data = earnings.get("data", {}) if isinstance(earnings, dict) else {}
            next_earnings = data.get("next_earnings")
            earnings_history = data.get("earnings_history", []) or []
            latest_known_date = None
            if earnings_history and isinstance(earnings_history[0], dict):
                latest_known_date = earnings_history[0].get("date")

            result = {
                "ticker": ticker,
                "next_earnings_available": bool(next_earnings),
                "next_earnings": next_earnings,
                "latest_known_earnings_date": latest_known_date,
                "earnings_history_count": len(earnings_history),
                "status": earnings.get("status", "ok") if isinstance(earnings, dict) else "ok",
                "error": earnings.get("error") if isinstance(earnings, dict) else None,
            }
            return json.dumps(result), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label

    def _get_market_pulse(self, args: Dict) -> Tuple[str, str]:
        raw_focus = str(args.get("focus") or "pulse").strip().lower()
        focus = raw_focus if raw_focus in ("pulse", "volume", "posture", "sectors") else "pulse"
        label_map = {
            "pulse": "🌐 Fetching US market pulse...",
            "volume": "📊 Checking US market ETF volume & participation...",
            "posture": "🧭 Assessing 4-pillar US market regime posture...",
            "sectors": "🗂️ Analyzing US sector breadth & rotation...",
        }
        label = label_map[focus]
        try:
            report = self.stock_service.get_market_pulse()
            payload = (
                report.to_dict()
                if hasattr(report, "to_dict")
                else (dict(report) if isinstance(report, dict) else {"available": False})
            )

            market_pulse_html = ""
            fmt_fn = getattr(self.formatter, "format_market_pulse_html", None)
            if callable(fmt_fn) and payload.get("available"):
                try:
                    market_pulse_html = fmt_fn(report) or ""
                except Exception as fmt_err:
                    print(f"[Agent] FormattingService.format_market_pulse_html error: {fmt_err}")

            payload["focus"] = focus
            payload["market_pulse_html"] = market_pulse_html
            return json.dumps(payload), label
        except Exception as e:
            return json.dumps({"available": False, "error": str(e), "focus": focus}), label

    def _web_search(self, args: Dict) -> Tuple[str, str]:
        query = args.get("query", "")
        label = f"🌐 Searching web: '{query}'..."
        try:
            results = ddg_search(query, max_results=3)
            snippets = [{"title": r.get("title"), "snippet": r.get("snippet", "")[:200], "url": r.get("url")} for r in results]
            return json.dumps({"results": snippets}), label
        except Exception as e:
            return json.dumps({"error": str(e)}), label
