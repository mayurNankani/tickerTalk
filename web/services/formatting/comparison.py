"""Stock comparison and fallback analysis card rendering mixin."""

from __future__ import annotations

import html
from typing import Any, Dict, List

from .constants import RULES_DISCLAIMER


class FormattingComparisonMixin:
    """Render side-by-side stock comparisons and resilient fallback analysis cards."""

    @staticmethod
    def format_comparison_price(quote: Any) -> str:
        """Format price text for comparison table, handling multiple quote shapes."""
        if not isinstance(quote, dict):
            return "N/A"

        qdata = quote.get("data") if isinstance(quote.get("data"), dict) else quote
        if not isinstance(qdata, dict):
            return "N/A"

        raw_price = qdata.get("price")
        if raw_price is None:
            raw_price = qdata.get("currentPrice")

        currency = qdata.get("currency", "")
        try:
            price_val = float(raw_price)
            if currency:
                return f"${price_val:,.2f} {currency}"
            return f"${price_val:,.2f}"
        except Exception:
            return str(raw_price) if raw_price not in (None, "") else "N/A"

    def format_stock_comparison(self, analyses: List[Any]) -> str:
        """Build a side-by-side stock comparison HTML block."""
        cards = []
        rows = []

        for analysis in analyses[:2]:
            card_html = self.format_analysis_html(analysis)
            cards.append(f"<div class='comparison-card'>{card_html}</div>")

            recs = getattr(analysis, "recommendations", {}) or {}
            short = recs.get("short_term", {}) or {}
            medium = recs.get("medium_term", {}) or {}
            long_ = recs.get("long_term", {}) or {}
            price_text = self.format_comparison_price(getattr(analysis, "quote", None))
            rows.append(
                "<tr>"
                f"<td><b>{getattr(analysis, 'ticker', 'N/A')}</b></td>"
                f"<td>{getattr(analysis, 'company_name', 'N/A')}</td>"
                f"<td>{price_text}</td>"
                f"<td>{short.get('label', 'N/A')}</td>"
                f"<td>{medium.get('label', 'N/A')}</td>"
                f"<td>{long_.get('label', 'N/A')}</td>"
                "</tr>"
            )

        return (
            "<div class='comparison-section stock-card'>"
            "<div class='stock-card-header'>"
            "<div>"
            "<div class='stock-name'>Stock Comparison</div>"
            "<div class='stock-price-line'>Side-by-side analysis of the requested stocks.</div>"
            "</div>"
            "</div>"
            "<div class='comparison-summary'>"
            "<table class='comparison-table'>"
            "<thead><tr><th>Ticker</th><th>Company</th><th>Price</th><th>Short</th><th>Medium</th><th>Long</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            "</table>"
            "</div>"
            f"<div class='comparison-grid'>{''.join(cards)}</div>"
            "</div>"
        )

    def build_analysis_fallback_html(self, result_data: Dict, ticker: str) -> str:
        """Build minimal analysis card when richer rendering is unavailable."""
        recs = result_data.get("recommendations", {}) or {}
        price = result_data.get("price")
        currency = result_data.get("currency", "USD")
        company = result_data.get("company_name", ticker)

        def _badge(label: str) -> str:
            label_u = (label or "N/A").upper()
            class_map = {
                "STRONG BUY": "badge-strong-buy",
                "BUY": "badge-buy",
                "HOLD": "badge-hold",
                "SELL": "badge-sell",
                "STRONG SELL": "badge-sell",
            }
            icon_map = {
                "STRONG BUY": "▲▲",
                "BUY": "▲",
                "HOLD": "◆",
                "SELL": "▼",
                "STRONG SELL": "▼▼",
            }
            css_class = class_map.get(label_u, "badge-na")
            icon = icon_map.get(label_u, "—")
            return f"<span class='badge {css_class}'>{icon} {label_u}</span>"

        def _row(title: str, data: Dict) -> str:
            label = data.get("label") or "N/A"
            summary = data.get("summary") or "No summary available"
            return (
                "<div class='rec-row'>"
                "<div>"
                f"<div class='rec-label'>{title}</div>"
                f"<div class='stock-price-line'>{summary}</div>"
                "</div>"
                f"{_badge(label)}"
                "</div>"
            )

        fallback_quote = {
            "price": price,
            "currency": currency,
            "previous_close": result_data.get("previous_close"),
            "change": result_data.get("change"),
            "change_pct": result_data.get("change_pct"),
        }
        header_price_html = self._safe_call(
            self._format_header_price,
            fallback_quote,
            technical_report=result_data.get("technical_report"),
            price_history=result_data.get("price_history"),
            fallback="",
        )

        description_html = ""
        raw_desc = result_data.get("company_description", "")
        if (
            raw_desc
            or result_data.get("business_summary")
            or result_data.get("industry")
            or result_data.get("sector")
        ):
            display_desc, full_desc = self.build_company_description(
                business_summary=raw_desc or result_data.get("business_summary"),
                industry=result_data.get("industry"),
                sector=result_data.get("sector"),
            )
            if display_desc:
                escaped_display = html.escape(display_desc, quote=True)
                escaped_full = html.escape(full_desc or display_desc, quote=True)
                description_html = f"<p class='stock-company-desc' title='{escaped_full}'>{escaped_display}</p>"

        ownership = result_data.get("ownership", {})
        ownership_html = ""
        if ownership and "institutional" in ownership:
            inst = ownership.get("institutional", "N/A")
            retail = ownership.get("retail", "N/A")
            insider = ownership.get("insider", "N/A")
            ownership_html = (
                "<div class='ownership-section' style='margin-bottom:10px;'>"
                f"<b>Ownership Breakdown:</b> Institutional: {inst} | Retail: {retail} | Insider: {insider}"
                "</div>"
            )

        return (
            f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
            "<div class='stock-card-header'>"
            "<div class='stock-header-identity'>"
            f"<div class='stock-name'>{company}<span class='stock-ticker-badge'>{ticker}</span></div>"
            "</div>"
            f"{header_price_html}"
            "</div>"
            f"{description_html}"
            f"{ownership_html}"
            "<div class='rec-section'>"
            "<div class='rec-section-title'>Time Horizon Recommendations</div>"
            f"{_row('Short-term (1 week)', recs.get('short_term', {}) or {})}"
            f"{_row('Medium-term (3 months)', recs.get('medium_term', {}) or {})}"
            f"{_row('Long-term (6-12 months)', recs.get('long_term', {}) or {})}"
            f"<div class='horizon-risk-note'>{RULES_DISCLAIMER}</div>"
            "</div>"
            "</div>"
        )

    def ensure_analysis_markup(self, result_data: Dict, ticker: str, analysis_html: str) -> str:
        """Regenerate analysis HTML if a partial renderer dropped required card markup."""
        if analysis_html and "badge-" in analysis_html and "rec-section-title" in analysis_html:
            return analysis_html

        try:
            class _AnalysisFallback:
                pass

            analysis = _AnalysisFallback()
            analysis.ticker = ticker
            analysis.company_name = result_data.get("company_name", ticker)
            analysis.company_description = result_data.get("company_description", "")
            analysis.quote = {
                "data": {
                    "price": result_data.get("price"),
                    "currency": result_data.get("currency", "USD"),
                    "name": result_data.get("company_name", ticker),
                    "business_summary": result_data.get("business_summary"),
                    "industry": result_data.get("industry"),
                    "sector": result_data.get("sector"),
                }
            }
            analysis.recommendations = result_data.get("recommendations", {}) or {}
            analysis.news = result_data.get("news", {"news": []})
            analysis.price_history = result_data.get("price_history", {"dates": [], "prices": []})
            analysis.ownership = result_data.get("ownership", {}) or {}
            analysis.insiders = result_data.get("insiders", []) or []
            analysis.dividends = result_data.get("dividends", []) or []
            analysis.peers = result_data.get("peers", []) or []
            analysis.technical_report = result_data.get("technical_report")

            rendered = self.format_analysis_html(analysis)
            if rendered and "badge-" in rendered and "rec-section-title" in rendered:
                return rendered
        except Exception:
            pass

        fallback = self.build_analysis_fallback_html(result_data, ticker)
        if fallback and "stock-card" in fallback:
            return fallback
        return analysis_html
