"""
Formatting Service
HTML formatting utilities for stock analysis display
"""

import html
import json
import math
import os
import re
import time
import uuid
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
from src.tools.web_search import normalize_result_url


# Tooltip definitions
FUNDAMENTAL_TOOLTIPS = {
    "market_cap": "Company size measured as share price × shares outstanding; context for stability/risk.",
    "pe_ratio": "Price divided by last 12 months' earnings; lower often means cheaper relative to earnings.",
    "forward_pe": "Price divided by projected earnings; shows valuation based on expected profit.",
    "peg_ratio": "PE divided by earnings growth rate; adjusts valuation for growth (≈1 ≈ fair).",
    "price_to_book": "Price relative to book value per share; useful for asset-heavy businesses.",
    "revenue_growth": "Year-over-year top-line growth; indicates demand and expansion speed.",
    "earnings_growth": "Growth in net income; shows profit trend and scalability.",
    "profit_margins": "Net profit ÷ revenue; higher = more profit retained per sale.",
    "return_on_equity": "Net income ÷ shareholder equity; how well equity generates profit.",
    "debt_to_equity": "Total debt ÷ shareholders' equity; higher means more leverage risk.",
    "current_ratio": "Current assets ÷ current liabilities; measures short-term liquidity.",
    "dividend_yield": "Annual dividends ÷ share price; income return from holding the stock."
}

TECHNICAL_TOOLTIPS = {
    "current_price": "The most recent closing price; immediate market value reference.",
    "price_change": "Percent change from previous close; shows short-term movement.",
    "rsi": "Relative Strength Index (0–100); <30 often oversold (buy), >70 overbought (sell).",
    "macd": "MACD line (short EMA − long EMA); shows trend direction and momentum.",
    "macd_signal": "Smoothed MACD used for crossovers (trade signal line).",
    "macd_hist": "MACD − signal; rising positive histogram shows strengthening bullish momentum.",
    "adx": "Average Directional Index; measures trend strength (values > ~25 indicate a strong trend).",
    "bb_width": "Width of Bollinger Bands relative to MA; narrow = low volatility, wide = high volatility.",
    "atr": "Average True Range; average size of daily price moves (volatility measure).",
    "mfi": "Money Flow Index; volume-weighted momentum oscillator, extremes suggest overbought/oversold.",
    "sma_20": "20-period Simple Moving Average; price above suggests short-term uptrend.",
    "sma_50": "50-period Simple Moving Average; price above suggests medium-term uptrend.",
    "sma_20_cross_50": "True when SMA20 crossed above SMA50 on the latest bar."
}


RULES_DISCLAIMER = "Rule-based signals, not backtested and not personalized investment advice."

# Corporate and geographic abbreviations whose trailing period should not end a sentence
_NON_BREAKING_ABBREVS = {
    "inc.", "corp.", "co.", "ltd.", "llc.", "l.l.c.", "lp.", "l.p.",
    "plc.", "p.l.c.", "u.s.", "u.s.a.", "u.k.", "s.a.", "n.v.", "b.v.",
    "a.g.", "s.e.", "s.r.l.", "s.p.a.", "st.", "mt.", "dr.", "mr.",
    "mrs.", "ms.", "jr.", "sr.", "no.", "vs.", "etc.", "e.g.", "i.e.",
    "dept.", "est.", "fig.", "prof.", "gov.", "gen.", "sen.", "rep.",
}


