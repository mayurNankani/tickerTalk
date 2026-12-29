"""Text cleanup, company description, numeric formatting, tooltips, and citations mixin."""

from __future__ import annotations

import html
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from src.tools.web_search import normalize_result_url

from .constants import FUNDAMENTAL_TOOLTIPS, TECHNICAL_TOOLTIPS, _NON_BREAKING_ABBREVS


class FormattingTextMixin:
    """Stateless text, numeric, company description, tooltip, and citation helpers."""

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
                if re.fullmatch(r"(?:[A-Za-z]\.){2,}", token):
                    continue
                if re.fullmatch(r"[A-Z]\.", token):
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

    @classmethod
    def build_company_description(
        cls,
        business_summary: Any = None,
        industry: Any = None,
        sector: Any = None,
        max_length: int = 160,
    ) -> Tuple[str, str]:
        """Build a concise one-line company description and its full tooltip text.

        Returns:
            (display_text, full_text) tuple, or ("", "") when no profile data exists.
        """
        summary_text = cls._clean_text(business_summary)
        if summary_text:
            first_sentence = cls._extract_first_sentence(summary_text)
            full_text = first_sentence
            if len(first_sentence) > max_length:
                display_text = cls._truncate_one_line(first_sentence, max_length)
            else:
                display_text = first_sentence
            return (display_text, full_text)

        industry_text = cls._clean_text(industry)
        sector_text = cls._clean_text(sector)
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
            fallback = cls._truncate_one_line(fallback, max_length)
        return (fallback, fallback)

    @staticmethod
    def _extract_profile_fields(analysis) -> Tuple[Any, Any, Any]:
        """Extract business_summary, industry, and sector from analysis quote/recommendations."""
        quote = getattr(analysis, "quote", None)
        recommendations = getattr(analysis, "recommendations", None)

        sources: List[Dict[str, Any]] = []
        if isinstance(quote, dict):
            qdata = quote.get("data")
            if isinstance(qdata, dict):
                sources.append(qdata)
            sources.append(quote)
        if isinstance(recommendations, dict):
            company_profile = recommendations.get("company_profile")
            if isinstance(company_profile, dict):
                sources.append(company_profile)
            fundamental = recommendations.get("fundamental")
            if isinstance(fundamental, dict):
                sources.append(fundamental)

        business_summary = None
        industry = None
        sector = None
        for src in sources:
            if not business_summary:
                business_summary = (
                    src.get("business_summary")
                    or src.get("longBusinessSummary")
                    or src.get("description")
                )
            if not industry:
                industry = src.get("industry")
            if not sector:
                sector = src.get("sector")
        return (business_summary, industry, sector)

    def _format_company_description(self, analysis) -> str:
        """Render the concise one-line company description paragraph, or empty string."""
        raw_desc = getattr(analysis, "company_description", "")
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
            return ""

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
            or display_text.endswith("\u2026")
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

    @staticmethod
    def add_tooltips(text: str) -> str:
        """Add tooltip spans to technical terms."""
        all_keys = list(FUNDAMENTAL_TOOLTIPS.keys()) + list(TECHNICAL_TOOLTIPS.keys())
        all_keys.sort(key=len, reverse=True)

        def _wrap(match) -> str:
            key = match.group(1).lower()
            tooltip = FUNDAMENTAL_TOOLTIPS.get(key) or TECHNICAL_TOOLTIPS.get(key)
            return f'<span title="{tooltip}">{match.group(1)}</span>'

        pattern = "|".join(re.escape(key) for key in all_keys)
        return re.sub(rf"\b({pattern})\b", _wrap, text, flags=re.IGNORECASE)

    @staticmethod
    def to_bullets(text: str) -> str:
        """Convert comma-separated text to HTML bullet list."""
        items = [item.strip() for item in text.split(",") if item.strip()]
        if not items:
            return ""

        bullets = "".join(f"<li>{item}</li>" for item in items)
        return f"<ul>{bullets}</ul>"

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
            title = item.get("title") or item.get("headline") or url
            unique.append({"url": url, "title": title})

        if not unique:
            return reply

        parts = ['<div class="citations"><b>Sources:</b><ul>']
        for u in unique:
            parts.append(f'<li><a href="{u["url"]}" target="_blank" rel="noopener">{u["title"]}</a></li>')
        parts.append("</ul></div>")

        return reply + "".join(parts)

    @staticmethod
    def _safe_call(fn, *args, fallback="", **kwargs):
        """Run formatter step defensively so one bad field doesn't drop the whole card."""
        try:
            return fn(*args, **kwargs)
        except Exception:
            return fallback
