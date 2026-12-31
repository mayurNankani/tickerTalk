"""
Formatting Service
HTML formatting utilities for stock analysis display
"""

from __future__ import annotations

import uuid

from .formatting import (
    FUNDAMENTAL_TOOLTIPS,
    FormattingChartMixin,
    FormattingComparisonMixin,
    FormattingDetailTabsMixin,
    FormattingFundamentalMixin,
    FormattingMarketPulseMixin,
    FormattingRecommendationsMixin,
    FormattingTechnicalMixin,
    FormattingTextMixin,
    MARKET_PULSE_DISCLAIMER,
    RULES_DISCLAIMER,
    TECHNICAL_LEVELS_DISCLAIMER,
    TECHNICAL_TOOLTIPS,
    _NON_BREAKING_ABBREVS,
)

__all__ = [
    "FUNDAMENTAL_TOOLTIPS",
    "FormattingService",
    "MARKET_PULSE_DISCLAIMER",
    "RULES_DISCLAIMER",
    "TECHNICAL_LEVELS_DISCLAIMER",
    "TECHNICAL_TOOLTIPS",
]


class FormattingService(
    FormattingTextMixin,
    FormattingChartMixin,
    FormattingRecommendationsMixin,
    FormattingFundamentalMixin,
    FormattingTechnicalMixin,
    FormattingDetailTabsMixin,
    FormattingComparisonMixin,
    FormattingMarketPulseMixin,
):
    """Stateless HTML builder for stock analysis, comparisons, and Market Pulse cards."""

    def format_analysis_html(self, analysis) -> str:
        """Format complete analysis as HTML for chat rendering."""
        card_uid = uuid.uuid4().hex[:8]
        ticker = getattr(analysis, "ticker", "") or "N/A"
        company_name = getattr(analysis, "company_name", "") or ticker
        quote = getattr(analysis, "quote", {}) or {}
        recommendations = getattr(analysis, "recommendations", {}) or {}
        news_result = getattr(analysis, "news", {}) or {}
        price_history = getattr(analysis, "price_history", {}) or {}
        ownership = getattr(analysis, "ownership", {}) or {}
        insiders = getattr(analysis, "insiders", []) or []
        dividends = getattr(analysis, "dividends", []) or []
        peers = getattr(analysis, "peers", []) or []
        technical_report = self._safe_call(
            self._extract_technical_report,
            analysis,
            fallback=None,
        )
        fundamental_report = self._safe_call(
            self._extract_fundamental_report,
            analysis,
            fallback=None,
        )

        display_name = self._safe_call(
            self._get_display_name,
            company_name,
            quote,
            fallback=company_name,
        )

        logo_html = ""
        if ticker != "N/A":
            logo_html = self._safe_call(self._format_logo, ticker, fallback="")

        header_price_html = self._safe_call(
            self._format_header_price,
            quote,
            technical_report=technical_report,
            price_history=price_history,
            fallback="",
        )
        description_html = self._safe_call(self._format_company_description, analysis, fallback="")
        price_chart_html = self._safe_call(
            self._format_price_chart,
            ticker,
            price_history,
            card_uid,
            technical_report=technical_report,
            fallback="",
        )
        recommendations_html, horizon_panels_html = self._safe_call(
            self._format_recommendations_parts,
            recommendations,
            card_uid,
            fallback=("", ""),
        )
        technical_setup_html = self._safe_call(
            self._format_technical_setup,
            technical_report,
            card_uid,
            fallback="",
        )
        detail_tabs_html = self._safe_call(
            self._format_detail_tabs,
            ownership=ownership,
            insiders=insiders,
            dividends=dividends,
            peers=peers,
            news_result=news_result,
            technical_report=technical_report,
            fundamental_report=fundamental_report,
            card_uid=card_uid,
            fallback="",
        )

        split_classes = ["analysis-main-split"]
        if not price_chart_html:
            split_classes.append("no-chart")
        if technical_setup_html:
            split_classes.append("has-tech-setup")
        split_class = " ".join(split_classes)

        return (
            f"<div class='analysis-block stock-card' data-ticker='{ticker}'>"
            "<div class='stock-card-header'>"
            f"{logo_html}"
            "<div class='stock-header-identity'>"
            f"<div class='stock-name'>{display_name}<span class='stock-ticker-badge'>{ticker}</span></div>"
            "</div>"
            f"{header_price_html}"
            "</div>"
            f"{description_html}"
            f"<div class='rec-section-wrap'>{recommendations_html}</div>"
            f"{horizon_panels_html}"
            f"<div class='{split_class}'>"
            f"{price_chart_html}"
            f"{technical_setup_html}"
            "</div>"
            f"{detail_tabs_html}"
            "</div>"
        )
