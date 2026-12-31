"""Technical setup strip, chart levels, and technical detail panel mixin."""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Tuple

from .constants import TECHNICAL_LEVELS_DISCLAIMER


class FormattingTechnicalMixin:
    """Render structured technical setup summary, chart overlay levels, and detail tab."""

    @staticmethod
    def _extract_technical_report(analysis: Any) -> Optional[Dict[str, Any]]:
        """Extract the structured technical_report dict when has_data is truthy."""
        report = getattr(analysis, "technical_report", None)
        if not isinstance(report, dict):
            recs = getattr(analysis, "recommendations", None)
            if isinstance(recs, dict):
                cand = recs.get("technical_report")
                if isinstance(cand, dict):
                    report = cand
        if not isinstance(report, dict) or not report.get("has_data"):
            return None
        return report

    @classmethod
    def _extract_chart_levels(cls, technical_report: Any) -> Dict[str, float]:
        """Build numeric chart overlay levels dict (only positive finite floats)."""
        if not isinstance(technical_report, dict) or not technical_report.get("has_data"):
            return {}
        levels = technical_report.get("levels")
        if not isinstance(levels, dict):
            return {}

        out: Dict[str, float] = {}

        def _put(key: str, raw_val: Any) -> None:
            num = cls._as_finite_float(raw_val)
            if num is not None and num > 0:
                out[key] = round(num, 4)

        supports = levels.get("supports")
        if isinstance(supports, list) and supports and isinstance(supports[0], dict):
            _put("support", supports[0].get("price"))

        resistances = levels.get("resistances")
        if isinstance(resistances, list) and resistances and isinstance(resistances[0], dict):
            _put("resistance", resistances[0].get("price"))

        inv = levels.get("invalidation_level")
        if isinstance(inv, dict):
            _put("invalidation", inv.get("price"))

        mas = levels.get("moving_averages")
        if isinstance(mas, dict):
            sma50 = mas.get("SMA50")
            if isinstance(sma50, dict):
                _put("sma50", sma50.get("value"))
            sma200 = mas.get("SMA200")
            if isinstance(sma200, dict):
                _put("sma200", sma200.get("value"))

        return out

    @classmethod
    def _format_rs_pill(cls, rs_obj: Any, fallback_benchmark: str = "") -> str:
        """Render a single compact relative-strength pill (e.g. 'vs SPY +4.2% (3M)')."""
        if not isinstance(rs_obj, dict):
            return ""
        benchmark = cls._clean_text(rs_obj.get("benchmark")) or cls._clean_text(fallback_benchmark)
        if not benchmark:
            return ""

        val = None
        window = ""
        for field_name, label in (("rs_3m", "3M"), ("rs_1m", "1M"), ("rs_6m", "6M")):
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
            f"vs {escaped_bench} {signed} ({window})"
            "</span>"
        )

    @classmethod
    def _normalize_patterns(cls, raw_patterns: Any) -> List[Dict[str, Any]]:
        """Return sanitized pattern dicts; fail open silently on missing or malformed input."""
        if not isinstance(raw_patterns, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        for item in raw_patterns:
            if not isinstance(item, dict):
                continue
            name = cls._clean_text(item.get("name"))
            if not name:
                continue
            bias_raw = cls._clean_text(item.get("bias")).lower()
            bias = bias_raw if bias_raw in ("bullish", "bearish", "neutral") else "neutral"
            strength_raw = cls._clean_text(item.get("strength")).lower()
            strength = strength_raw if strength_raw in ("emerging", "confirmed") else ""
            detail = cls._clean_text(item.get("detail"))
            ref_level = cls._as_finite_float(item.get("reference_level"))
            if ref_level is not None and ref_level <= 0:
                ref_level = None
            cleaned.append(
                {
                    "name": name,
                    "bias": bias,
                    "strength": strength,
                    "detail": detail,
                    "reference_level": ref_level,
                }
            )
        return cleaned

    @staticmethod
    def _format_pattern_badge(pattern: Dict[str, Any]) -> str:
        """Render a single XSS-safe semantic pattern badge pill."""
        name = pattern["name"]
        bias = pattern["bias"]
        strength = pattern["strength"]
        detail = pattern["detail"] or name
        bias_cls = {
            "bullish": "is-bullish",
            "bearish": "is-bearish",
            "neutral": "is-neutral",
        }.get(bias, "is-neutral")
        emerging_html = (
            ' <span class="tech-pattern-emerging">&middot; Emerging</span>'
            if strength == "emerging"
            else ""
        )
        return (
            f'<span class="tech-pattern-badge {bias_cls}" '
            f'title="{html.escape(detail, quote=True)}">'
            f"{html.escape(name, quote=True)}{emerging_html}"
            "</span>"
        )

    def _format_technical_setup(
        self,
        technical_report: Optional[Dict[str, Any]],
        card_uid: Optional[str] = None,
    ) -> str:
        """Render the scannable Technical Setup strip with regime, RS, takeaway, 4 levels, and risk flags."""
        if not isinstance(technical_report, dict) or not technical_report.get("has_data"):
            return ""

        regime = technical_report.get("regime") if isinstance(technical_report.get("regime"), dict) else {}
        levels = technical_report.get("levels") if isinstance(technical_report.get("levels"), dict) else {}
        indicators = technical_report.get("indicators") if isinstance(technical_report.get("indicators"), dict) else {}

        trend_regime = self._clean_text(regime.get("trend_regime")).lower()
        regime_class_map = {
            "uptrend": "regime-uptrend",
            "downtrend": "regime-downtrend",
            "range": "regime-range",
            "transition": "regime-transition",
        }
        regime_cls = regime_class_map.get(trend_regime, "regime-transition")
        setup_label = self._clean_text(technical_report.get("setup_label")) or (
            trend_regime.capitalize() if trend_regime else "Technical Setup"
        )
        escaped_setup = html.escape(setup_label, quote=True)

        rs_pills: List[str] = []
        spy_pill = self._format_rs_pill(indicators.get("rs_spy"), "SPY")
        if spy_pill:
            rs_pills.append(spy_pill)
        sector_etf = self._clean_text(indicators.get("sector_etf"))
        sector_pill = self._format_rs_pill(indicators.get("rs_sector"), sector_etf)
        if sector_pill:
            rs_pills.append(sector_pill)
        rs_html = f'<div class="tech-rs-pills">{"".join(rs_pills)}</div>' if rs_pills else ""

        takeaway = self._clean_text(technical_report.get("takeaway"))
        takeaway_html = (
            f'<p class="tech-takeaway">{html.escape(takeaway, quote=True)}</p>'
            if takeaway
            else ""
        )

        def _level_subtext(level_dict: Optional[Dict[str, Any]], empty_text: str) -> Tuple[str, str, str]:
            if not isinstance(level_dict, dict):
                return ("\u2014", empty_text, "")
            price_str = self._fmt_price_value(level_dict.get("price"))
            dist_pct = self._as_finite_float(level_dict.get("distance_pct"))
            dist_atr = self._as_finite_float(level_dict.get("distance_atr"))
            parts: List[str] = []
            if dist_pct is not None:
                parts.append(self._fmt_signed_pct(dist_pct, decimals=1))
            if dist_atr is not None:
                parts.append(self._fmt_atr_distance(dist_atr))
            sub = " \u00b7 ".join(parts) if parts else empty_text
            raw_title = self._clean_text(level_dict.get("label"))
            return (price_str, sub, raw_title)

        supports = levels.get("supports") if isinstance(levels.get("supports"), list) else []
        resistances = levels.get("resistances") if isinstance(levels.get("resistances"), list) else []
        nearest_sup = supports[0] if supports and isinstance(supports[0], dict) else None
        nearest_res = resistances[0] if resistances and isinstance(resistances[0], dict) else None
        inv_level = levels.get("invalidation_level") if isinstance(levels.get("invalidation_level"), dict) else None

        sup_val, sup_sub, sup_title = _level_subtext(nearest_sup, "No nearby floor")
        res_val, res_sub, res_title = _level_subtext(nearest_res, "No nearby cap")
        inv_val, inv_sub, inv_title = _level_subtext(inv_level, "Not defined")
        sup_title = f"Nearest support — {sup_title}" if sup_title else "Nearest support"
        res_title = f"Nearest resistance — {res_title}" if res_title else "Nearest resistance"
        inv_title = (
            f"Structure invalidation — {inv_title}"
            if inv_title
            else "Structure invalidation"
        )

        exp_1d = levels.get("expected_move_1d") if isinstance(levels.get("expected_move_1d"), dict) else None
        exp_1w = levels.get("expected_move_1w") if isinstance(levels.get("expected_move_1w"), dict) else None
        m1d = self._as_finite_float(exp_1d.get("move_pct")) if exp_1d else None
        m1w = self._as_finite_float(exp_1w.get("move_pct")) if exp_1w else None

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
            lo1d = self._as_finite_float(exp_1d.get("lower"))
            hi1d = self._as_finite_float(exp_1d.get("upper"))
            if lo1d is not None and hi1d is not None:
                exp_title_parts.append(f"1D range: ${lo1d:,.2f}\u2013${hi1d:,.2f}")
        if exp_1w:
            lo1w = self._as_finite_float(exp_1w.get("lower"))
            hi1w = self._as_finite_float(exp_1w.get("upper"))
            if lo1w is not None and hi1w is not None:
                exp_title_parts.append(f"1W range: ${lo1w:,.2f}\u2013${hi1w:,.2f}")
        exp_title_detail = " \u00b7 ".join(exp_title_parts)
        exp_title = (
            f"Expected range (ATR) — {exp_title_detail}"
            if exp_title_detail
            else "Expected range (ATR)"
        )

        def _tile(tile_cls: str, label: str, value: str, sub: str, title_text: str) -> str:
            title_attr = f' title="{html.escape(title_text, quote=True)}"' if title_text else ""
            return (
                f'<div class="tech-level-tile {tile_cls}"{title_attr}>'
                f'<span class="tech-level-label">{html.escape(label, quote=True)}</span>'
                f'<span class="tech-level-value">{html.escape(value, quote=True)}</span>'
                f'<span class="tech-level-sub">{html.escape(sub, quote=True)}</span>'
                "</div>"
            )

        levels_grid_html = (
            '<div class="tech-levels-grid">'
            f'{_tile("tile-support", "Support", sup_val, sup_sub, sup_title)}'
            f'{_tile("tile-resistance", "Resistance", res_val, res_sub, res_title)}'
            f'{_tile("tile-invalidation", "Invalidation", inv_val, inv_sub, inv_title)}'
            f'{_tile("tile-expected", "Expected Range", exp_val, exp_sub, exp_title)}'
            "</div>"
        )

        patterns = self._normalize_patterns(technical_report.get("patterns"))
        strip_patterns = patterns[:4]
        patterns_html = (
            '<div class="tech-patterns-row" aria-label="Detected chart and price-action patterns">'
            '<span class="tech-patterns-label">PATTERNS</span>'
            f'{"".join(self._format_pattern_badge(p) for p in strip_patterns)}'
            "</div>"
            if strip_patterns
            else ""
        )

        raw_flags = regime.get("risk_flags") if isinstance(regime.get("risk_flags"), list) else []
        flag_badges: List[str] = []
        for flag in raw_flags:
            if len(flag_badges) >= 4:
                break
            if not isinstance(flag, dict):
                continue
            flabel = self._clean_text(flag.get("label"))
            if not flabel:
                continue
            fdetail = self._clean_text(flag.get("detail")) or flabel
            sev = self._clean_text(flag.get("severity")).lower()
            sev_cls = {
                "warning": "severity-warning",
                "caution": "severity-caution",
                "info": "severity-info",
            }.get(sev, "severity-info")
            flag_badges.append(
                f'<span class="tech-risk-badge {sev_cls}" '
                f'title="{html.escape(fdetail, quote=True)}">'
                f"{html.escape(flabel, quote=True)}"
                "</span>"
            )
        risk_html = (
            f'<div class="tech-risk-row" aria-label="Technical risk and timing flags">'
            f'{"".join(flag_badges)}'
            "</div>"
            if flag_badges
            else ""
        )

        return (
            '<section class="tech-setup-strip" aria-label="Technical setup summary">'
            '<div class="tech-setup-header">'
            '<div class="tech-setup-header-left">'
            '<span class="tech-setup-kicker">Technical Setup</span>'
            f'<span class="tech-regime-badge {regime_cls}">{escaped_setup}</span>'
            "</div>"
            f"{rs_html}"
            "</div>"
            f"{takeaway_html}"
            f"{levels_grid_html}"
            f"{patterns_html}"
            f"{risk_html}"
            "</section>"
        )

    def _format_technical_detail_panel(self, technical_report: Dict[str, Any]) -> str:
        """Render the collapsible Technical detail tab content."""
        levels = technical_report.get("levels") if isinstance(technical_report.get("levels"), dict) else {}
        horizons = technical_report.get("horizons") if isinstance(technical_report.get("horizons"), dict) else {}
        bullish = technical_report.get("bullish_drivers") if isinstance(technical_report.get("bullish_drivers"), list) else []
        bearish = technical_report.get("bearish_drivers") if isinstance(technical_report.get("bearish_drivers"), list) else []
        data_notes = technical_report.get("data_notes") if isinstance(technical_report.get("data_notes"), list) else []

        sections: List[str] = []

        patterns = self._normalize_patterns(technical_report.get("patterns"))
        if patterns:
            pattern_items: List[str] = []
            for pat in patterns:
                badge_html = self._format_pattern_badge(pat)
                ref_val = pat["reference_level"]
                ref_html = (
                    f'<span class="tech-pattern-ref">Ref {html.escape(self._fmt_price_value(ref_val), quote=True)}</span>'
                    if ref_val is not None
                    else ""
                )
                detail_text = pat["detail"]
                detail_html = (
                    f"<p class='tech-pattern-detail-text'>{html.escape(detail_text, quote=True)}</p>"
                    if detail_text
                    else ""
                )
                pattern_items.append(
                    "<li class='tech-pattern-detail-item'>"
                    "<div class='tech-pattern-detail-head'>"
                    f"{badge_html}{ref_html}"
                    "</div>"
                    f"{detail_html}"
                    "</li>"
                )
            sections.append(
                "<div class='tech-detail-section'>"
                "<div class='tech-detail-heading'>Detected Patterns</div>"
                f"<ul class='tech-patterns-detail-list'>{''.join(pattern_items)}</ul>"
                "</div>"
            )

        supports = [s for s in (levels.get("supports") or [])[:3] if isinstance(s, dict)]
        resistances = [r for r in (levels.get("resistances") or [])[:3] if isinstance(r, dict)]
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

        mas = levels.get("moving_averages") if isinstance(levels.get("moving_averages"), dict) else {}
        ma_rows: List[str] = []
        for ma_key in ("SMA20", "EMA20", "SMA50", "SMA200"):
            ma = mas.get(ma_key)
            if not isinstance(ma, dict):
                continue
            val = self._as_finite_float(ma.get("value"))
            dist = self._as_finite_float(ma.get("distance_pct"))
            slope = self._as_finite_float(ma.get("slope_pct"))
            above = ma.get("above")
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

        horizon_cards: List[str] = []
        for h_key, h_title in (("short", "1W Short"), ("medium", "3M Medium"), ("long", "6\u201312M Long")):
            h_obj = horizons.get(h_key)
            if not isinstance(h_obj, dict):
                continue
            h_score = self._as_finite_float(h_obj.get("score"))
            h_label = self._clean_text(h_obj.get("label")) or "N/A"
            h_summary = self._clean_text(h_obj.get("summary"))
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

        clean_bull = [self._clean_text(d) for d in bullish if self._clean_text(d)][:5]
        clean_bear = [self._clean_text(d) for d in bearish if self._clean_text(d)][:5]
        if clean_bull or clean_bear:
            bull_items = (
                "".join(f"<li>{html.escape(d, quote=True)}</li>" for d in clean_bull)
                if clean_bull
                else "<li class='tech-driver-empty'>No notable bullish technical drivers.</li>"
            )
            bear_items = (
                "".join(f"<li>{html.escape(d, quote=True)}</li>" for d in clean_bear)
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
