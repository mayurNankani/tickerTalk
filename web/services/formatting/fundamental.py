"""Fundamentals detail tab panel mixin for FormattingService."""

from __future__ import annotations

import html
import math
from typing import Any, Dict, List, Optional

from .constants import RULES_DISCLAIMER


class FormattingFundamentalMixin:
    """Render the 5-pillar Fundamentals detail tab panel inside stock analysis cards."""

    @staticmethod
    def _extract_fundamental_report(analysis: Any) -> Optional[Dict[str, Any]]:
        """Locate the serialized FundamentalReport dict on a StockAnalysis object."""
        if analysis is None:
            return None
        direct = getattr(analysis, "fundamental_report", None)
        if isinstance(direct, dict) and direct.get("has_data"):
            return direct
        recs = getattr(analysis, "recommendations", None)
        if isinstance(recs, dict):
            top = recs.get("fundamental_report")
            if isinstance(top, dict) and top.get("has_data"):
                return top
            fund = recs.get("fundamental")
            if isinstance(fund, dict):
                nested = fund.get("fundamental_report")
                if isinstance(nested, dict) and nested.get("has_data"):
                    return nested
        return None

    @staticmethod
    def _fund_score_tone(score: Optional[float]) -> str:
        if score is None:
            return "neutral"
        if score >= 68.0:
            return "strong"
        if score >= 52.0:
            return "good"
        if score >= 40.0:
            return "neutral"
        return "weak"

    @staticmethod
    def _fund_confidence_tier(conf: Optional[float]) -> str:
        if conf is None or not math.isfinite(conf):
            return "N/A"
        if conf >= 75.0:
            return "High"
        if conf >= 45.0:
            return "Moderate"
        return "Low"

    def _format_fundamental_detail_panel(self, report: Dict[str, Any]) -> str:
        """Render the 5-pillar Fundamentals detail tab panel."""
        if not isinstance(report, dict) or not report.get("has_data"):
            return ""

        score = report.get("score")
        score_num = float(score) if isinstance(score, (int, float)) and math.isfinite(score) else None
        label = str(report.get("label") or "N/A")
        confidence = report.get("confidence")
        conf_num = (
            float(confidence)
            if isinstance(confidence, (int, float)) and math.isfinite(confidence)
            else None
        )
        conf_tier = self._fund_confidence_tier(conf_num)
        sector = str(report.get("sector") or report.get("canonical_sector") or "General")
        profile_type = str(report.get("profile_type") or "standard")
        profile_labels = {
            "financials": "Financials Profile",
            "reit": "REIT Profile",
            "unprofitable_growth": "Unprofitable Growth Profile",
        }
        profile_badge = (
            f"<span class='fund-meta-pill is-profile'>{html.escape(profile_labels[profile_type], quote=True)}</span>"
            if profile_type in profile_labels
            else ""
        )

        score_text = f"{round(score_num)}/100" if score_num is not None else "N/A"
        conf_text = (
            f"{conf_tier} confidence ({round(conf_num)}% coverage)"
            if conf_num is not None
            else f"{conf_tier} confidence"
        )

        sections: List[str] = []

        # 1. Header strip
        sections.append(
            "<div class='fund-detail-header'>"
            "<div class='fund-detail-score-group'>"
            f"<span class='fund-detail-score'>{html.escape(score_text, quote=True)}</span>"
            f"{self.heatmap(label)}"
            "</div>"
            "<div class='fund-detail-meta'>"
            f"<span class='fund-meta-pill'>{html.escape(sector, quote=True)}</span>"
            f"{profile_badge}"
            f"<span class='fund-meta-pill is-conf conf-{conf_tier.lower()}'>{html.escape(conf_text, quote=True)}</span>"
            "</div>"
            "</div>"
        )

        # 2. Risk flags strip (if any)
        risk_flags = report.get("risk_flags") if isinstance(report.get("risk_flags"), list) else []
        if risk_flags:
            flag_pills: List[str] = []
            for rf in risk_flags:
                if not isinstance(rf, dict):
                    continue
                sev = html.escape(str(rf.get("severity") or "medium").lower(), quote=True)
                lbl = html.escape(str(rf.get("label") or rf.get("code") or ""), quote=True)
                det = html.escape(str(rf.get("detail") or ""), quote=True)
                if lbl:
                    flag_pills.append(
                        f"<span class='fund-risk-pill sev-{sev}' title='{det}'>⚠ {lbl}</span>"
                    )
            if flag_pills:
                sections.append(
                    f"<div class='fund-risk-strip'>{''.join(flag_pills)}</div>"
                )

        # 3. 5-Pillar Grid
        pillars = report.get("pillars") if isinstance(report.get("pillars"), dict) else {}
        pillar_order = ("valuation", "profitability", "cash_flow", "growth", "balance_sheet")
        pillar_cards: List[str] = []
        all_metrics: List[Dict[str, Any]] = []

        for pkey in pillar_order:
            p = pillars.get(pkey)
            if not isinstance(p, dict):
                continue
            p_label = str(p.get("label") or pkey.replace("_", " ").title())
            p_has = bool(p.get("has_data"))
            p_score = float(p["score"]) if p_has and isinstance(p.get("score"), (int, float)) else None
            p_weight = float(p.get("weight") or 0.0)
            p_summary = str(p.get("summary") or "")
            tone = self._fund_score_tone(p_score)
            bar_width = max(0, min(100, round(p_score))) if p_score is not None else 0
            score_display = f"{round(p_score)}" if p_score is not None else "—"

            pillar_cards.append(
                "<div class='fund-pillar-card'>"
                "<div class='fund-pillar-top'>"
                f"<span class='fund-pillar-name'>{html.escape(p_label, quote=True)}</span>"
                f"<span class='fund-pillar-weight'>{round(p_weight * 100)}%</span>"
                "</div>"
                "<div class='fund-pillar-score-row'>"
                f"<span class='fund-pillar-score tone-{tone}'>{score_display}</span>"
                "<div class='fund-pillar-bar-track'>"
                f"<div class='fund-pillar-bar tone-{tone}' style='width:{bar_width}%'></div>"
                "</div>"
                "</div>"
                f"<p class='fund-pillar-summary'>{html.escape(p_summary, quote=True)}</p>"
                "</div>"
            )
            for m in p.get("metrics") or []:
                if isinstance(m, dict):
                    all_metrics.append({**m, "_pillar_label": p_label})

        if pillar_cards:
            sections.append(
                "<div class='fund-detail-section'>"
                "<div class='tech-detail-heading'>5-Pillar Fundamental Breakdown</div>"
                f"<div class='fund-pillars-grid'>{''.join(pillar_cards)}</div>"
                "</div>"
            )

        # 4. Horizon Fundamental Breakdown (3M vs 6-12M)
        horizons = report.get("horizons") if isinstance(report.get("horizons"), dict) else {}
        h_cards: List[str] = []
        for h_key, h_title in (("medium", "3M Medium Fundamental"), ("long", "6–12M Long Fundamental")):
            h_obj = horizons.get(h_key)
            if not isinstance(h_obj, dict):
                continue
            h_score = h_obj.get("score")
            h_label = str(h_obj.get("label") or "N/A")
            h_summary = str(h_obj.get("summary") or "")
            h_score_txt = f"{round(float(h_score))}/100" if isinstance(h_score, (int, float)) else "N/A"
            h_cards.append(
                "<div class='tech-horizon-card'>"
                "<div class='tech-horizon-card-top'>"
                f"<span class='tech-horizon-name'>{html.escape(h_title, quote=True)}</span>"
                f"<span class='tech-horizon-score'>{html.escape(h_score_txt, quote=True)}</span>"
                "</div>"
                f"<div class='tech-horizon-badge-wrap'>{self.heatmap(h_label)}</div>"
                f"<p class='tech-horizon-summary'>{html.escape(h_summary or 'No summary available.', quote=True)}</p>"
                "</div>"
            )
        if h_cards:
            sections.append(
                "<div class='fund-detail-section'>"
                "<div class='tech-detail-heading'>Horizon Fundamental Sub-Scores</div>"
                f"<div class='fund-horizons-grid'>{''.join(h_cards)}</div>"
                "</div>"
            )

        # 5. Key Metrics Table
        if all_metrics:
            has_peer = any(m.get("peer_median") is not None for m in all_metrics)
            metric_rows: List[str] = []
            for m in all_metrics:
                m_lbl = str(m.get("label") or m.get("key") or "")
                m_val = str(m.get("formatted_value") or "N/A")
                m_pillar = str(m.get("_pillar_label") or "")
                m_score = m.get("score")
                m_score_txt = f"{round(float(m_score))}" if isinstance(m_score, (int, float)) else "—"
                m_status = html.escape(str(m.get("status") or "neutral"), quote=True)
                peer_cell = ""
                if has_peer:
                    pm = m.get("peer_median")
                    pm_txt = f"{float(pm):.1f}x" if isinstance(pm, (int, float)) else "—"
                    peer_cell = f"<td class='num'>{html.escape(pm_txt, quote=True)}</td>"
                metric_rows.append(
                    "<tr>"
                    f"<td>{self.add_tooltips(html.escape(m_lbl, quote=True))}</td>"
                    f"<td><span class='fund-table-pillar'>{html.escape(m_pillar, quote=True)}</span></td>"
                    f"<td class='num'><strong>{html.escape(m_val, quote=True)}</strong></td>"
                    f"{peer_cell}"
                    f"<td class='num'><span class='fund-metric-score status-{m_status}'>{m_score_txt}</span></td>"
                    "</tr>"
                )
            peer_th = "<th class='num'>Peer Med</th>" if has_peer else ""
            sections.append(
                "<div class='fund-detail-section'>"
                "<div class='tech-detail-heading'>Scored Fundamental Metrics</div>"
                "<div class='detail-table-wrap'>"
                "<table class='tech-detail-table fund-metrics-table'>"
                f"<thead><tr><th>Metric</th><th>Pillar</th><th class='num'>Value</th>{peer_th}<th class='num'>Score</th></tr></thead>"
                f"<tbody>{''.join(metric_rows)}</tbody>"
                "</table>"
                "</div>"
                "</div>"
            )

        # 6. Strengths & Concerns
        strengths = [str(s).strip() for s in (report.get("strengths") or []) if str(s).strip()][:4]
        concerns = [str(c).strip() for c in (report.get("concerns") or []) if str(c).strip()][:4]
        if strengths or concerns:
            s_items = (
                "".join(f"<li>{html.escape(s, quote=True)}</li>" for s in strengths)
                if strengths
                else "<li class='tech-driver-empty'>No standout fundamental strengths flagged.</li>"
            )
            c_items = (
                "".join(f"<li>{html.escape(c, quote=True)}</li>" for c in concerns)
                if concerns
                else "<li class='tech-driver-empty'>No major fundamental concerns flagged.</li>"
            )
            sections.append(
                "<div class='fund-detail-section'>"
                "<div class='tech-detail-heading'>Key Fundamental Drivers</div>"
                "<div class='tech-drivers-grid'>"
                "<div class='tech-drivers-col bullish'>"
                "<div class='tech-drivers-title'>Strengths</div>"
                f"<ul class='tech-drivers-list'>{s_items}</ul>"
                "</div>"
                "<div class='tech-drivers-col bearish'>"
                "<div class='tech-drivers-title'>Concerns &amp; Risks</div>"
                f"<ul class='tech-drivers-list'>{c_items}</ul>"
                "</div>"
                "</div>"
                "</div>"
            )

        data_notes = [str(n).strip() for n in (report.get("data_notes") or []) if str(n).strip()]
        if data_notes:
            sections.append(
                f"<p class='tech-data-notes'>{html.escape(' · '.join(data_notes), quote=True)}</p>"
            )
        sections.append(f"<p class='tech-edu-note'>{html.escape(RULES_DISCLAIMER, quote=True)}</p>")

        return f"<div class='fund-detail-panel'>{''.join(sections)}</div>"
