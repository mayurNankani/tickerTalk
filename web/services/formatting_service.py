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
TECHNICAL_LEVELS_DISCLAIMER = (
    "Technical levels are historical price references for educational analysis, "
    "not personalized trade advice."
)
MARKET_PULSE_DISCLAIMER = "Educational market regime overview — not personalized investment advice."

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

    @staticmethod
    def _as_finite_float(value: Any) -> Optional[float]:
        """Convert value to a finite float, rejecting booleans and non-finite numbers."""
        if isinstance(value, bool) or value is None:
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None

    @classmethod
    def _fmt_price_value(cls, value: Any) -> str:
        """Format a numeric price as $X,XXX.XX or em-dash when unavailable."""
        num = cls._as_finite_float(value)
        if num is None:
            return "\u2014"
        return f"${num:,.2f}"

    @classmethod
    def _fmt_signed_pct(cls, value: Any, decimals: int = 1) -> str:
        """Format a percentage-point float with explicit +/- sign."""
        num = cls._as_finite_float(value)
        if num is None:
            return "\u2014"
        sign = "+" if num > 0 else ""
        return f"{sign}{num:.{decimals}f}%"

    @classmethod
    def _fmt_atr_distance(cls, value: Any) -> str:
        """Format signed or absolute ATR distance cleanly (e.g. '1.4 ATR')."""
        num = cls._as_finite_float(value)
        if num is None:
            return ""
        return f"{abs(num):.1f} ATR"

    @staticmethod
    def _extract_technical_report(analysis: Any) -> Optional[Dict[str, Any]]:
        """Extract the structured technical_report dict when has_data is truthy."""
        report = getattr(analysis, 'technical_report', None)
        if not isinstance(report, dict):
            recs = getattr(analysis, 'recommendations', None)
            if isinstance(recs, dict):
                cand = recs.get('technical_report')
                if isinstance(cand, dict):
                    report = cand
        if not isinstance(report, dict) or not report.get('has_data'):
            return None
        return report

    @classmethod
    def _extract_chart_levels(cls, technical_report: Any) -> Dict[str, float]:
        """Build numeric chart overlay levels dict (only positive finite floats)."""
        if not isinstance(technical_report, dict) or not technical_report.get('has_data'):
            return {}
        levels = technical_report.get('levels')
        if not isinstance(levels, dict):
            return {}

        out: Dict[str, float] = {}

        def _put(key: str, raw_val: Any) -> None:
            num = cls._as_finite_float(raw_val)
            if num is not None and num > 0:
                out[key] = round(num, 4)

        supports = levels.get('supports')
        if isinstance(supports, list) and supports and isinstance(supports[0], dict):
            _put('support', supports[0].get('price'))

        resistances = levels.get('resistances')
        if isinstance(resistances, list) and resistances and isinstance(resistances[0], dict):
            _put('resistance', resistances[0].get('price'))

        inv = levels.get('invalidation_level')
        if isinstance(inv, dict):
            _put('invalidation', inv.get('price'))

        mas = levels.get('moving_averages')
        if isinstance(mas, dict):
            sma50 = mas.get('SMA50')
            if isinstance(sma50, dict):
                _put('sma50', sma50.get('value'))
            sma200 = mas.get('SMA200')
            if isinstance(sma200, dict):
                _put('sma200', sma200.get('value'))

        return out

    @classmethod
    def _format_rs_pill(cls, rs_obj: Any, fallback_benchmark: str = "") -> str:
        """Render a single compact relative-strength pill (e.g. 'vs SPY +4.2% (3M)')."""
        if not isinstance(rs_obj, dict):
            return ""
        benchmark = cls._clean_text(rs_obj.get('benchmark')) or cls._clean_text(fallback_benchmark)
        if not benchmark:
            return ""

        val = None
        window = ""
        for field_name, label in (('rs_3m', '3M'), ('rs_1m', '1M'), ('rs_6m', '6M')):
            cand = cls._as_finite_float(rs_obj.get(field_name))
            if cand is not None:
                val = cand
                window = label
                break
        if val is None:
            return ""

        if val > 0.05:
            tone = "rs-pos"
        elif val < -0.05:
            tone = "rs-neg"
        else:
            tone = "rs-flat"

        escaped_bench = html.escape(benchmark, quote=True)
        signed = cls._fmt_signed_pct(val, decimals=1)
        tooltip = html.escape(f"Excess return vs {benchmark} over {window}", quote=True)
        return (
            f'<span class="tech-rs-pill {tone}" title="{tooltip}">'
            f'vs {escaped_bench} {signed} ({window})'
            f'</span>'
        )

    def _format_technical_setup(
        self,
        technical_report: Optional[Dict[str, Any]],
        card_uid: Optional[str] = None,
    ) -> str:
        """Render the scannable Technical Setup strip with regime, RS, takeaway, 4 levels, and risk flags."""
        if not isinstance(technical_report, dict) or not technical_report.get('has_data'):
            return ''

        regime = technical_report.get('regime') if isinstance(technical_report.get('regime'), dict) else {}
        levels = technical_report.get('levels') if isinstance(technical_report.get('levels'), dict) else {}
        indicators = technical_report.get('indicators') if isinstance(technical_report.get('indicators'), dict) else {}

        trend_regime = self._clean_text(regime.get('trend_regime')).lower()
        regime_class_map = {
            'uptrend': 'regime-uptrend',
            'downtrend': 'regime-downtrend',
            'range': 'regime-range',
            'transition': 'regime-transition',
        }
        regime_cls = regime_class_map.get(trend_regime, 'regime-transition')
        setup_label = self._clean_text(technical_report.get('setup_label')) or (
            trend_regime.capitalize() if trend_regime else 'Technical Setup'
        )
        escaped_setup = html.escape(setup_label, quote=True)

        # Relative strength pills (vs SPY and optional sector ETF)
        rs_pills: List[str] = []
        spy_pill = self._format_rs_pill(indicators.get('rs_spy'), 'SPY')
        if spy_pill:
            rs_pills.append(spy_pill)
        sector_etf = self._clean_text(indicators.get('sector_etf'))
        sector_pill = self._format_rs_pill(indicators.get('rs_sector'), sector_etf)
        if sector_pill:
            rs_pills.append(sector_pill)
        rs_html = f'<div class="tech-rs-pills">{"".join(rs_pills)}</div>' if rs_pills else ''

        # Plain-English takeaway
        takeaway = self._clean_text(technical_report.get('takeaway'))
        takeaway_html = (
            f'<p class="tech-takeaway">{html.escape(takeaway, quote=True)}</p>'
            if takeaway
            else ''
        )

        # Helper to format support / resistance / invalidation tile subtext
        def _level_subtext(level_dict: Optional[Dict[str, Any]], empty_text: str) -> Tuple[str, str, str]:
            if not isinstance(level_dict, dict):
                return ("\u2014", empty_text, "")
            price_str = self._fmt_price_value(level_dict.get('price'))
            dist_pct = self._as_finite_float(level_dict.get('distance_pct'))
            dist_atr = self._as_finite_float(level_dict.get('distance_atr'))
            parts: List[str] = []
            if dist_pct is not None:
                parts.append(self._fmt_signed_pct(dist_pct, decimals=1))
            if dist_atr is not None:
                parts.append(self._fmt_atr_distance(dist_atr))
            sub = " \u00b7 ".join(parts) if parts else empty_text
            raw_title = self._clean_text(level_dict.get('label'))
            return (price_str, sub, raw_title)

        supports = levels.get('supports') if isinstance(levels.get('supports'), list) else []
        resistances = levels.get('resistances') if isinstance(levels.get('resistances'), list) else []
        nearest_sup = supports[0] if supports and isinstance(supports[0], dict) else None
        nearest_res = resistances[0] if resistances and isinstance(resistances[0], dict) else None
        inv_level = levels.get('invalidation_level') if isinstance(levels.get('invalidation_level'), dict) else None

        sup_val, sup_sub, sup_title = _level_subtext(nearest_sup, "No nearby floor")
        res_val, res_sub, res_title = _level_subtext(nearest_res, "No nearby cap")
        inv_val, inv_sub, inv_title = _level_subtext(inv_level, "Not defined")
        # Ensure invalidation tooltip never uses trade-order wording
        if not inv_title:
            inv_title = "Technical structure invalidation reference"

        # Expected range (ATR) tile
        exp_1d = levels.get('expected_move_1d') if isinstance(levels.get('expected_move_1d'), dict) else None
        exp_1w = levels.get('expected_move_1w') if isinstance(levels.get('expected_move_1w'), dict) else None
        m1d = self._as_finite_float(exp_1d.get('move_pct')) if exp_1d else None
        m1w = self._as_finite_float(exp_1w.get('move_pct')) if exp_1w else None

        if m1d is not None and m1w is not None:
            exp_val = f"1D \u00b1{m1d:.1f}%"
            exp_sub = f"1W \u00b1{m1w:.1f}%"
        elif m1d is not None:
            exp_val = f"1D \u00b1{m1d:.1f}%"
            exp_sub = "ATR daily range"
        elif m1w is not None:
            exp_val = f"1W \u00b1{m1w:.1f}%"
            exp_sub = "ATR weekly range"
        else:
            exp_val = "\u2014"
            exp_sub = "ATR unavailable"

        exp_title_parts: List[str] = []
        if exp_1d:
            lo1d = self._as_finite_float(exp_1d.get('lower'))
            hi1d = self._as_finite_float(exp_1d.get('upper'))
            if lo1d is not None and hi1d is not None:
                exp_title_parts.append(f"1D range: ${lo1d:,.2f}\u2013${hi1d:,.2f}")
        if exp_1w:
            lo1w = self._as_finite_float(exp_1w.get('lower'))
            hi1w = self._as_finite_float(exp_1w.get('upper'))
            if lo1w is not None and hi1w is not None:
                exp_title_parts.append(f"1W range: ${lo1w:,.2f}\u2013${hi1w:,.2f}")
        exp_title = " \u00b7 ".join(exp_title_parts) or "Statistical ATR expected price range"

        def _tile(tile_cls: str, label: str, value: str, sub: str, title_text: str) -> str:
            title_attr = f' title="{html.escape(title_text, quote=True)}"' if title_text else ''
            return (
                f'<div class="tech-level-tile {tile_cls}"{title_attr}>'
                f'<span class="tech-level-label">{html.escape(label, quote=True)}</span>'
                f'<span class="tech-level-value">{html.escape(value, quote=True)}</span>'
                f'<span class="tech-level-sub">{html.escape(sub, quote=True)}</span>'
                f'</div>'
            )

        levels_grid_html = (
            '<div class="tech-levels-grid">'
            f'{_tile("tile-support", "Nearest Support", sup_val, sup_sub, sup_title)}'
            f'{_tile("tile-resistance", "Nearest Resistance", res_val, res_sub, res_title)}'
            f'{_tile("tile-invalidation", "Structure Invalidation", inv_val, inv_sub, inv_title)}'
            f'{_tile("tile-expected", "Expected Range (ATR)", exp_val, exp_sub, exp_title)}'
            '</div>'
        )

        # Risk / timing badges (max 4, only when risk_flags exist)
        raw_flags = regime.get('risk_flags') if isinstance(regime.get('risk_flags'), list) else []
        flag_badges: List[str] = []
        for flag in raw_flags:
            if len(flag_badges) >= 4:
                break
            if not isinstance(flag, dict):
                continue
            flabel = self._clean_text(flag.get('label'))
            if not flabel:
                continue
            fdetail = self._clean_text(flag.get('detail')) or flabel
            sev = self._clean_text(flag.get('severity')).lower()
            sev_cls = {
                'warning': 'severity-warning',
                'caution': 'severity-caution',
                'info': 'severity-info',
            }.get(sev, 'severity-info')
            flag_badges.append(
                f'<span class="tech-risk-badge {sev_cls}" '
                f'title="{html.escape(fdetail, quote=True)}">'
                f'{html.escape(flabel, quote=True)}'
                f'</span>'
            )
        risk_html = (
            f'<div class="tech-risk-row" aria-label="Technical risk and timing flags">'
            f'{"".join(flag_badges)}'
            f'</div>'
            if flag_badges
            else ''
        )

        return (
            '<section class="tech-setup-strip" aria-label="Technical setup summary">'
            '<div class="tech-setup-header">'
            '<div class="tech-setup-header-left">'
            '<span class="tech-setup-kicker">Technical Setup</span>'
            f'<span class="tech-regime-badge {regime_cls}">{escaped_setup}</span>'
            '</div>'
            f'{rs_html}'
            '</div>'
            f'{takeaway_html}'
            f'{levels_grid_html}'
            f'{risk_html}'
            '</section>'
        )

    def _format_technical_detail_panel(self, technical_report: Dict[str, Any]) -> str:
        """Render the collapsible Technical detail tab content."""
        levels = technical_report.get('levels') if isinstance(technical_report.get('levels'), dict) else {}
        horizons = technical_report.get('horizons') if isinstance(technical_report.get('horizons'), dict) else {}
        bullish = technical_report.get('bullish_drivers') if isinstance(technical_report.get('bullish_drivers'), list) else []
        bearish = technical_report.get('bearish_drivers') if isinstance(technical_report.get('bearish_drivers'), list) else []
        data_notes = technical_report.get('data_notes') if isinstance(technical_report.get('data_notes'), list) else []

        sections: List[str] = []

        # 1. Support & Resistance levels table (up to 3 each)
        supports = [s for s in (levels.get('supports') or [])[:3] if isinstance(s, dict)]
        resistances = [r for r in (levels.get('resistances') or [])[:3] if isinstance(r, dict)]
        sr_rows: List[str] = []
        for r in resistances:
            sr_rows.append(
                "<tr>"
                '<td><span class="tech-kind-pill kind-resistance">Resistance</span></td>'
                f"<td>{html.escape(self._clean_text(r.get('label')) or 'Resistance', quote=True)}</td>"
                f"<td class='num'>{self._fmt_price_value(r.get('price'))}</td>"
                f"<td class='num'>{self._fmt_signed_pct(r.get('distance_pct'), 1)}</td>"
                f"<td class='num'>{html.escape(self._fmt_atr_distance(r.get('distance_atr')) or '\u2014', quote=True)}</td>"
                "</tr>"
            )
        for s in supports:
            sr_rows.append(
                "<tr>"
                '<td><span class="tech-kind-pill kind-support">Support</span></td>'
                f"<td>{html.escape(self._clean_text(s.get('label')) or 'Support', quote=True)}</td>"
                f"<td class='num'>{self._fmt_price_value(s.get('price'))}</td>"
                f"<td class='num'>{self._fmt_signed_pct(s.get('distance_pct'), 1)}</td>"
                f"<td class='num'>{html.escape(self._fmt_atr_distance(s.get('distance_atr')) or '\u2014', quote=True)}</td>"
                "</tr>"
            )
        if sr_rows:
            sections.append(
                "<div class='tech-detail-section'>"
                "<div class='tech-detail-heading'>Support &amp; Resistance Levels</div>"
                "<div class='detail-table-wrap'>"
                "<table class='tech-detail-table tech-levels-table'>"
                "<thead><tr><th>Type</th><th>Reference</th><th class='num'>Price</th><th class='num'>Distance</th><th class='num'>ATR</th></tr></thead>"
                f"<tbody>{''.join(sr_rows)}</tbody>"
                "</table>"
                "</div>"
                "</div>"
            )

        # 2. Moving Averages table (SMA20, EMA20, SMA50, SMA200)
        mas = levels.get('moving_averages') if isinstance(levels.get('moving_averages'), dict) else {}
        ma_rows: List[str] = []
        for ma_key in ('SMA20', 'EMA20', 'SMA50', 'SMA200'):
            ma = mas.get(ma_key)
            if not isinstance(ma, dict):
                continue
            val = self._as_finite_float(ma.get('value'))
            dist = self._as_finite_float(ma.get('distance_pct'))
            slope = self._as_finite_float(ma.get('slope_pct'))
            above = ma.get('above')
            if above is True:
                pos_html = '<span class="tech-pos-pill pos-above">Above</span>'
            elif above is False:
                pos_html = '<span class="tech-pos-pill pos-below">Below</span>'
            else:
                pos_html = '<span class="tech-pos-pill pos-na">N/A</span>'
            ma_rows.append(
                "<tr>"
                f"<td><strong>{html.escape(ma_key, quote=True)}</strong></td>"
                f"<td class='num'>{self._fmt_price_value(val)}</td>"
                f"<td class='num'>{self._fmt_signed_pct(dist, 1) if dist is not None else '\u2014'}</td>"
                f"<td class='num'>{self._fmt_signed_pct(slope, 2) if slope is not None else '\u2014'}</td>"
                f"<td>{pos_html}</td>"
                "</tr>"
            )
        if ma_rows:
            sections.append(
                "<div class='tech-detail-section'>"
                "<div class='tech-detail-heading'>Moving Averages</div>"
                "<div class='detail-table-wrap'>"
                "<table class='tech-detail-table tech-ma-table'>"
                "<thead><tr><th>Average</th><th class='num'>Value</th><th class='num'>vs Price</th><th class='num'>Slope</th><th>Position</th></tr></thead>"
                f"<tbody>{''.join(ma_rows)}</tbody>"
                "</table>"
                "</div>"
                "</div>"
            )

        # 3. Horizon Technical Breakdown (1W Short, 3M Medium, 6-12M Long)
        horizon_cards: List[str] = []
        for h_key, h_title in (('short', '1W Short'), ('medium', '3M Medium'), ('long', '6\u201312M Long')):
            h_obj = horizons.get(h_key)
            if not isinstance(h_obj, dict):
                continue
            h_score = self._as_finite_float(h_obj.get('score'))
            h_label = self._clean_text(h_obj.get('label')) or 'N/A'
            h_summary = self._clean_text(h_obj.get('summary'))
            score_text = f"{round(h_score)}/100" if h_score is not None else "N/A"
            horizon_cards.append(
                "<div class='tech-horizon-card'>"
                "<div class='tech-horizon-card-top'>"
                f"<span class='tech-horizon-name'>{html.escape(h_title, quote=True)}</span>"
                f"<span class='tech-horizon-score'>{html.escape(score_text, quote=True)}</span>"
                "</div>"
                f"<div class='tech-horizon-badge-wrap'>{self.heatmap(h_label)}</div>"
                f"<p class='tech-horizon-summary'>{html.escape(h_summary or 'No summary available.', quote=True)}</p>"
                "</div>"
            )
        if horizon_cards:
            sections.append(
                "<div class='tech-detail-section'>"
                "<div class='tech-detail-heading'>Horizon Technical Breakdown</div>"
                f"<div class='tech-horizons-grid'>{''.join(horizon_cards)}</div>"
                "</div>"
            )

        # 4. Bullish vs. Bearish Drivers lists
        clean_bull = [self._clean_text(d) for d in bullish if self._clean_text(d)][:5]
        clean_bear = [self._clean_text(d) for d in bearish if self._clean_text(d)][:5]
        if clean_bull or clean_bear:
            bull_items = (
                ''.join(f"<li>{html.escape(d, quote=True)}</li>" for d in clean_bull)
                if clean_bull
                else "<li class='tech-driver-empty'>No notable bullish technical drivers.</li>"
            )
            bear_items = (
                ''.join(f"<li>{html.escape(d, quote=True)}</li>" for d in clean_bear)
                if clean_bear
                else "<li class='tech-driver-empty'>No notable bearish technical drivers.</li>"
            )
            sections.append(
                "<div class='tech-detail-section'>"
                "<div class='tech-detail-heading'>Key Technical Drivers</div>"
                "<div class='tech-drivers-grid'>"
                "<div class='tech-drivers-col bullish'>"
                "<div class='tech-drivers-title'>Bullish Drivers</div>"
                f"<ul class='tech-drivers-list'>{bull_items}</ul>"
                "</div>"
                "<div class='tech-drivers-col bearish'>"
                "<div class='tech-drivers-title'>Bearish Drivers</div>"
                f"<ul class='tech-drivers-list'>{bear_items}</ul>"
                "</div>"
                "</div>"
                "</div>"
            )

        clean_notes = [self._clean_text(n) for n in data_notes if self._clean_text(n)]
        notes_html = (
            f"<p class='tech-data-notes'>{html.escape(' · '.join(clean_notes), quote=True)}</p>"
            if clean_notes
            else ""
        )

        sections.append(
            f"{notes_html}"
            f"<p class='tech-edu-note'>{html.escape(TECHNICAL_LEVELS_DISCLAIMER, quote=True)}</p>"
        )

        return f"<div class='tech-detail-panel'>{''.join(sections)}</div>"

    def _format_detail_tabs(
        self,
        *,
        ownership: Any = None,
        insiders: Any = None,
        dividends: Any = None,
        peers: Any = None,
        news_result: Any = None,
        technical_report: Any = None,
        card_uid: Optional[str] = None,
    ) -> str:
        """Build a single horizontal detail tab bar with hidden tab panels."""
        uid = card_uid or uuid.uuid4().hex[:8]
        tabs: List[Tuple[str, str, str]] = []

        # 0. Technical (only when technical_report has data)
        if isinstance(technical_report, dict) and technical_report.get('has_data'):
            tech_panel = self._format_technical_detail_panel(technical_report)
            tabs.append(("technical", "Technical", tech_panel))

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
        technical_report = self._safe_call(
            self._extract_technical_report,
            analysis,
            fallback=None,
        )

        display_name = self._safe_call(
            self._get_display_name,
            company_name,
            quote,
            fallback=company_name,
        )

        logo_html = ''
        if ticker != 'N/A':
            logo_html = self._safe_call(self._format_logo, ticker, fallback='')

        header_price_html = self._safe_call(
            self._format_header_price,
            quote,
            technical_report=technical_report,
            price_history=price_history,
            fallback='',
        )
        description_html = self._safe_call(self._format_company_description, analysis, fallback='')
        price_chart_html = self._safe_call(
            self._format_price_chart,
            ticker,
            price_history,
            card_uid,
            technical_report=technical_report,
            fallback='',
        )
        recommendations_html, horizon_panels_html = self._safe_call(
            self._format_recommendations_parts,
            recommendations,
            card_uid,
            fallback=('', ''),
        )
        technical_setup_html = self._safe_call(
            self._format_technical_setup,
            technical_report,
            card_uid,
            fallback='',
        )
        detail_tabs_html = self._safe_call(
            self._format_detail_tabs,
            ownership=ownership,
            insiders=insiders,
            dividends=dividends,
            peers=peers,
            news_result=news_result,
            technical_report=technical_report,
            card_uid=card_uid,
            fallback='',
        )

        # Layout: header (company left | current price + daily change right) -> description
        # -> 2-col split (taller chart left | horizons right)
        # -> full-width horizon rationale panel -> scannable technical setup strip -> horizontal detail tabs
        split_class = 'analysis-main-split' if price_chart_html else 'analysis-main-split no-chart'

        return (
            f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
            f"<div class='stock-card-header'>"
            f"{logo_html}"
            f"<div class='stock-header-identity'>"
            f"<div class='stock-name'>{display_name}<span class='stock-ticker-badge'>{ticker}</span></div>"
            f"</div>"
            f"{header_price_html}"
            f"</div>"

            f"{description_html}"
            f"<div class='{split_class}'>"
            f"{price_chart_html}"
            f"<div class='rec-section-wrap'>{recommendations_html}</div>"
            f"</div>"
            f"{horizon_panels_html}"
            f"{technical_setup_html}"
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
    
    @staticmethod
    def _extract_quote_dict(quote: Any) -> Dict[str, Any]:
        """Support both flat quote payloads and nested {'status': 'ok', 'data': {...}} dicts."""
        if not isinstance(quote, dict):
            return {}
        nested = quote.get('data')
        if isinstance(nested, dict):
            merged = dict(quote)
            merged.update(nested)
            return merged
        return quote

    def _get_display_name(self, company_name: str, quote: Dict[str, Any]) -> str:
        """Get best display name from quote data"""
        try:
            qdata = self._extract_quote_dict(quote)
            longname = qdata.get('name') or qdata.get('shortName') or qdata.get('longName')
            if longname and isinstance(longname, str) and longname.strip():
                return longname
        except Exception:
            pass
        return company_name

    def _resolve_header_price_context(
        self,
        quote: Any,
        *,
        technical_report: Optional[Dict[str, Any]] = None,
        price_history: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Optional[float], str, Optional[float], Optional[float], Optional[float]]:
        """Resolve (price, currency, previous_close, change_abs, change_pct) from quote/report/history."""
        qdata = self._extract_quote_dict(quote)
        currency = self._clean_text(qdata.get('currency')) or 'USD'

        price = self._as_finite_float(qdata.get('price'))
        prev_close = self._as_finite_float(
            qdata.get('previous_close')
            if qdata.get('previous_close') is not None
            else qdata.get('previousClose')
        )
        change_abs = self._as_finite_float(qdata.get('change'))
        change_pct = self._as_finite_float(
            qdata.get('change_pct')
            if qdata.get('change_pct') is not None
            else qdata.get('changePct')
        )

        # Fallback 1: structured technical_report indicators (close + 1D % change)
        indicators = (
            technical_report.get('indicators')
            if isinstance(technical_report, dict) and isinstance(technical_report.get('indicators'), dict)
            else {}
        )
        if price is None:
            price = self._as_finite_float(indicators.get('close'))
        if prev_close is None and change_abs is None and change_pct is None:
            ind_pct = self._as_finite_float(indicators.get('price_change_1d_pct'))
            if ind_pct is not None:
                change_pct = ind_pct
                if price is not None and (1.0 + ind_pct / 100.0) > 0:
                    prev_close = price / (1.0 + ind_pct / 100.0)
                    change_abs = price - prev_close

        # Fallback 2: daily price_history tail
        if (price is None or (prev_close is None and change_abs is None and change_pct is None)) and isinstance(price_history, dict):
            raw_prices = price_history.get('prices') or []
            valid_prices = [
                v for v in (self._as_finite_float(p) for p in raw_prices)
                if v is not None and v > 0
            ]
            if valid_prices:
                if price is None:
                    price = valid_prices[-1]
                if prev_close is None and change_abs is None and change_pct is None and len(valid_prices) >= 2:
                    prev_close = valid_prices[-2]

        # Derive missing delta fields consistently
        if price is not None and prev_close is not None and prev_close > 0:
            if change_abs is None:
                change_abs = price - prev_close
            if change_pct is None:
                change_pct = (change_abs / prev_close) * 100.0
        elif price is not None and change_abs is not None and change_pct is None:
            inferred_prev = price - change_abs
            if inferred_prev > 0:
                prev_close = inferred_prev
                change_pct = (change_abs / inferred_prev) * 100.0
        elif price is not None and change_pct is not None and change_abs is None:
            denom = 1.0 + change_pct / 100.0
            if denom > 0:
                prev_close = price / denom
                change_abs = price - prev_close

        return (price, currency, prev_close, change_abs, change_pct)

    def _format_header_price(
        self,
        quote: Any,
        *,
        technical_report: Optional[Dict[str, Any]] = None,
        price_history: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Render top-right current price colored green/red relative to yesterday's close."""
        price, currency, prev_close, change_abs, change_pct = self._resolve_header_price_context(
            quote,
            technical_report=technical_report,
            price_history=price_history,
        )
        if price is None:
            return ''

        # Determine direction vs. yesterday's close
        delta_signal = change_abs if change_abs is not None else change_pct
        if delta_signal is not None and delta_signal > 1e-6:
            direction_cls = 'price-up'
            arrow = '\u25b2'
            dollar_sign = '+'
            pct_sign = '+'
        elif delta_signal is not None and delta_signal < -1e-6:
            direction_cls = 'price-down'
            arrow = '\u25bc'
            dollar_sign = '-'
            pct_sign = ''
        else:
            direction_cls = 'price-flat'
            arrow = ''
            dollar_sign = ''
            pct_sign = ''

        fetched_at = datetime.now().strftime('%b %d, %H:%M')
        tooltip_parts: List[str] = []
        if prev_close is not None and prev_close > 0:
            tooltip_parts.append(f"Prev close: ${prev_close:,.2f}")
        tooltip_parts.append(f"Fetched {fetched_at}")
        tooltip = html.escape(" \u00b7 ".join(tooltip_parts), quote=True)

        change_html = ''
        if change_abs is not None and change_pct is not None:
            arrow_prefix = f"{arrow} " if arrow else ""
            change_text = (
                f"{arrow_prefix}{dollar_sign}${abs(change_abs):,.2f} "
                f"({pct_sign}{change_pct:.2f}%)"
            )
            change_html = (
                f"<div class='stock-header-price-change'>"
                f"{html.escape(change_text, quote=True)}"
                f"</div>"
            )
        elif change_pct is not None:
            arrow_prefix = f"{arrow} " if arrow else ""
            change_text = f"{arrow_prefix}{pct_sign}{change_pct:.2f}%"
            change_html = (
                f"<div class='stock-header-price-change'>"
                f"{html.escape(change_text, quote=True)}"
                f"</div>"
            )

        currency_html = (
            f"<span class='stock-header-price-currency'>{html.escape(currency, quote=True)}</span>"
            if currency
            else ''
        )

        return (
            f"<div class='stock-header-price {direction_cls}' title='{tooltip}' "
            f"aria-label='Current price ${price:,.2f} {html.escape(currency, quote=True)}'>"
            f"<div class='stock-header-price-main'>"
            f"<span class='stock-header-price-value'>${price:,.2f}</span>"
            f"{currency_html}"
            f"</div>"
            f"{change_html}"
            f"</div>"
        )

    def _format_price_line(self, quote: Dict[str, Any]) -> str:
        """Format current price line with data freshness timestamp (legacy helper)."""
        try:
            qdata = self._extract_quote_dict(quote)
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
        technical_report: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Format expanded price + volume chart section with embedded initial JSON payload (1D default)."""
        if not isinstance(price_history, dict):
            return ''

        dates = price_history.get('dates') or []
        prices_raw = price_history.get('prices') or []
        volumes_raw = price_history.get('volumes')
        if not dates or not prices_raw:
            return ''

        has_volumes_input = isinstance(volumes_raw, list) and len(volumes_raw) > 0
        valid_points = []
        for idx, (date, price) in enumerate(zip(dates, prices_raw)):
            try:
                numeric_price = float(price)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(numeric_price):
                continue
            vol_val = None
            if has_volumes_input and idx < len(volumes_raw) and volumes_raw[idx] is not None:
                try:
                    numeric_vol = float(volumes_raw[idx])
                    if math.isfinite(numeric_vol) and numeric_vol >= 0:
                        vol_val = int(round(numeric_vol))
                except (TypeError, ValueError):
                    vol_val = None
            valid_points.append((date, numeric_price, vol_val))

        if not valid_points:
            return ''

        period_defs = (
            ("5m", "5m"),
            ("15m", "15m"),
            ("1h", "1h"),
            ("1d", "1D"),
            ("5d", "5D"),
            ("1mo", "1M"),
            ("3mo", "3M"),
            ("6mo", "6M"),
            ("1y", "1Y"),
        )
        period_labels = dict(period_defs)
        raw_period = str(price_history.get('period') or '1d').strip().lower()
        active_period = raw_period if raw_period in period_labels else '1d'
        active_label = period_labels[active_period]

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

        initial_payload: Dict[str, Any] = {
            "period": active_period,
            "dates": [str(d) for d, _, _ in valid_points],
            "prices": [p for _, p, _ in valid_points],
        }
        if has_volumes_input and any(v is not None for _, _, v in valid_points):
            initial_payload["volumes"] = [v for _, _, v in valid_points]
        chart_levels = self._extract_chart_levels(technical_report)
        if chart_levels:
            initial_payload["levels"] = chart_levels

        initial_json = json.dumps(initial_payload)
        escaped_initial_json = html.escape(initial_json, quote=True)

        levels_btn_html = (
            f'<button type="button" class="levels-toggle-btn" data-action="toggle-levels" '
            f'data-chart-id="{chart_id}" aria-pressed="false" '
            f'title="Toggle technical reference levels (support, resistance, invalidation, moving averages)">'
            'Levels'
            '</button>'
            if chart_levels
            else ''
        )

        period_buttons_html = ''.join(
            f'<button type="button" class="{"period-btn active" if p_key == active_period else "period-btn"}" '
            f'data-period="{p_key}" data-ticker="{escaped_ticker}" data-chart-id="{chart_id}">{p_label}</button>'
            for p_key, p_label in period_defs
        )

        return (
            '<div class="chart-section">'
            f'<div class="perf-bar chart-header-bar {perf_class}">'
            f'<span class="chart-delta" id="delta_{chart_id}">'
            f'<b class="chart-delta-period">{active_label}:</b> '
            f'<span class="chart-delta-value" style="color:{change_color};font-weight:600;">'
            f'{pct_sign}{overall_change_pct:.2f}% ({dollar_sign}${abs(overall_change):.2f})'
            '</span>'
            '</span>'
            '<div class="period-control" role="group" aria-label="Chart timeframe">'
            f'{period_buttons_html}'
            '</div>'
            f'{levels_btn_html}'
            f'<button type="button" class="toggle-chart-btn" data-action="toggle-chart" data-chart-id="{chart_id}" data-ticker="{escaped_ticker}" aria-expanded="true" aria-controls="{chart_id}">'
            f'<span id="btn_{chart_id}">Hide ▴</span>'
            '</button>'
            '</div>'
            f'<div id="{chart_id}" class="chart-container" data-auto-init="true" data-ticker="{escaped_ticker}" data-default-period="{active_period}" data-initial-chart="{escaped_initial_json}">'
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
            f"<div class='stock-header-identity'>"
            f"<div class='stock-name'>{company}<span class='stock-ticker-badge'>{ticker}</span></div>"
            f"</div>"
            f"{header_price_html}"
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

    @staticmethod
    def _mp_pct_tone(value: Optional[float]) -> str:
        """Map signed percentage to positive/negative/flat Market Pulse CSS class."""
        if value is None:
            return "mp-flat"
        if value > 0.005:
            return "mp-pos"
        if value < -0.005:
            return "mp-neg"
        return "mp-flat"

    @classmethod
    def _mp_signed_pct(cls, value: Optional[float], decimals: int = 2) -> str:
        """Format a percentage with explicit sign and no '-0.00%' artifacts."""
        num = cls._as_finite_float(value)
        if num is None:
            return ""
        threshold = 0.5 * (10 ** (-decimals))
        if abs(num) < threshold:
            num = 0.0
        sign = "+" if num > 0 else ""
        return f"{sign}{num:.{decimals}f}%"

    def format_market_pulse_html(self, pulse: Any) -> str:
        """Format a MarketPulseReport (or compatible dict) as a compact Market Pulse card.

        Returns an empty string when pulse data is missing or explicitly unavailable.
        Never emits .analysis-block, .stock-card, or data-ticker so stock chart JS
        handlers ignore this card completely.
        """
        if not pulse:
            return ""

        if not isinstance(pulse, dict):
            to_dict = getattr(pulse, "to_dict", None)
            if callable(to_dict):
                try:
                    pulse = to_dict()
                except Exception:
                    return ""
            else:
                return ""

        if not isinstance(pulse, dict) or pulse.get("available") is False:
            return ""

        def _esc(val: Any) -> str:
            return html.escape(str(val), quote=True)

        sections: List[str] = []

        # 1. Header: Market status pill + Regime pill + Timestamp/delay meta
        session_raw = pulse.get("session")
        session = session_raw if isinstance(session_raw, dict) else {}
        posture_raw = pulse.get("posture")
        posture = posture_raw if isinstance(posture_raw, dict) else None

        header_pills: List[str] = []
        if session:
            raw_state = self._clean_text(session.get("state")).lower()
            state_mod_map = {
                "regular": "mp-status-pill--open",
                "open": "mp-status-pill--open",
                "pre_market": "mp-status-pill--pre",
                "pre": "mp-status-pill--pre",
                "after_hours": "mp-status-pill--after",
                "after": "mp-status-pill--after",
                "closed": "mp-status-pill--closed",
            }
            if raw_state in state_mod_map:
                status_mod = state_mod_map[raw_state]
            else:
                status_mod = "mp-status-pill--open" if session.get("is_open") is True else "mp-status-pill--closed"

            status_label = self._clean_text(session.get("label"))
            if not status_label:
                default_labels = {
                    "mp-status-pill--open": "Market Open",
                    "mp-status-pill--pre": "Pre-Market",
                    "mp-status-pill--after": "After-Hours",
                    "mp-status-pill--closed": "Market Closed",
                }
                status_label = default_labels.get(status_mod, "Market Status")
                last_date = self._clean_text(session.get("last_completed_session_date"))
                if status_mod == "mp-status-pill--closed" and last_date:
                    status_label = f"{status_label} \u00b7 Last session: {last_date}"

            header_pills.append(
                f"<span class='mp-status-pill {status_mod}'>"
                f"<span class='mp-status-dot' aria-hidden='true'></span>"
                f"{_esc(status_label)}"
                f"</span>"
            )

        if posture:
            pill_label = self._clean_text(posture.get("pill_label")) or self._clean_text(posture.get("regime_label"))
            regime_label = self._clean_text(posture.get("regime_label"))
            regime_code = self._clean_text(posture.get("regime_code")).lower().replace("-", "_")
            regime_mod_map = {
                "risk_on": "mp-regime-pill--risk-on",
                "cautious": "mp-regime-pill--cautious",
                "risk_off": "mp-regime-pill--risk-off",
            }
            regime_mod = regime_mod_map.get(regime_code)
            if not regime_mod and pill_label:
                lower_pill = pill_label.lower()
                if "risk-on" in lower_pill or "risk on" in lower_pill or "constructive" in lower_pill:
                    regime_mod = "mp-regime-pill--risk-on"
                elif "risk-off" in lower_pill or "risk off" in lower_pill or "defensive" in lower_pill:
                    regime_mod = "mp-regime-pill--risk-off"
                else:
                    regime_mod = "mp-regime-pill--cautious"

            if pill_label and regime_mod:
                title_attr = f" title='{_esc(regime_label)}'" if regime_label else ""
                header_pills.append(
                    f"<span class='mp-regime-pill {regime_mod}'{title_attr}>{_esc(pill_label)}</span>"
                )

        as_of_et = self._clean_text(session.get("as_of_et")) or self._clean_text(pulse.get("as_of_utc"))
        delay_note = self._clean_text(session.get("delay_note"))
        ts_parts: List[str] = []
        if as_of_et:
            ts_parts.append(f"<span class='mp-as-of'>As of {_esc(as_of_et)}</span>")
        if delay_note:
            ts_parts.append(f"<span class='mp-delay-note'>{_esc(delay_note)}</span>")
        ts_html = (
            f"<div class='mp-timestamp'>{'<span class=\"mp-sep\" aria-hidden=\"true\">\u00b7</span>'.join(ts_parts)}</div>"
            if ts_parts
            else ""
        )

        if header_pills or ts_html:
            pills_html = f"<div class='mp-header-pills'>{''.join(header_pills)}</div>" if header_pills else ""
            sections.append(f"<div class='mp-header'>{pills_html}{ts_html}</div>")

        # 2. Indices Strip (up to 4 compact tiles)
        index_default_names = {
            "^GSPC": "S&P 500",
            "^IXIC": "Nasdaq",
            "^DJI": "Dow",
            "^RUT": "Russell 2000",
        }
        indices_raw = pulse.get("indices")
        index_tiles: List[str] = []
        if isinstance(indices_raw, list):
            for item in indices_raw:
                if len(index_tiles) >= 4:
                    break
                if not isinstance(item, dict):
                    continue
                price = self._as_finite_float(item.get("price"))
                chg_pct = self._as_finite_float(item.get("change_pct"))
                chg_abs = self._as_finite_float(item.get("change_abs"))
                if price is None and chg_pct is None:
                    continue

                sym = self._clean_text(item.get("symbol"))
                name = self._clean_text(item.get("name")) or index_default_names.get(sym.upper(), sym)
                if not name:
                    continue

                tip_parts: List[str] = []
                if sym:
                    tip_parts.append(sym)
                if chg_abs is not None:
                    norm_abs = 0.0 if abs(chg_abs) < 0.005 else chg_abs
                    abs_sign = "+" if norm_abs > 0 else ""
                    tip_parts.append(f"{abs_sign}{norm_abs:,.2f} pts")
                title_attr = f" title='{_esc(' · '.join(tip_parts))}'" if tip_parts else ""

                price_html = f"<div class='mp-index-price'>{price:,.2f}</div>" if price is not None else ""
                if chg_pct is not None:
                    tone = self._mp_pct_tone(chg_pct)
                    pct_text = self._mp_signed_pct(chg_pct, decimals=2)
                    chg_html = f"<div class='mp-index-change {tone}'>{_esc(pct_text)}</div>"
                else:
                    chg_html = ""

                index_tiles.append(
                    f"<div class='mp-index-tile'{title_attr}>"
                    f"<div class='mp-index-name'>{_esc(name)}</div>"
                    f"{price_html}"
                    f"{chg_html}"
                    f"</div>"
                )

        if index_tiles:
            sections.append(f"<div class='mp-indices-grid'>{''.join(index_tiles)}</div>")

        # 3. Volatility & Volume Strip (VIX, optional 10Y Yield, Market Volume)
        vr_raw = pulse.get("volatility_rates")
        vr = vr_raw if isinstance(vr_raw, dict) else {}
        vol_raw = pulse.get("volume")
        vol = vol_raw if isinstance(vol_raw, dict) else {}

        metric_tiles: List[str] = []

        # VIX tile
        vix_level = self._as_finite_float(vr.get("vix_level"))
        if vix_level is not None:
            vix_band = self._clean_text(vr.get("vix_band"))
            vix_chg_abs = self._as_finite_float(vr.get("vix_change_abs"))
            vix_chg_pct = self._as_finite_float(vr.get("vix_change_pct"))

            band_cls = ""
            if vix_band:
                vb_low = vix_band.lower()
                if "low" in vb_low:
                    band_cls = "mp-vix-low"
                elif "high" in vb_low or "stress" in vb_low:
                    band_cls = "mp-vix-high"
                elif "elevated" in vb_low:
                    band_cls = "mp-vix-elevated"
                else:
                    band_cls = "mp-vix-normal"

            band_html = (
                f"<span class='mp-metric-band {band_cls}'>{_esc(vix_band)}</span>"
                if vix_band
                else ""
            )

            vix_sub = ""
            if vix_chg_abs is not None and vix_chg_pct is not None:
                norm_abs = 0.0 if abs(vix_chg_abs) < 0.005 else vix_chg_abs
                abs_sign = "+" if norm_abs > 0 else ""
                vix_sub = f"{abs_sign}{norm_abs:.2f} ({self._mp_signed_pct(vix_chg_pct, 2)})"
            elif vix_chg_pct is not None:
                vix_sub = self._mp_signed_pct(vix_chg_pct, 2)
            elif vix_chg_abs is not None:
                norm_abs = 0.0 if abs(vix_chg_abs) < 0.005 else vix_chg_abs
                abs_sign = "+" if norm_abs > 0 else ""
                vix_sub = f"{abs_sign}{norm_abs:.2f}"

            vix_sub_html = f"<div class='mp-metric-sub'>{_esc(vix_sub)}</div>" if vix_sub else ""
            metric_tiles.append(
                "<div class='mp-metric-tile mp-metric-vix'>"
                "<div class='mp-metric-label'>VIX</div>"
                f"<div class='mp-metric-main'><span class='mp-metric-value'>{vix_level:.2f}</span>{band_html}</div>"
                f"{vix_sub_html}"
                "</div>"
            )

        # 10Y Yield tile (omitted cleanly when tnx_yield_pct is None)
        tnx_yield = self._as_finite_float(vr.get("tnx_yield_pct"))
        if tnx_yield is not None:
            tnx_bps = self._as_finite_float(vr.get("tnx_change_bps"))
            bps_html = ""
            if tnx_bps is not None:
                norm_bps = 0.0 if abs(tnx_bps) < 0.05 else tnx_bps
                bps_sign = "+" if norm_bps > 0 else ""
                if abs(norm_bps - round(norm_bps)) < 0.05:
                    bps_text = f"{bps_sign}{int(round(norm_bps))} bps"
                else:
                    bps_text = f"{bps_sign}{norm_bps:.1f} bps"
                bps_html = f"<div class='mp-metric-sub'>{_esc(bps_text)}</div>"
            metric_tiles.append(
                "<div class='mp-metric-tile mp-metric-tnx'>"
                "<div class='mp-metric-label'>10Y Yield</div>"
                f"<div class='mp-metric-main'><span class='mp-metric-value'>{tnx_yield:.2f}%</span></div>"
                f"{bps_html}"
                "</div>"
            )

        # Market Volume tile (SPY/QQQ/IWM Paced or Raw RVOL)
        if vol:
            paced_rvol = self._as_finite_float(vol.get("composite_paced_rvol"))
            raw_rvol = self._as_finite_float(vol.get("composite_raw_rvol"))
            vol_band = self._clean_text(vol.get("band"))
            vol_band_valid = bool(vol_band and vol_band.lower() != "unavailable")
            vol_caveat = self._clean_text(vol.get("caveat"))

            vol_main_text = ""
            vol_sub_label = ""
            if paced_rvol is not None:
                vol_main_text = f"{paced_rvol:.2f}x"
                if vol_band_valid:
                    vol_main_text = f"{vol_main_text} \u00b7 {vol_band}"
                vol_sub_label = "SPY/QQQ/IWM Paced RVOL"
            elif raw_rvol is not None:
                vol_main_text = f"{raw_rvol:.2f}x"
                if vol_band_valid:
                    vol_main_text = f"{vol_main_text} \u00b7 {vol_band}"
                else:
                    vol_main_text = f"{vol_main_text} \u00b7 Raw RVOL"
                vol_sub_label = "SPY/QQQ/IWM Raw RVOL"
            elif vol_band_valid:
                vol_main_text = vol_band
                vol_sub_label = "SPY/QQQ/IWM Volume"

            if vol_main_text:
                comp_tips: List[str] = []
                components = vol.get("components")
                if isinstance(components, list):
                    for comp in components[:3]:
                        if not isinstance(comp, dict):
                            continue
                        csym = self._clean_text(comp.get("symbol"))
                        crvol = self._as_finite_float(comp.get("paced_rvol"))
                        if crvol is None:
                            crvol = self._as_finite_float(comp.get("raw_rvol"))
                        if csym and crvol is not None:
                            comp_tips.append(f"{csym} {crvol:.2f}x")
                tip_pieces = []
                if comp_tips:
                    tip_pieces.append(" · ".join(comp_tips))
                if vol_caveat:
                    tip_pieces.append(vol_caveat)
                vol_title_attr = f" title='{_esc(' — '.join(tip_pieces))}'" if tip_pieces else ""

                caveat_html = (
                    f"<div class='mp-metric-caveat'>{_esc(vol_caveat)}</div>"
                    if vol_caveat
                    else ""
                )
                metric_tiles.append(
                    f"<div class='mp-metric-tile mp-metric-volume'{vol_title_attr}>"
                    "<div class='mp-metric-label'>Market Volume</div>"
                    f"<div class='mp-metric-main'><span class='mp-metric-value'>{_esc(vol_main_text)}</span></div>"
                    f"<div class='mp-metric-sub'>{_esc(vol_sub_label)}</div>"
                    f"{caveat_html}"
                    "</div>"
                )

        if metric_tiles:
            sections.append(f"<div class='mp-metrics-strip'>{''.join(metric_tiles)}</div>")

        # 4. Sector Breadth Row
        sb_raw = pulse.get("sector_breadth")
        sb = sb_raw if isinstance(sb_raw, dict) else None
        if sb:
            breadth_parts: List[str] = []

            adv = sb.get("advancing_count")
            tot = sb.get("total_count")
            if (
                isinstance(adv, int) and not isinstance(adv, bool)
                and isinstance(tot, int) and not isinstance(tot, bool)
                and tot > 0 and adv >= 0
            ):
                breadth_parts.append(
                    f"<span class='mp-breadth-count'>{adv}/{tot} sectors green</span>"
                )

            def _fmt_sector_entries(raw_items: Any) -> str:
                if not isinstance(raw_items, list):
                    return ""
                rendered: List[str] = []
                for entry in raw_items:
                    if len(rendered) >= 2:
                        break
                    if not isinstance(entry, dict):
                        continue
                    esym = self._clean_text(entry.get("symbol"))
                    if not esym:
                        continue
                    esec = self._clean_text(entry.get("sector"))
                    epct = self._as_finite_float(entry.get("change_pct"))
                    etitle = f" title='{_esc(esec)}'" if esec else ""
                    if epct is not None:
                        etone = self._mp_pct_tone(epct)
                        epct_str = self._mp_signed_pct(epct, decimals=1)
                        rendered.append(
                            f"<span class='mp-breadth-item'{etitle}>"
                            f"{_esc(esym)} <span class='{etone}'>({_esc(epct_str)})</span>"
                            f"</span>"
                        )
                    else:
                        rendered.append(f"<span class='mp-breadth-item'{etitle}>{_esc(esym)}</span>")
                return ", ".join(rendered)

            leaders_html = _fmt_sector_entries(sb.get("leaders"))
            if leaders_html:
                breadth_parts.append(
                    f"<span class='mp-breadth-group'><span class='mp-breadth-label'>Leaders:</span> {leaders_html}</span>"
                )

            laggards_html = _fmt_sector_entries(sb.get("laggards"))
            if laggards_html:
                breadth_parts.append(
                    f"<span class='mp-breadth-group'><span class='mp-breadth-label'>Laggards:</span> {laggards_html}</span>"
                )

            spread_pct = self._as_finite_float(sb.get("rsp_spy_spread_pct"))
            spread_html = ""
            if spread_pct is not None:
                spread_tone = self._mp_pct_tone(spread_pct)
                spread_text = self._mp_signed_pct(spread_pct, decimals=2)
                spread_html = (
                    f"<span class='mp-spread-tag {spread_tone}' "
                    f"title='Equal-weight S&amp;P 500 (RSP) vs cap-weight (SPY) 1d spread'>"
                    f"RSP vs SPY {_esc(spread_text)}"
                    f"</span>"
                )

            if breadth_parts or spread_html:
                summary_html = (
                    f"<div class='mp-breadth-summary'>"
                    f"{'<span class=\"mp-sep\" aria-hidden=\"true\">\u00b7</span>'.join(breadth_parts)}"
                    f"</div>"
                    if breadth_parts
                    else ""
                )
                sections.append(f"<div class='mp-breadth-row'>{summary_html}{spread_html}</div>")

        if not sections:
            return ""

        # 5. Footer: educational disclaimer + subtle unavailable sections note
        footer_parts: List[str] = [f"<span class='mp-disclaimer'>{_esc(MARKET_PULSE_DISCLAIMER)}</span>"]
        unavail_raw = pulse.get("unavailable_sections")
        if isinstance(unavail_raw, list) and unavail_raw:
            seen_u = set()
            clean_unavail: List[str] = []
            for sec in unavail_raw:
                cleaned = self._clean_text(str(sec)).replace("_", " ") if sec is not None else ""
                if cleaned and cleaned.lower() not in seen_u:
                    seen_u.add(cleaned.lower())
                    clean_unavail.append(cleaned)
            if clean_unavail:
                footer_parts.append(
                    f"<span class='mp-unavailable-note'>Unavailable: {_esc(', '.join(clean_unavail))}</span>"
                )

        sections.append(f"<div class='mp-footer'>{''.join(footer_parts)}</div>")

        return f"<div class='market-pulse-card'>{''.join(sections)}</div>"