class FormattingService:
    """Utilities for formatting analysis data as HTML"""

    @staticmethod
    def _clean_text(value: Any) -> str:
        """Collapse whitespace and return a clean string, or empty string if unusable."""
        if not isinstance(value, str):
            return ""
        return " ".join(value.split()).strip()

    @staticmethod
    def _extract_first_sentence(text: str) -> str:
        """Extract the first sentence without splitting on common corporate abbreviations."""
        for match in re.finditer(r'([.!?])(["\'\)\]]*)(?=\s+|$)', text):
            punct = match.group(1)
            end_pos = match.end()
            if end_pos == len(text):
                return text[:end_pos].strip()
            if punct == ".":
                token_start = match.start()
                while token_start > 0 and not text[token_start - 1].isspace():
                    token_start -= 1
                token = text[token_start : match.start() + 1].lstrip("(\"'[")
                token_lower = token.lower()
                if token_lower in _NON_BREAKING_ABBREVS:
                    continue
                if re.fullmatch(r'(?:[A-Za-z]\.){2,}', token):
                    continue
                if re.fullmatch(r'[A-Z]\.', token):
                    continue
            return text[:end_pos].strip()
        return text

    @staticmethod
    def _truncate_one_line(text: str, max_length: int) -> str:
        """Truncate text cleanly on a word boundary and append an ellipsis."""
        if max_length < 1:
            return ""
        if len(text) <= max_length:
            return text
        if max_length == 1:
            return "\u2026"

        limit = max_length - 1
        if text[limit].isspace():
            cut = text[:limit]
        elif " " in text[:limit]:
            cut = text[:limit].rsplit(" ", 1)[0]
        else:
            cut = text[:limit]

        cut = cut.rstrip(" ,;:-·")
        if not cut:
            cut = text[:limit].rstrip(" ,;:-·") or text[:limit]
        return f"{cut}\u2026"

    @staticmethod
    def build_company_description(
        business_summary: Any = None,
        industry: Any = None,
        sector: Any = None,
        max_length: int = 160,
    ) -> Tuple[str, str]:
        """Build a concise one-line company description and its full tooltip text.

        Returns:
            (display_text, full_text) tuple, or ("", "") when no profile data exists.
        """
        summary_text = FormattingService._clean_text(business_summary)
        if summary_text:
            first_sentence = FormattingService._extract_first_sentence(summary_text)
            full_text = first_sentence
            if len(first_sentence) > max_length:
                display_text = FormattingService._truncate_one_line(first_sentence, max_length)
            else:
                display_text = first_sentence
            return (display_text, full_text)

        industry_text = FormattingService._clean_text(industry)
        sector_text = FormattingService._clean_text(sector)
        parts: List[str] = []
        seen_lower = set()
        for item in (industry_text, sector_text):
            if item and item.lower() not in seen_lower:
                seen_lower.add(item.lower())
                parts.append(item)

        if not parts:
            return ("", "")

        fallback = " · ".join(parts)
        if len(fallback) > max_length:
            fallback = FormattingService._truncate_one_line(fallback, max_length)
        return (fallback, fallback)

    @staticmethod
    def _extract_profile_fields(analysis) -> Tuple[Any, Any, Any]:
        """Extract business_summary, industry, and sector from analysis quote/recommendations."""
        quote = getattr(analysis, 'quote', None)
        recommendations = getattr(analysis, 'recommendations', None)

        sources: List[Dict[str, Any]] = []
        if isinstance(quote, dict):
            qdata = quote.get('data')
            if isinstance(qdata, dict):
                sources.append(qdata)
            sources.append(quote)
        if isinstance(recommendations, dict):
            company_profile = recommendations.get('company_profile')
            if isinstance(company_profile, dict):
                sources.append(company_profile)
            fundamental = recommendations.get('fundamental')
            if isinstance(fundamental, dict):
                sources.append(fundamental)

        business_summary = None
        industry = None
        sector = None
        for src in sources:
            if not business_summary:
                business_summary = (
                    src.get('business_summary')
                    or src.get('longBusinessSummary')
                    or src.get('description')
                )
            if not industry:
                industry = src.get('industry')
            if not sector:
                sector = src.get('sector')
        return (business_summary, industry, sector)

    def _format_company_description(self, analysis) -> str:
        """Render the concise one-line company description paragraph, or empty string."""
        raw_desc = getattr(analysis, 'company_description', '')
        prof_summary, prof_industry, prof_sector = self._extract_profile_fields(analysis)

        display_text, full_text = ("", "")
        if self._clean_text(raw_desc):
            display_text, full_text = self.build_company_description(business_summary=raw_desc)
            if prof_summary or prof_industry or prof_sector:
                prof_display, prof_full = self.build_company_description(
                    business_summary=prof_summary,
                    industry=prof_industry,
                    sector=prof_sector,
                )
                if prof_display == display_text and len(prof_full) > len(full_text):
                    full_text = prof_full
        else:
            display_text, full_text = self.build_company_description(
                business_summary=prof_summary,
                industry=prof_industry,
                sector=prof_sector,
            )

        if not display_text:
            return ''

        clean_prof_summary = self._clean_text(prof_summary)
        clean_raw_desc = self._clean_text(raw_desc)
        expanded_text = clean_prof_summary or clean_raw_desc or full_text or display_text
        if len(full_text) > len(expanded_text):
            expanded_text = full_text

        escaped_display = html.escape(display_text, quote=True)
        escaped_title = html.escape(full_text or display_text, quote=True)
        escaped_expanded = html.escape(expanded_text, quote=True)

        has_more = (
            len(expanded_text) > len(display_text)
            or display_text.endswith('\u2026')
            or len(expanded_text) > 95
        )
        if not has_more:
            return f"<p class='stock-company-desc' title='{escaped_title}'>{escaped_display}</p>"

        return (
            "<div class='stock-company-desc-wrap'>"
            f"<p class='stock-company-desc' title='{escaped_title}'>{escaped_display}</p>"
            f"<p class='stock-company-desc stock-company-desc-full' hidden>{escaped_expanded}</p>"
            "<button type='button' class='company-desc-toggle' "
            "data-action='toggle-company-desc' aria-expanded='false'>More</button>"
            "</div>"
        )

    def _format_ownership(self, ownership: dict) -> str:
        # Always render an ownership section so the UI doesn't flicker
        # when data is intermittently unavailable. Use 'N/A' for missing
        # values to make flakiness visible but non-breaking.
        if not isinstance(ownership, dict):
            ownership = {}
        inst = ownership.get('institutional')
        retail = ownership.get('retail')
        insider = ownership.get('insider')
        return (
            "<div class='ownership-section'><b>Ownership Breakdown:</b> "
            f"Institutional: {inst if inst is not None else 'Ownership data unavailable'} | "
            f"Retail: {retail if retail is not None else 'Ownership data unavailable'} | "
            f"Insider: {insider if insider is not None else 'Ownership data unavailable'}"
            "</div>"
        )

    def _format_insider(self, insiders: list) -> str:
        if not insiders:
            return ''
        # All rows hidden by default; Show more reveals up to 10
        all_insiders = insiders[:10]

        def _rows(items):
            return ''.join(
                f"<tr><td>{i.get('insider_name','')}</td><td>{i.get('relationship','')}</td><td>{i.get('transaction_type','')}</td>"
                f"<td>{i.get('shares','')}</td><td>{i.get('date','')}</td><td>${float(i.get('price',0)):.2f}</td></tr>"
                for i in items
            )

        toggle_id = f"insider_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_insiders)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            f"Show more ▾"
            f"</button>"
        )

        header_html = (
            f"<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            f"<b>Recent Insider Transactions:</b>"
            f"{toggle_button}"
            f"</div>"
        )

        return (
            "<div class='insider-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            f"<table class='insider-table'><thead><tr><th>Name</th><th>Role</th><th>Type</th><th>Shares</th><th>Date</th><th>Price</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            f"</table>"
            f"</div>"
            "</div>"
        )

    def _format_dividends(self, dividends: list) -> str:
        if not dividends:
            return ''
        # All rows hidden by default; Show more reveals up to 10
        all_dividends = dividends[:10]

        def _rows(items):
            return ''.join(f"<tr><td>{d.get('date','')}</td><td>{d.get('amount','')}</td></tr>" for d in items)

        toggle_id = f"div_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_dividends)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            f"Show more ▾"
            f"</button>"
        )

        header_html = (
            f"<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            f"<b>Dividend History:</b>"
            f"{toggle_button}"
            f"</div>"
        )

        return (
            "<div class='dividend-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            f"<table class='dividend-table'><thead><tr><th>Date</th><th>Amount</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            f"</table>"
            f"</div>"
            "</div>"
        )

    def _format_peers(self, peers: list) -> str:
        if not peers:
            return ''
        # All peers hidden by default; "Show more" reveals up to 8
        all_peers = peers[:8]

        def _rows(items):
            return ''.join(
                f"<tr><td>{p.get('ticker','')}</td><td>{p.get('name','')}</td><td>{p.get('pe_ratio','')}</td><td>{p.get('market_cap','')}</td><td>{p.get('price','')}</td><td>{p.get('sector','')}</td></tr>"
                for p in items
            )

        toggle_id = f"peers_toggle_{int(time.time() * 1000)}"
        all_rows = _rows(all_peers)

        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            f"Show more ▾"
            f"</button>"
        )

        header_html = (
            f"<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            f"<b>Peer Comparison:</b>"
            f"{toggle_button}"
            f"</div>"
        )

        return (
            "<div class='peer-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.5rem;'>"
            f"<table class='peer-table'><thead><tr><th>Ticker</th><th>Name</th><th>P/E</th><th>Market Cap</th><th>Price</th><th>Sector</th></tr></thead>"
            f"<tbody>{all_rows}</tbody>"
            f"</table>"
            f"</div>"
            "</div>"
        )

    @staticmethod
    def _clean_reason_summary(summary: str, section: str) -> str:
        """Normalize generic fallback text so each section keeps its own meaning."""
        text = (summary or '').strip()
        if not text:
            return ''

        generic_technical = 'No strong technical signals detected.'
        generic_fundamental = 'No strong fundamental signals detected.'

        lowered = text.lower()
        if lowered == generic_technical.lower():
            if section == 'technical':
                return text
            return f'No strong {section} signals detected.'

        if lowered == generic_fundamental.lower():
            if section == 'fundamental':
                return text
            return f'No strong {section} signals detected.'

        if lowered == generic_fundamental.lower():
            if section == 'fundamental':
                return text
            return f'No strong {section} signals detected.'

        return text

    @staticmethod
    def _parse_summary_sections(summary_text: str) -> Dict[str, str]:
        """Parse 'Fundamental(s): ... | Technical: ... | Sentiment: ...' summary text.
        Accepts both Fundamental and Fundamentals prefixes and is case-insensitive."""
        parsed = {"fundamental": "", "technical": "", "sentiment": ""}
        text = (summary_text or "").strip()
        if not text:
            return parsed

        for part in text.split('|'):
            chunk = part.strip()
            if not chunk:
                continue
            m = re.match(r'^(fundamental(?:s)?|technical|sentiment)\s*:\s*(.+)$', chunk, flags=re.IGNORECASE)
            if not m:
                continue
            key = m.group(1).lower()
            value = m.group(2).strip()
            if key.startswith('fundamental'):
                parsed['fundamental'] = value
            elif key == 'technical':
                parsed['technical'] = value
            elif key == 'sentiment':
                parsed['sentiment'] = value

        return parsed

    @staticmethod
    def add_tooltips(text: str) -> str:
        """Add tooltip spans to technical terms"""
        all_keys = list(FUNDAMENTAL_TOOLTIPS.keys()) + list(TECHNICAL_TOOLTIPS.keys())
        all_keys.sort(key=len, reverse=True)

        def _wrap(match) -> str:
            key = match.group(1).lower()
            tooltip = FUNDAMENTAL_TOOLTIPS.get(key) or TECHNICAL_TOOLTIPS.get(key)
            # Keep the reader's capitalisation (MACD, RSI) rather than the lookup key's
            return f'<span title="{tooltip}">{match.group(1)}</span>'

        # One pass, so a term inside an inserted tooltip is never wrapped again
        pattern = '|'.join(re.escape(key) for key in all_keys)
        return re.sub(rf'\b({pattern})\b', _wrap, text, flags=re.IGNORECASE)

    @staticmethod
    def to_bullets(text: str) -> str:
        """Convert comma-separated text to HTML bullet list"""
        items = [item.strip() for item in text.split(',') if item.strip()]
        if not items:
            return ''

        bullets = ''.join(f'<li>{item}</li>' for item in items)
        return f'<ul>{bullets}</ul>'

    @staticmethod
    def _split_reason_items(text: str) -> List[str]:
        """Split reason text into bullet-friendly items using common separators."""
        raw = (text or '').strip()
        if not raw:
            return []
        pieces = re.split(r'\s*(?:,|;|\|)\s*', raw)
        return [p.strip() for p in pieces if p.strip()]

    @staticmethod
    def _horizon_section_order(term: str) -> List[str]:
        """Order sections by horizon importance to keep quick reasons concise."""
        t = (term or '').lower()
        if 'short-term' in t:
            return ['technical', 'sentiment', 'fundamental']
        if 'medium-term' in t:
            return ['fundamental', 'technical', 'sentiment']
        if 'long-term' in t:
            return ['fundamental', 'technical', 'sentiment']
        return ['fundamental', 'technical', 'sentiment']

    @staticmethod
    def heatmap(label: str) -> str:
        """Generate colored recommendation badge"""
        label = (label or 'N/A').upper()
        class_map = {
            'STRONG BUY': 'badge-strong-buy',
            'BUY':        'badge-buy',
            'HOLD':       'badge-hold',
            'SELL':       'badge-sell',
            'STRONG SELL': 'badge-sell',
        }
        icon_map = {
            'STRONG BUY': '▲▲',
            'BUY':        '▲',
            'HOLD':       '◆',
            'SELL':       '▼',
            'STRONG SELL': '▼▼',
        }
        css_class = class_map.get(label, 'badge-na')
        icon = icon_map.get(label, '—')
        return f'<span class="badge {css_class}">{icon} {label}</span>'

    def _build_horizon_reasons_html(
        self,
        term: str,
        *,
        bullets: str = '',
        fundamental_summary: str = None,
        technical_summary: str = None,
        sentiment_summary: str = None,
        empty_fallback: str = '',
    ) -> str:
        """Build the categorized bullet list HTML for a single recommendation horizon."""
        section_data = {
            'fundamental': (fundamental_summary or '').strip(),
            'technical': (technical_summary or '').strip(),
            'sentiment': (sentiment_summary or '').strip(),
        }

        section_item_limit = {
            'technical': 4,
            'fundamental': 3,
            'sentiment': 2,
        }

        preview_blocks: List[str] = []
        for key in self._horizon_section_order(term):
            text = section_data.get(key, '')
            if not text:
                continue
            title = key.capitalize()
            items = self._split_reason_items(text)
            if not items:
                continue
            trimmed_items = items[:section_item_limit.get(key, 3)]
            bullets_html = ''.join(f'<li>{self.add_tooltips(item)}</li>' for item in trimmed_items)
            preview_blocks.append(
                f'<div class="reason-preview reason-preview-{key}">'
                f'<span class="reason-preview-label">{title}</span>'
                f'<ul class="reason-preview-list">{bullets_html}</ul>'
                f'</div>'
            )

        if preview_blocks:
            return f'<div class="reasons-preview">{"".join(preview_blocks)}</div>'
        body_content = bullets if bullets else empty_fallback
        return f'<div class="reasons-body">{body_content}</div>'

    def expand_block(self, term: str, label: str, bar: str, bullets: str, idx: int,
                     fundamental_summary: str = None, technical_summary: str = None, sentiment_summary: str = None) -> str:
        """Create recommendation section with visible horizon reasons."""

        quick_html = self._build_horizon_reasons_html(
            term,
            bullets=bullets,
            fundamental_summary=fundamental_summary,
            technical_summary=technical_summary,
            sentiment_summary=sentiment_summary,
        )

        # Use a <details> element so the recommendation row is collapsed by default
        # Summary shows the term and the heatmap badge; expanding reveals the reason preview.
        summary_html = (
            f"<div style=\"display:flex;align-items:center;gap:10px;justify-content:space-between;width:100%\">"
            f"<div class=\"rec-label rec-label-collapsed\">{term}</div>"
            f"<div style=\"margin-left:8px;\">{bar}</div>"
            f"</div>"
        )

        return (
            f"<div class=\"rec-row\">"
            f"<details class=\"rec-row-details\">"
            f"<summary>{summary_html}</summary>"
            f"<div class=\"rec-details-body\">{quick_html}</div>"
            f"</details>"
            f"</div>"
        )

    def _format_detail_tabs(
        self,
        *,
        ownership: Any = None,
        insiders: Any = None,
        dividends: Any = None,
        peers: Any = None,
        news_result: Any = None,
        card_uid: Optional[str] = None,
    ) -> str:
        """Build a single horizontal detail tab bar with hidden tab panels."""
        uid = card_uid or uuid.uuid4().hex[:8]
        tabs: List[Tuple[str, str, str]] = []

        # 1. Ownership (always included with graceful fallback)
        own_dict = ownership if isinstance(ownership, dict) else {}

        def _fmt_own(val: Any) -> str:
            if val is None or val == '':
                return 'Ownership data unavailable'
            return html.escape(str(val))

        ownership_panel = (
            "<div class='ownership-section'><b>Ownership Breakdown:</b> "
            f"Institutional: {_fmt_own(own_dict.get('institutional'))} | "
            f"Retail: {_fmt_own(own_dict.get('retail'))} | "
            f"Insider: {_fmt_own(own_dict.get('insider'))}"
            "</div>"
        )
        tabs.append(("ownership", "Ownership", ownership_panel))

        # 2. Insiders (only when non-empty)
        if isinstance(insiders, list) and insiders:
            all_insiders = [i for i in insiders[:10] if isinstance(i, dict)]
            if all_insiders:
                def _fmt_insider_price(val: Any) -> str:
                    try:
                        num = float(val)
                        return f"${num:.2f}" if math.isfinite(num) else html.escape(str(val))
                    except (TypeError, ValueError):
                        return html.escape(str(val or ''))

                insider_rows = ''.join(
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

        # 3. Dividends (only when non-empty)
        if isinstance(dividends, list) and dividends:
            all_dividends = [d for d in dividends[:10] if isinstance(d, dict)]
            if all_dividends:
                dividend_rows = ''.join(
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

        # 4. Peers (only when non-empty)
        if isinstance(peers, list) and peers:
            all_peers = [p for p in peers[:8] if isinstance(p, dict)]
            if all_peers:
                peer_rows = ''.join(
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

        # 5. News (only when valid articles exist)
        articles = []
        if isinstance(news_result, dict):
            articles = news_result.get('news') or []
        elif isinstance(news_result, list):
            articles = news_result
        valid_articles = [
            item for item in articles
            if isinstance(item, dict) and item.get('headline') and item.get('url')
        ]
        top_articles = valid_articles[:10]
        if top_articles:
            news_cards = ''.join(
                f'<a href="{html.escape(normalize_result_url(str(item["url"])), quote=True)}" target="_blank" rel="noopener" class="news-card">'
                f'<div class="news-card-headline">{html.escape(str(item["headline"]))}</div>'
                f'<div class="news-card-meta">View article \u2192</div>'
                f'</a>'
                for item in top_articles
            )
            news_panel = f"<div class='news-full-content'>{news_cards}</div>"
            tabs.append(
                ("news", f'News <span class="tab-count">{len(top_articles)}</span>', news_panel)
            )

        tab_buttons = ''.join(
            f'<button type="button" class="detail-tab-btn" role="tab" '
            f'id="tab_{uid}_{key}" aria-selected="false" '
            f'aria-controls="panel_{uid}_{key}" data-tab-target="panel_{uid}_{key}">'
            f'{label_html}</button>'
            for key, label_html, _ in tabs
        )
        tab_panels = ''.join(
            f'<div id="panel_{uid}_{key}" class="detail-panel" role="tabpanel" '
            f'aria-labelledby="tab_{uid}_{key}" hidden>{panel_html}</div>'
            for key, _, panel_html in tabs
        )

        return (
            '<div class="detail-tabs-section">'
            '<div class="detail-tab-row" role="tablist" aria-label="Stock details" data-tab-group="details">'
            f'{tab_buttons}'
            '</div>'
            '<div class="detail-panels" data-panel-group="details">'
            f'{tab_panels}'
            '</div>'
            '</div>'
        )

    def format_analysis_html(self, analysis) -> str:
        """
        Format complete analysis as HTML
        
        Args:
            analysis: StockAnalysis dataclass object
            
        Returns:
            HTML string for chat rendering
        """
        card_uid = uuid.uuid4().hex[:8]
        ticker = getattr(analysis, 'ticker', '') or 'N/A'
        company_name = getattr(analysis, 'company_name', '') or ticker
        quote = getattr(analysis, 'quote', {}) or {}
        recommendations = getattr(analysis, 'recommendations', {}) or {}
        news_result = getattr(analysis, 'news', {}) or {}
        price_history = getattr(analysis, 'price_history', {}) or {}
        ownership = getattr(analysis, 'ownership', {}) or {}
        insiders = getattr(analysis, 'insiders', []) or []
        dividends = getattr(analysis, 'dividends', []) or []
        peers = getattr(analysis, 'peers', []) or []

        display_name = self._safe_call(
            self._get_display_name,
            company_name,
            quote,
            fallback=company_name,
        )

        logo_html = ''
        if ticker != 'N/A':
            logo_html = self._safe_call(self._format_logo, ticker, fallback='')

        price_html = self._safe_call(self._format_price_line, quote, fallback='')
        description_html = self._safe_call(self._format_company_description, analysis, fallback='')
        price_chart_html = self._safe_call(
            self._format_price_chart,
            ticker,
            price_history,
            card_uid,
            fallback='',
        )
        recommendations_html, horizon_panels_html = self._safe_call(
            self._format_recommendations_parts,
            recommendations,
            card_uid,
            fallback=('', ''),
        )
        detail_tabs_html = self._safe_call(
            self._format_detail_tabs,
            ownership=ownership,
            insiders=insiders,
            dividends=dividends,
            peers=peers,
            news_result=news_result,
            card_uid=card_uid,
            fallback='',
        )

        # Layout: header -> description -> 2-col split (taller chart left | horizons right)
        # -> full-width horizon rationale panel -> horizontal detail tabs
        primary_label = (
            (recommendations.get('medium_term') or {}).get('label')
            or (recommendations.get('short_term') or {}).get('label')
            or (recommendations.get('long_term') or {}).get('label')
            or 'N/A'
        )

        split_class = 'analysis-main-split' if price_chart_html else 'analysis-main-split no-chart'

        return (
            f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
            f"<div class='stock-card-header'>"
            f"{logo_html}"
            f"<div>"
            f"<div class='stock-name'>{display_name}<span class='stock-ticker-badge'>{ticker}</span></div>"
            f"<div class='stock-price-line'>{price_html}</div>"
            f"</div>"
            f"<div style='margin-left:auto;display:flex;align-items:center;gap:8px;'>{self.heatmap(primary_label)}</div>"
            f"</div>"

            f"{description_html}"
            f"<div class='{split_class}'>"
            f"{price_chart_html}"
            f"<div class='rec-section-wrap'>{recommendations_html}</div>"
            f"</div>"
            f"{horizon_panels_html}"
            f"{detail_tabs_html}"
            f"</div>"
        )

    @staticmethod
    def _safe_call(fn, *args, fallback='', **kwargs):
        """Run formatter step defensively so one bad field doesn't drop the whole card."""
        try:
            return fn(*args, **kwargs)
        except Exception:
            return fallback
    
    def _format_logo(self, ticker: str) -> str:
        """Format company logo via the server-side proxy endpoint."""
        logo_url = f"/api/logo/{ticker}"
        return (
            f'<img src="{logo_url}" alt="{ticker}" class="stock-logo" '
            f'onerror="this.style.display=\'none\'"/>'
        )
    
    def _get_display_name(self, company_name: str, quote: Dict[str, Any]) -> str:
        """Get best display name from quote data"""
        try:
            qdata = quote.get('data', {}) if isinstance(quote, dict) else {}
            longname = qdata.get('name') or qdata.get('shortName') or qdata.get('longName')
            if longname and longname.strip():
                return longname
        except Exception:
            pass
        return company_name
    
    def _format_price_line(self, quote: Dict[str, Any]) -> str:
        """Format current price line with data freshness timestamp"""
        try:
            qdata = quote.get('data', {}) if isinstance(quote, dict) else {}
            price = qdata.get('price')
            currency = qdata.get('currency', '')

            if price is not None and price != 'N/A':
                try:
                    price_val = float(price)
                    price_text = f"${price_val:,.2f}"
                except Exception:
                    price_text = str(price)

                fetched_at = datetime.now().strftime('%b %d, %H:%M')
                return (
                    f"<span style='font-size:0.95em;color:#6b7280;'>"
                    f"{price_text} {currency}"
                    f"<span title='Data fetched at {fetched_at}' "
                    f"style='margin-left:6px;font-size:0.85em;color:#9ca3af;cursor:help;'>"
                    f"&#128337; {fetched_at}</span>"
                    f"</span>"
                )
        except Exception:
            pass

        return ''
    
    def _format_price_chart(
        self,
        ticker: str,
        price_history: Dict[str, Any],
        card_uid: Optional[str] = None,
    ) -> str:
        """Format expanded price chart section with embedded 1M JSON payload."""
        if not isinstance(price_history, dict):
            return ''

        dates = price_history.get('dates') or []
        prices_raw = price_history.get('prices') or []
        if not dates or not prices_raw:
            return ''

        valid_points = []
        for date, price in zip(dates, prices_raw):
            try:
                numeric_price = float(price)
            except (TypeError, ValueError):
                continue
            if math.isfinite(numeric_price):
                valid_points.append((date, numeric_price))

        if not valid_points:
            return ''

        uid = card_uid or uuid.uuid4().hex[:8]
        safe_ticker = re.sub(r'[^A-Za-z0-9_]', '_', str(ticker or 'stock'))
        escaped_ticker = html.escape(str(ticker or ''), quote=True)
        chart_id = f"chart_{safe_ticker}_{uid}"

        first_price = valid_points[0][1]
        last_price = valid_points[-1][1]
        overall_change = last_price - first_price
        overall_change_pct = (overall_change / first_price) * 100 if first_price else 0.0
        change_color = '#10b981' if overall_change >= 0 else '#ef4444'
        pct_sign = '+' if overall_change >= 0 else ''
        dollar_sign = '+' if overall_change >= 0 else '-'
        perf_class = 'positive' if overall_change >= 0 else 'negative'

        initial_json = json.dumps({
            "period": "1mo",
            "dates": [str(d) for d, _ in valid_points],
            "prices": [p for _, p in valid_points],
        })
        escaped_initial_json = html.escape(initial_json, quote=True)

        return (
            '<div class="chart-section">'
            f'<div class="perf-bar chart-header-bar {perf_class}">'
            f'<span class="chart-delta" id="delta_{chart_id}">'
            '<b class="chart-delta-period">1M:</b> '
            f'<span class="chart-delta-value" style="color:{change_color};font-weight:600;">'
            f'{pct_sign}{overall_change_pct:.2f}% ({dollar_sign}${abs(overall_change):.2f})'
            '</span>'
            '</span>'
            '<div class="period-control" role="group" aria-label="Chart timeframe">'
            f'<button type="button" class="period-btn" data-period="1d" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">1D</button>'
            f'<button type="button" class="period-btn" data-period="5d" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">5D</button>'
            f'<button type="button" class="period-btn active" data-period="1mo" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">1M</button>'
            f'<button type="button" class="period-btn" data-period="3mo" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">3M</button>'
            f'<button type="button" class="period-btn" data-period="6mo" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">6M</button>'
            f'<button type="button" class="period-btn" data-period="1y" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">1Y</button>'
            '</div>'
            f'<button type="button" class="toggle-chart-btn" data-action="toggle-chart" data-chart-id="{chart_id}" data-ticker="{escaped_ticker}" aria-expanded="true" aria-controls="{chart_id}">'
            f'<span id="btn_{chart_id}">Hide ▴</span>'
            '</button>'
            '</div>'
            f'<div id="{chart_id}" class="chart-container" data-auto-init="true" data-ticker="{escaped_ticker}" data-default-period="1mo" data-initial-chart="{escaped_initial_json}">'
            f'<canvas id="canvas_{chart_id}" class="chart-canvas"></canvas>'
            f'<div id="loading_{chart_id}" class="chart-loading" style="display:none;">Loading chart...</div>'
            '</div>'
            '</div>'
        )

    def _format_news(self, news_result: Dict[str, Any]) -> str:
        """Format news section"""
        articles = []
        if isinstance(news_result, dict):
            articles = news_result.get('news') or []
        elif isinstance(news_result, list):
            articles = news_result

        if not articles:
            return ''

        valid_articles = [
            item for item in articles
            if isinstance(item, dict) and item.get('headline') and item.get('url')
        ]
        if not valid_articles:
            return ''

        def _render_cards(items):
            return ''.join(
                f'<a href="{normalize_result_url(item["url"])}" target="_blank" rel="noopener" class="news-card">'
                f'<div class="news-card-headline">{item["headline"]}</div>'
                f'<div class="news-card-meta">View article \u2192</div>'
                f'</a>'
                for item in items
            )

        # Render news inside a collapsible section that matches other card blocks
        # Show up to 10 articles when expanded
        top_articles = valid_articles[:10]
        top_items_html = _render_cards(top_articles)

        toggle_id = f"news_toggle_{int(time.time() * 1000)}"

        # Button shows/hides the whole news content (keeps inline-js simple to avoid f-string braces)
        toggle_button = (
            f"<button type='button' class='section-toggle' id='btn_{toggle_id}' "
            f"onclick=\"var c=document.getElementById('{toggle_id}'); var b=document.getElementById('btn_{toggle_id}'); var show=c.style.display==='none'; c.style.display=show?'block':'none'; b.textContent=show?'Hide ▴':'Show more ▾';\">"
            f"Show more ▾"
            f"</button>"
        )

        header_html = (
            f"<div style='display:flex;align-items:center;justify-content:space-between;gap:12px;'>"
            f"<b>Recent News</b>"
            f"{toggle_button}"
            f"</div>"
        )

        return (
            f"<div class='news-section'>"
            f"{header_html}"
            f"<div id='{toggle_id}' style='display:none;margin-top:0.6rem;' class='news-full-content'>"
            f"{top_items_html}"
            f"</div>"
            f"</div>"
        )

    def _format_recommendations_parts(
        self,
        recommendations: Dict[str, Any],
        card_uid: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Build (recommendations_controls_html, horizon_panels_html) for split or stacked layout."""
        if not isinstance(recommendations, dict):
            return '', ''

        uid = card_uid or uuid.uuid4().hex[:8]
        short = recommendations.get('short_term') or {}
        medium = recommendations.get('medium_term') or {}
        long = recommendations.get('long_term') or {}

        # Parse short-term summary (technical + sentiment)
        short_summary = str(short.get('summary', '') or '')
        short_parts = self._parse_summary_sections(short_summary)
        short_tech = short_parts['technical']
        short_sentiment = short_parts['sentiment']
        if not any(short_parts.values()):
            short_tech = short_summary

        short_tech = self._clean_reason_summary(short_tech, 'technical')
        short_sentiment = self._clean_reason_summary(short_sentiment, 'sentiment')

        # Parse medium-term summary (fundamental + technical + sentiment)
        medium_summary = str(medium.get('summary', '') or '')
        medium_parts = self._parse_summary_sections(medium_summary)
        medium_fund = medium_parts['fundamental']
        medium_tech = medium_parts['technical']
        medium_sentiment = medium_parts['sentiment']

        if not (medium_fund or medium_tech or medium_sentiment) and medium_summary:
            medium_tech = medium_summary

        medium_fund = self._clean_reason_summary(medium_fund, 'fundamental')
        medium_tech = self._clean_reason_summary(medium_tech, 'technical')
        medium_sentiment = self._clean_reason_summary(medium_sentiment, 'sentiment')

        # Parse long-term summary (fundamental + technical + sentiment)
        long_summary = str(long.get('summary', '') or '')
        long_parts = self._parse_summary_sections(long_summary)
        long_fund = long_parts['fundamental']
        long_tech = long_parts['technical']
        long_sentiment = long_parts['sentiment']

        if not (long_fund or long_tech or long_sentiment) and long_summary:
            long_tech = long_summary

        long_fund = self._clean_reason_summary(long_fund, 'fundamental')
        long_tech = self._clean_reason_summary(long_tech, 'technical')
        long_sentiment = self._clean_reason_summary(long_sentiment, 'sentiment')

        horizons = [
            (
                'short',
                'Short-term (1 week)',
                'Short-term',
                '1W',
                short.get('label', 'N/A'),
                '',
                short_tech,
                short_sentiment,
            ),
            (
                'medium',
                'Medium-term (3 months)',
                'Medium-term',
                '3M',
                medium.get('label', 'N/A'),
                medium_fund,
                medium_tech,
                medium_sentiment,
            ),
            (
                'long',
                'Long-term (6-12 months)',
                'Long-term',
                '6-12M',
                long.get('label', 'N/A'),
                long_fund,
                long_tech,
                long_sentiment,
            ),
        ]

        buttons_html: List[str] = []
        panels_html: List[str] = []
        for key, term_full, term_short, window_short, label, fund_s, tech_s, sent_s in horizons:
            badge_html = self.heatmap(label)
            reasons_html = self._build_horizon_reasons_html(
                term_full,
                fundamental_summary=fund_s,
                technical_summary=tech_s,
                sentiment_summary=sent_s,
                empty_fallback='No detailed rationale available for this horizon.',
            )
            buttons_html.append(
                f'<button type="button" class="horizon-btn" role="tab" '
                f'id="tab_{uid}_{key}" aria-selected="false" '
                f'aria-controls="panel_{uid}_{key}" data-tab-target="panel_{uid}_{key}" '
                f'data-horizon="{key}">'
                '<span class="horizon-btn-top">'
                f'<span class="horizon-btn-term">{term_short}</span>'
                f'<span class="horizon-btn-window">{window_short}</span>'
                '</span>'
                '<span class="horizon-btn-bottom">'
                f'{badge_html}'
                '<span class="horizon-btn-chevron" aria-hidden="true">'
                '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">'
                '<polyline points="6 9 12 15 18 9"></polyline>'
                '</svg>'
                '</span>'
                '</span>'
                '</button>'
            )
            panels_html.append(
                f'<div id="panel_{uid}_{key}" class="horizon-panel" role="tabpanel" '
                f'aria-labelledby="tab_{uid}_{key}" hidden>{reasons_html}</div>'
            )

        disclaimer_popover = (
            f'<span class="horizon-disclaimer-wrap">'
            f'<button type="button" class="horizon-disclaimer-trigger" '
            f'data-action="toggle-disclaimer" aria-label="Signal disclaimer" '
            f'aria-expanded="false" aria-describedby="disc_{uid}">*</button>'
            f'<span id="disc_{uid}" class="horizon-disclaimer-popover" role="tooltip">'
            "Signals can change quickly after earnings releases, guidance updates, and macro shocks. "
            f"{RULES_DISCLAIMER}"
            f'</span>'
            f'</span>'
        )

        controls_html = (
            "<div class='rec-section'>"
            "<div class='rec-section-header'>"
            "<div class='rec-section-title'>Time Horizon Recommendations</div>"
            f"{disclaimer_popover}"
            "</div>"
            '<div class="horizon-btn-row" role="tablist" aria-label="Time horizon recommendations" data-tab-group="horizons">'
            f'{"".join(buttons_html)}'
            '</div>'
            "</div>"
        )
        panels_wrap = (
            '<div class="horizon-panels" data-panel-group="horizons">'
            f'{"".join(panels_html)}'
            '</div>'
        )
        return controls_html, panels_wrap

    def _format_recommendations(
        self,
        recommendations: Dict[str, Any],
        card_uid: Optional[str] = None,
    ) -> str:
        """Format recommendations as a 3-horizon rating strip with collapsible panels."""
        controls_html, panels_wrap = self._format_recommendations_parts(
            recommendations, card_uid=card_uid
        )
        if not controls_html:
            return ''
        return controls_html[:-len("</div>")] + panels_wrap + "</div>"

    @staticmethod
    def format_earnings_html(ticker: str, data: Dict) -> str:
        """Format earnings data as HTML table"""
        html = f"<b>Earnings for {ticker}:</b><br>"
        
        # Next earnings
        next_earnings = data.get('next_earnings')
        if next_earnings:
            html += "<b>Next Earnings Event:</b><ul>"
            for k, v in next_earnings.items():
                html += f"<li><b>{k}:</b> {v}</li>"
            html += "</ul>"
        
        # Earnings history
        earnings_history = data.get('earnings_history', [])
        if earnings_history:
            columns = list(earnings_history[0].keys())
            date_col = 'date' if 'date' in columns else columns[0]
            
            html += "<b>Recent Earnings History:</b>"
            html += '<table border="1" style="border-collapse:collapse;margin-top:10px;"><thead><tr>'
            for col in columns:
                html += f"<th style='padding:8px;background:#f3f4f6;'>{col}</th>"
            html += "</tr></thead><tbody>"
            
            for record in earnings_history[:5]:
                html += "<tr>"
                for col in columns:
                    html += f"<td style='padding:8px;'>{record.get(col, '')}</td>"
                html += "</tr>"
            
            html += "</tbody></table>"
        
        return html

    @staticmethod
    def format_comparison_price(quote: Any) -> str:
        """Format price text for comparison table, handling multiple quote shapes."""
        if not isinstance(quote, dict):
            return 'N/A'

        qdata = quote.get('data') if isinstance(quote.get('data'), dict) else quote
        if not isinstance(qdata, dict):
            return 'N/A'

        raw_price = qdata.get('price')
        if raw_price is None:
            raw_price = qdata.get('currentPrice')

        currency = qdata.get('currency', '')
        try:
            price_val = float(raw_price)
            if currency:
                return f"${price_val:,.2f} {currency}"
            return f"${price_val:,.2f}"
        except Exception:
            return str(raw_price) if raw_price not in (None, '') else 'N/A'

    def format_stock_comparison(self, analyses: List[Any]) -> str:
        """Build a side-by-side stock comparison HTML block."""
        cards = []
        rows = []

        for analysis in analyses[:2]:
            card_html = self.format_analysis_html(analysis)
            cards.append(f"<div class='comparison-card'>{card_html}</div>")

            recs = getattr(analysis, 'recommendations', {}) or {}
            short = recs.get('short_term', {}) or {}
            medium = recs.get('medium_term', {}) or {}
            long_ = recs.get('long_term', {}) or {}
            price_text = self.format_comparison_price(getattr(analysis, 'quote', None))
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
                f"<div class='rec-row'>"
                f"<div>"
                f"<div class='rec-label'>{title}</div>"
                f"<div class='stock-price-line'>{summary}</div>"
                f"</div>"
                f"{_badge(label)}"
                f"</div>"
            )

        price_text = "N/A"
        if isinstance(price, (int, float)):
            price_text = f"${price:,.2f} {currency}"

        description_html = ""
        raw_desc = result_data.get("company_description", "")
        if raw_desc or result_data.get("business_summary") or result_data.get("industry") or result_data.get("sector"):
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
        if ownership and 'institutional' in ownership:
            inst = ownership.get('institutional', 'N/A')
            retail = ownership.get('retail', 'N/A')
            insider = ownership.get('insider', 'N/A')
            ownership_html = f"<div class='ownership-section' style='margin-bottom:10px;'><b>Ownership Breakdown:</b> Institutional: {inst} | Retail: {retail} | Insider: {insider}</div>"

        return (
            f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
            f"<div class='stock-card-header'>"
            f"<div>"
            f"<div class='stock-name'>{company}<span class='stock-ticker-badge'>{ticker}</span></div>"
            f"<div class='stock-price-line'>{price_text}</div>"
            f"</div>"
            f"</div>"
            f"{description_html}"
            f"{ownership_html}"
            f"<div class='rec-section'>"
            f"<div class='rec-section-title'>Time Horizon Recommendations</div>"
            f"{_row('Short-term (1 week)', recs.get('short_term', {}) or {})}"
            f"{_row('Medium-term (3 months)', recs.get('medium_term', {}) or {})}"
            f"{_row('Long-term (6-12 months)', recs.get('long_term', {}) or {})}"
            f"<div class='horizon-risk-note'>{RULES_DISCLAIMER}</div>"
            f"</div>"
            f"</div>"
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

            rendered = self.format_analysis_html(analysis)
            if rendered and "badge-" in rendered and "rec-section-title" in rendered:
                return rendered
        except Exception:
            pass

        fallback = self.build_analysis_fallback_html(result_data, ticker)
        if fallback and "stock-card" in fallback:
            return fallback
        return analysis_html

    @staticmethod
    def append_citations_html(reply: str, citations: List[Dict[str, str]]) -> str:
        """Append unique clickable citations to the reply if available."""
        if not citations:
            return reply

        seen = set()
        unique: List[Dict[str, str]] = []
        for item in citations:
            url = normalize_result_url((item.get("url") or "").strip())
            if not url or url in seen:
                continue
            seen.add(url)
            title = (item.get('title') or item.get('headline') or url)
            unique.append({"url": url, "title": title})

        if not unique:
            return reply

        parts = ['<div class="citations"><b>Sources:</b><ul>']
        for u in unique:
            parts.append(f'<li><a href="{u["url"]}" target="_blank" rel="noopener">{u["title"]}</a></li>')
        parts.append('</ul></div>')

        return reply + ''.join(parts)
