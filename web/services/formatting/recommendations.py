"""Time-horizon recommendation badges, reason parsing, and tab-panel builder mixin."""

from __future__ import annotations

import html
import math
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .constants import RULES_DISCLAIMER


def _confidence_tier(confidence: Any) -> Optional[str]:
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return None
    if not math.isfinite(confidence) or confidence <= 0:
        return None
    if confidence >= 75.0:
        return "High"
    if confidence >= 45.0:
        return "Mod"
    return "Low"


class FormattingRecommendationsMixin:
    """Render horizon heatmap badges, summary bullet lists, and expandable rationale panels."""

    @staticmethod
    def _clean_reason_summary(summary: str, section: str) -> str:
        """Normalize generic fallback text so each section keeps its own meaning."""
        text = (summary or "").strip()
        if not text:
            return ""

        generic_technical = "No strong technical signals detected."
        generic_fundamental = "No strong fundamental signals detected."

        lowered = text.lower()
        if lowered == generic_technical.lower():
            if section == "technical":
                return text
            return f"No strong {section} signals detected."

        if lowered == generic_fundamental.lower():
            if section == "fundamental":
                return text
            return f"No strong {section} signals detected."

        return text

    @staticmethod
    def _parse_summary_sections(summary_text: str) -> Dict[str, str]:
        """Parse 'Fundamental(s): ... | Technical: ... | Sentiment: ...' summary text.
        Accepts both Fundamental and Fundamentals prefixes and is case-insensitive."""
        parsed = {"fundamental": "", "technical": "", "sentiment": ""}
        text = (summary_text or "").strip()
        if not text:
            return parsed

        for part in text.split("|"):
            chunk = part.strip()
            if not chunk:
                continue
            m = re.match(
                r"^(fundamental(?:s)?|technical|sentiment)\s*:\s*(.+)$",
                chunk,
                flags=re.IGNORECASE,
            )
            if not m:
                continue
            key = m.group(1).lower()
            value = m.group(2).strip()
            if key.startswith("fundamental"):
                parsed["fundamental"] = value
            elif key == "technical":
                parsed["technical"] = value
            elif key == "sentiment":
                parsed["sentiment"] = value

        return parsed

    @staticmethod
    def _split_reason_items(text: str) -> List[str]:
        """Split reason text into bullet-friendly items using common separators."""
        raw = (text or "").strip()
        if not raw:
            return []
        pieces = re.split(r"\s*(?:,|;|\|)\s*", raw)
        return [p.strip() for p in pieces if p.strip()]

    @staticmethod
    def _horizon_section_order(term: str) -> List[str]:
        """Order sections by horizon importance to keep quick reasons concise."""
        t = (term or "").lower()
        if "short-term" in t:
            return ["technical", "sentiment", "fundamental"]
        if "medium-term" in t:
            return ["fundamental", "technical", "sentiment"]
        if "long-term" in t:
            return ["fundamental", "technical", "sentiment"]
        return ["fundamental", "technical", "sentiment"]

    @staticmethod
    def heatmap(label: str) -> str:
        """Generate colored recommendation badge."""
        label = (label or "N/A").upper()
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
        css_class = class_map.get(label, "badge-na")
        icon = icon_map.get(label, "—")
        return f'<span class="badge {css_class}">{icon} {label}</span>'

    def _build_horizon_reasons_html(
        self,
        term: str,
        *,
        bullets: str = "",
        fundamental_summary: str = None,
        technical_summary: str = None,
        sentiment_summary: str = None,
        empty_fallback: str = "",
    ) -> str:
        """Build the categorized bullet list HTML for a single recommendation horizon."""
        section_data = {
            "fundamental": (fundamental_summary or "").strip(),
            "technical": (technical_summary or "").strip(),
            "sentiment": (sentiment_summary or "").strip(),
        }

        section_item_limit = {
            "technical": 4,
            "fundamental": 3,
            "sentiment": 2,
        }

        preview_blocks: List[str] = []
        for key in self._horizon_section_order(term):
            text = section_data.get(key, "")
            if not text:
                continue
            title = key.capitalize()
            items = self._split_reason_items(text)
            if not items:
                continue
            trimmed_items = items[: section_item_limit.get(key, 3)]
            bullets_html = "".join(
                f"<li>{self.add_tooltips(item)}</li>" for item in trimmed_items
            )
            preview_blocks.append(
                f'<div class="reason-preview reason-preview-{key}">'
                f'<span class="reason-preview-label">{title}</span>'
                f'<ul class="reason-preview-list">{bullets_html}</ul>'
                f"</div>"
            )

        if preview_blocks:
            return f'<div class="reasons-preview">{"".join(preview_blocks)}</div>'
        body_content = bullets if bullets else empty_fallback
        return f'<div class="reasons-body">{body_content}</div>'

    def expand_block(
        self,
        term: str,
        label: str,
        bar: str,
        bullets: str,
        idx: int,
        fundamental_summary: str = None,
        technical_summary: str = None,
        sentiment_summary: str = None,
    ) -> str:
        """Create recommendation section with visible horizon reasons."""
        quick_html = self._build_horizon_reasons_html(
            term,
            bullets=bullets,
            fundamental_summary=fundamental_summary,
            technical_summary=technical_summary,
            sentiment_summary=sentiment_summary,
        )

        summary_html = (
            '<div style="display:flex;align-items:center;gap:10px;justify-content:space-between;width:100%">'
            f'<div class="rec-label rec-label-collapsed">{term}</div>'
            f'<div style="margin-left:8px;">{bar}</div>'
            "</div>"
        )

        return (
            '<div class="rec-row">'
            '<details class="rec-row-details">'
            f"<summary>{summary_html}</summary>"
            f'<div class="rec-details-body">{quick_html}</div>'
            "</details>"
            "</div>"
        )

    def _format_recommendations_parts(
        self,
        recommendations: Dict[str, Any],
        card_uid: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Build (recommendations_controls_html, horizon_panels_html) for split or stacked layout."""
        if not isinstance(recommendations, dict):
            return "", ""

        uid = card_uid or uuid.uuid4().hex[:8]
        short = recommendations.get("short_term") or {}
        medium = recommendations.get("medium_term") or {}
        long = recommendations.get("long_term") or {}

        short_summary = str(short.get("summary", "") or "")
        short_parts = self._parse_summary_sections(short_summary)
        short_tech = short_parts["technical"]
        short_sentiment = short_parts["sentiment"]
        if not any(short_parts.values()):
            short_tech = short_summary

        short_tech = self._clean_reason_summary(short_tech, "technical")
        short_sentiment = self._clean_reason_summary(short_sentiment, "sentiment")

        medium_summary = str(medium.get("summary", "") or "")
        medium_parts = self._parse_summary_sections(medium_summary)
        medium_fund = medium_parts["fundamental"]
        medium_tech = medium_parts["technical"]
        medium_sentiment = medium_parts["sentiment"]

        if not (medium_fund or medium_tech or medium_sentiment) and medium_summary:
            medium_tech = medium_summary

        medium_fund = self._clean_reason_summary(medium_fund, "fundamental")
        medium_tech = self._clean_reason_summary(medium_tech, "technical")
        medium_sentiment = self._clean_reason_summary(medium_sentiment, "sentiment")

        long_summary = str(long.get("summary", "") or "")
        long_parts = self._parse_summary_sections(long_summary)
        long_fund = long_parts["fundamental"]
        long_tech = long_parts["technical"]
        long_sentiment = long_parts["sentiment"]

        if not (long_fund or long_tech or long_sentiment) and long_summary:
            long_tech = long_summary

        long_fund = self._clean_reason_summary(long_fund, "fundamental")
        long_tech = self._clean_reason_summary(long_tech, "technical")
        long_sentiment = self._clean_reason_summary(long_sentiment, "sentiment")

        horizons = [
            (
                "short",
                "Short-term (1 week)",
                "Short-term",
                "1W",
                short,
                "",
                short_tech,
                short_sentiment,
            ),
            (
                "medium",
                "Medium-term (3 months)",
                "Medium-term",
                "3M",
                medium,
                medium_fund,
                medium_tech,
                medium_sentiment,
            ),
            (
                "long",
                "Long-term (6-12 months)",
                "Long-term",
                "6-12M",
                long,
                long_fund,
                long_tech,
                long_sentiment,
            ),
        ]

        buttons_html: List[str] = []
        panels_html: List[str] = []
        for key, term_full, term_short, window_short, h_obj, fund_s, tech_s, sent_s in horizons:
            label = h_obj.get("label", "N/A") if isinstance(h_obj, dict) else "N/A"
            raw_score = h_obj.get("score") if isinstance(h_obj, dict) else None
            score_num = (
                float(raw_score)
                if isinstance(raw_score, (int, float))
                and not isinstance(raw_score, bool)
                and math.isfinite(raw_score)
                else None
            )
            conf_raw = h_obj.get("confidence") if isinstance(h_obj, dict) else None
            conf_tier = _confidence_tier(conf_raw)
            eff_weights = (
                h_obj.get("effective_weights")
                if isinstance(h_obj, dict) and isinstance(h_obj.get("effective_weights"), dict)
                else None
            )
            sub_scores = (
                h_obj.get("sub_scores")
                if isinstance(h_obj, dict) and isinstance(h_obj.get("sub_scores"), dict)
                else None
            )
            guardrail = (
                str(h_obj.get("guardrail") or "").strip() if isinstance(h_obj, dict) else ""
            )

            badge_html = self.heatmap(label)
            score_pill_html = (
                f'<span class="horizon-btn-score">{round(score_num)}/100</span>'
                if score_num is not None
                else ""
            )
            conf_pill_html = (
                f'<span class="horizon-btn-conf conf-{conf_tier.lower()}" '
                f'title="Data coverage confidence: {round(float(conf_raw))}%">{conf_tier}</span>'
                if conf_tier is not None and score_num is not None
                else ""
            )

            # Build compact score breakdown strip inside expandable panel
            breakdown_html = ""
            if score_num is not None:
                parts: List[str] = []
                weight_labels = {"fundamental": "Fund", "technical": "Tech", "sentiment": "Sent"}
                if eff_weights:
                    for comp_key in ("fundamental", "technical", "sentiment"):
                        w = eff_weights.get(comp_key)
                        if w and w > 0:
                            s_val = sub_scores.get(comp_key) if sub_scores else None
                            s_txt = f" {round(float(s_val))}" if isinstance(s_val, (int, float)) else ""
                            parts.append(f"{weight_labels[comp_key]}{s_txt} ({round(w * 100)}%)")
                formula_str = " · ".join(parts)
                renorm_note = (
                    " · Sentiment N/A (re-normalized)"
                    if key in ("short", "medium")
                    and eff_weights is not None
                    and not eff_weights.get("sentiment")
                    else ""
                )
                conf_detail = (
                    f'<span class="horizon-panel-conf conf-{conf_tier.lower()}">{conf_tier} conf ({round(float(conf_raw))}%)</span>'
                    if conf_tier is not None
                    else ""
                )
                guardrail_html = (
                    f'<div class="horizon-guardrail-note">⚠ {html.escape(guardrail, quote=True)}</div>'
                    if guardrail
                    else ""
                )
                breakdown_html = (
                    '<div class="horizon-score-strip">'
                    f'<span class="horizon-panel-score">Score {score_num:.1f}/100</span>'
                    + (
                        f'<span class="horizon-panel-formula">{html.escape(formula_str + renorm_note, quote=True)}</span>'
                        if formula_str
                        else ""
                    )
                    + conf_detail
                    + "</div>"
                    + guardrail_html
                )

            reasons_html = self._build_horizon_reasons_html(
                term_full,
                fundamental_summary=fund_s,
                technical_summary=tech_s,
                sentiment_summary=sent_s,
                empty_fallback="No detailed rationale available for this horizon.",
            )
            buttons_html.append(
                f'<button type="button" class="horizon-btn" role="tab" '
                f'id="tab_{uid}_{key}" aria-selected="false" '
                f'aria-controls="panel_{uid}_{key}" data-tab-target="panel_{uid}_{key}" '
                f'data-horizon="{key}">'
                '<span class="horizon-btn-top">'
                f'<span class="horizon-btn-term">{term_short}</span>'
                f'<span class="horizon-btn-window">{window_short}</span>'
                f"{score_pill_html}"
                "</span>"
                '<span class="horizon-btn-bottom">'
                f"{badge_html}"
                f"{conf_pill_html}"
                '<span class="horizon-btn-chevron" aria-hidden="true">'
                '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">'
                '<polyline points="6 9 12 15 18 9"></polyline>'
                "</svg>"
                "</span>"
                "</span>"
                "</button>"
            )
            panels_html.append(
                f'<div id="panel_{uid}_{key}" class="horizon-panel" role="tabpanel" '
                f'aria-labelledby="tab_{uid}_{key}" hidden>{breakdown_html}{reasons_html}</div>'
            )

        disclaimer_popover = (
            '<span class="horizon-disclaimer-wrap">'
            '<button type="button" class="horizon-disclaimer-trigger" '
            'data-action="toggle-disclaimer" aria-label="Signal disclaimer" '
            f'aria-expanded="false" aria-describedby="disc_{uid}">*</button>'
            f'<span id="disc_{uid}" class="horizon-disclaimer-popover" role="tooltip">'
            "Signals can change quickly after earnings releases, guidance updates, and macro shocks. "
            f"{RULES_DISCLAIMER}"
            "</span>"
            "</span>"
        )

        controls_html = (
            "<div class='rec-section'>"
            "<div class='rec-section-header'>"
            "<div class='rec-section-title'>Time Horizon Recommendations</div>"
            f"{disclaimer_popover}"
            "</div>"
            '<div class="horizon-btn-row" role="tablist" aria-label="Time horizon recommendations" data-tab-group="horizons">'
            f'{"".join(buttons_html)}'
            "</div>"
            "</div>"
        )
        panels_wrap = (
            '<div class="horizon-panels" data-panel-group="horizons">'
            f'{"".join(panels_html)}'
            "</div>"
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
            return ""
        return controls_html[: -len("</div>")] + panels_wrap + "</div>"
