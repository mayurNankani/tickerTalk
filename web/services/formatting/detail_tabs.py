"""Detail tabs, ownership/insiders/dividends/peers/news sections, and earnings table mixin."""

from __future__ import annotations

import html
import math
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from src.tools.web_search import normalize_result_url


class FormattingDetailTabsMixin:
    """Render collapsible stock detail tabs, standalone legacy sections, and earnings HTML."""

    def _format_ownership(self, ownership: dict) -> str:
        if not isinstance(ownership, dict):
            ownership = {}
        inst = ownership.get("institutional")
        retail = ownership.get("retail")
        insider = ownership.get("insider")
        return (
            "<div class='ownership-section'><b>Ownership Breakdown:</b> "
            f"Institutional: {inst if inst is not None else 'Ownership data unavailable'} | "
            f"Retail: {retail if retail is not None else 'Ownership data unavailable'} | "
            f"Insider: {insider if insider is not None else 'Ownership data unavailable'}"
            "</div>"
        )

    def _format_insider(self, insiders: list) -> str:
        if not insiders:
            return ""
        all_insiders = insiders[:10]

        def _rows(items):
            return "".join(
                f"<tr><td>{i.get('insider_name','')}</td><td>{i.get('relationship','')}</td><td>{i.get('transaction_type','')}</td>"
                f"<td>{i.get('shares','')}</td><td>{i.get('date','')}</td><td>${float(i.get('price',0)):.2f}</td></tr>"
                for i in items
            )

        toggle_id = f"insider_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_insiders)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            "Show more ▾"
            "</button>"
        )

        header_html = (
            "<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            "<b>Recent Insider Transactions:</b>"
            f"{toggle_button}"
            "</div>"
        )

        return (
            "<div class='insider-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            "<table class='insider-table'><thead><tr><th>Name</th><th>Role</th><th>Type</th><th>Shares</th><th>Date</th><th>Price</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            "</table>"
            "</div>"
            "</div>"
        )

    def _format_dividends(self, dividends: list) -> str:
        if not dividends:
            return ""
        all_dividends = dividends[:10]

        def _rows(items):
            return "".join(
                f"<tr><td>{d.get('date','')}</td><td>{d.get('amount','')}</td></tr>"
                for d in items
            )

        toggle_id = f"div_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_dividends)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            "Show more ▾"
            "</button>"
        )

        header_html = (
            "<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            "<b>Dividend History:</b>"
            f"{toggle_button}"
            "</div>"
        )

        return (
            "<div class='dividend-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            "<table class='dividend-table'><thead><tr><th>Date</th><th>Amount</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            "</table>"
            "</div>"
            "</div>"
        )

    def _format_peers(self, peers: list) -> str:
        if not peers:
            return ""
        all_peers = peers[:8]

        def _rows(items):
            return "".join(
                f"<tr><td>{p.get('ticker','')}</td><td>{p.get('name','')}</td><td>{p.get('pe_ratio','')}</td><td>{p.get('market_cap','')}</td><td>{p.get('price','')}</td><td>{p.get('sector','')}</td></tr>"
                for p in items
            )

        toggle_id = f"peers_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_peers)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            "Show more ▾"
            "</button>"
        )

        header_html = (
            "<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            "<b>Peer Comparison:</b>"
            f"{toggle_button}"
            "</div>"
        )

        return (
            "<div class='peer-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            "<table class='peer-table'><thead><tr><th>Ticker</th><th>Name</th><th>P/E</th><th>Market Cap</th><th>Price</th><th>Sector</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            "</table>"
            "</div>"
            "</div>"
        )

    def _format_news(self, news_result: Dict[str, Any]) -> str:
        """Format news section."""
        articles = []
        if isinstance(news_result, dict):
            articles = news_result.get("news") or []
        elif isinstance(news_result, list):
            articles = news_result

        if not articles:
            return ""

        valid_articles = [
            item for item in articles
            if isinstance(item, dict) and item.get("headline") and item.get("url")
        ]
        if not valid_articles:
            return ""

        def _render_cards(items):
            return "".join(
                f'<a href="{normalize_result_url(item["url"])}" target="_blank" rel="noopener" class="news-card">'
                f'<div class="news-card-headline">{item["headline"]}</div>'
                f'<div class="news-card-meta">View article \u2192</div>'
                "</a>"
                for item in items
            )

        top_articles = valid_articles[:10]
        top_items_html = _render_cards(top_articles)

        toggle_id = f"news_toggle_{int(time.time() * 1000)}"

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            "Show more ▾"
            "</button>"
        )

        header_html = (
            "<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            "<b>Recent News</b>"
            f"{toggle_button}"
            "</div>"
        )

        return (
            "<div class='news-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.6rem;' class='news-full-content'>"
            f"{top_items_html}"
            "</div>"
            "</div>"
        )

    def _format_detail_tabs(
        self,
        *,
        ownership: Any = None,
        insiders: Any = None,
        dividends: Any = None,
        peers: Any = None,
        news_result: Any = None,
        technical_report: Any = None,
        fundamental_report: Any = None,
        card_uid: Optional[str] = None,
    ) -> str:
        """Build a single horizontal detail tab bar with hidden tab panels."""
        uid = card_uid or uuid.uuid4().hex[:8]
        tabs: List[Tuple[str, str, str]] = []

        if isinstance(fundamental_report, dict) and fundamental_report.get("has_data"):
            fund_panel = self._format_fundamental_detail_panel(fundamental_report)
            if fund_panel:
                tabs.append(("fundamentals", "Fundamentals", fund_panel))

        if isinstance(technical_report, dict) and technical_report.get("has_data"):
            tech_panel = self._format_technical_detail_panel(technical_report)
            tabs.append(("technical", "Technical", tech_panel))

        own_dict = ownership if isinstance(ownership, dict) else {}

        def _fmt_own(val: Any) -> str:
            if val is None or val == "":
                return "Ownership data unavailable"
            return html.escape(str(val))

        ownership_panel = (
            "<div class='ownership-section'><b>Ownership Breakdown:</b> "
            f"Institutional: {_fmt_own(own_dict.get('institutional'))} | "
            f"Retail: {_fmt_own(own_dict.get('retail'))} | "
            f"Insider: {_fmt_own(own_dict.get('insider'))}"
            "</div>"
        )
        tabs.append(("ownership", "Ownership", ownership_panel))

        if isinstance(insiders, list) and insiders:
            all_insiders = [i for i in insiders[:10] if isinstance(i, dict)]
            if all_insiders:
                def _fmt_insider_price(val: Any) -> str:
                    try:
                        num = float(val)
                        return f"${num:.2f}" if math.isfinite(num) else html.escape(str(val))
                    except (TypeError, ValueError):
                        return html.escape(str(val or ""))

                insider_rows = "".join(
                    "<tr>"
                    f"<td>{html.escape(str(i.get('insider_name', '') or ''))}</td>"
                    f"<td>{html.escape(str(i.get('relationship', '') or ''))}</td>"
                    f"<td>{html.escape(str(i.get('transaction_type', '') or ''))}</td>"
                    f"<td>{html.escape(str(i.get('shares', '') if i.get('shares') is not None else ''))}</td>"
                    f"<td>{html.escape(str(i.get('date', '') or ''))}</td>"
                    f"<td>{_fmt_insider_price(i.get('price', 0))}</td>"
                    "</tr>"
                    for i in all_insiders
                )
                insider_panel = (
                    "<div class='detail-table-wrap'>"
                    "<table class='insider-table'>"
                    "<thead><tr><th>Name</th><th>Role</th><th>Type</th><th>Shares</th><th>Date</th><th>Price</th></tr></thead>"
                    f"<tbody>{insider_rows}</tbody>"
                    "</table>"
                    "</div>"
                )
                tabs.append(
                    ("insiders", f'Insiders <span class="tab-count">{len(all_insiders)}</span>', insider_panel)
                )

        if isinstance(dividends, list) and dividends:
            all_dividends = [d for d in dividends[:10] if isinstance(d, dict)]
            if all_dividends:
                dividend_rows = "".join(
                    "<tr>"
                    f"<td>{html.escape(str(d.get('date', '') or ''))}</td>"
                    f"<td>{html.escape(str(d.get('amount', '') if d.get('amount') is not None else ''))}</td>"
                    "</tr>"
                    for d in all_dividends
                )
                dividend_panel = (
                    "<div class='detail-table-wrap'>"
                    "<table class='dividend-table'>"
                    "<thead><tr><th>Date</th><th>Amount</th></tr></thead>"
                    f"<tbody>{dividend_rows}</tbody>"
                    "</table>"
                    "</div>"
                )
                tabs.append(
                    ("dividends", f'Dividends <span class="tab-count">{len(all_dividends)}</span>', dividend_panel)
                )

        if isinstance(peers, list) and peers:
            all_peers = [p for p in peers[:8] if isinstance(p, dict)]
            if all_peers:
                peer_rows = "".join(
                    "<tr>"
                    f"<td>{html.escape(str(p.get('ticker', '') or ''))}</td>"
                    f"<td>{html.escape(str(p.get('name', '') or ''))}</td>"
                    f"<td>{html.escape(str(p.get('pe_ratio', '') if p.get('pe_ratio') is not None else ''))}</td>"
                    f"<td>{html.escape(str(p.get('market_cap', '') if p.get('market_cap') is not None else ''))}</td>"
                    f"<td>{html.escape(str(p.get('price', '') if p.get('price') is not None else ''))}</td>"
                    f"<td>{html.escape(str(p.get('sector', '') or ''))}</td>"
                    "</tr>"
                    for p in all_peers
                )
                peer_panel = (
                    "<div class='detail-table-wrap'>"
                    "<table class='peer-table'>"
                    "<thead><tr><th>Ticker</th><th>Name</th><th>P/E</th><th>Market Cap</th><th>Price</th><th>Sector</th></tr></thead>"
                    f"<tbody>{peer_rows}</tbody>"
                    "</table>"
                    "</div>"
                )
                tabs.append(
                    ("peers", f'Peers <span class="tab-count">{len(all_peers)}</span>', peer_panel)
                )

        articles = []
        if isinstance(news_result, dict):
            articles = news_result.get("news") or []
        elif isinstance(news_result, list):
            articles = news_result
        valid_articles = [
            item for item in articles
            if isinstance(item, dict) and item.get("headline") and item.get("url")
        ]
        top_articles = valid_articles[:10]
        if top_articles:
            news_cards = "".join(
                f'<a href="{html.escape(normalize_result_url(str(item["url"])), quote=True)}" target="_blank" rel="noopener" class="news-card">'
                f'<div class="news-card-headline">{html.escape(str(item["headline"]))}</div>'
                f'<div class="news-card-meta">View article \u2192</div>'
                "</a>"
                for item in top_articles
            )
            news_panel = f"<div class='news-full-content'>{news_cards}</div>"
            tabs.append(
                ("news", f'News <span class="tab-count">{len(top_articles)}</span>', news_panel)
            )

        tab_buttons = "".join(
            f'<button type="button" class="detail-tab-btn" role="tab" '
            f'id="tab_{uid}_{key}" aria-selected="false" '
            f'aria-controls="panel_{uid}_{key}" data-tab-target="panel_{uid}_{key}">'
            f"{label_html}</button>"
            for key, label_html, _ in tabs
        )
        tab_panels = "".join(
            f'<div id="panel_{uid}_{key}" class="detail-panel" role="tabpanel" '
            f'aria-labelledby="tab_{uid}_{key}" hidden>{panel_html}</div>'
            for key, _, panel_html in tabs
        )

        return (
            '<div class="detail-tabs-section">'
            '<div class="detail-tab-row" role="tablist" aria-label="Stock details" data-tab-group="details">'
            f"{tab_buttons}"
            "</div>"
            '<div class="detail-panels" data-panel-group="details">'
            f"{tab_panels}"
            "</div>"
            "</div>"
        )

    @staticmethod
    def format_earnings_html(ticker: str, data: Dict) -> str:
        """Format earnings data as HTML table."""
        out = f"<b>Earnings for {ticker}:</b><br>"

        next_earnings = data.get("next_earnings")
        if next_earnings:
            out += "<b>Next Earnings Event:</b><ul>"
            for k, v in next_earnings.items():
                out += f"<li><b>{k}:</b> {v}</li>"
            out += "</ul>"

        earnings_history = data.get("earnings_history", [])
        if earnings_history:
            columns = list(earnings_history[0].keys())
            out += "<b>Recent Earnings History:</b>"
            out += '<table border="1" style="border-collapse:collapse;margin-top:10px;"><thead><tr>'
            for col in columns:
                out += f"<th style='padding:8px;background:#f3f4f6;'>{col}</th>"
            out += "</tr></thead><tbody>"

            for record in earnings_history[:5]:
                out += "<tr>"
                for col in columns:
                    out += f"<td style='padding:8px;'>{record.get(col, '')}</td>"
                out += "</tr>"

            out += "</tbody></table>"

        return out
