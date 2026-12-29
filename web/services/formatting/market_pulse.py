"""Market Pulse card HTML formatting mixin."""

from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

from .constants import MARKET_PULSE_DISCLAIMER


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


class FormattingMarketPulseMixin:
    """Render compact US broad-market Market Pulse cards."""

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

    def _mp_header_html(self, pulse: Dict[str, Any]) -> str:
        """Build header bar with market status pill, regime pill, and timestamp/delay metadata."""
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
                status_mod = (
                    "mp-status-pill--open"
                    if session.get("is_open") is True
                    else "mp-status-pill--closed"
                )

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
                "<span class='mp-status-dot' aria-hidden='true'></span>"
                f"{_esc(status_label)}"
                "</span>"
            )

        if posture:
            pill_label = (
                self._clean_text(posture.get("pill_label"))
                or self._clean_text(posture.get("regime_label"))
            )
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

        if not (header_pills or ts_html):
            return ""
        pills_html = (
            f"<div class='mp-header-pills'>{''.join(header_pills)}</div>"
            if header_pills
            else ""
        )
        return f"<div class='mp-header'>{pills_html}{ts_html}</div>"

    def _mp_indices_html(self, pulse: Dict[str, Any]) -> str:
        """Build up to 4 compact US index tiles."""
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
                    "</div>"
                )

        return f"<div class='mp-indices-grid'>{''.join(index_tiles)}</div>" if index_tiles else ""

    def _mp_metrics_html(self, pulse: Dict[str, Any]) -> str:
        """Build volatility (VIX), optional 10Y yield, and composite volume strip."""
        vr_raw = pulse.get("volatility_rates")
        vr = vr_raw if isinstance(vr_raw, dict) else {}
        vol_raw = pulse.get("volume")
        vol = vol_raw if isinstance(vol_raw, dict) else {}

        metric_tiles: List[str] = []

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

        return f"<div class='mp-metrics-strip'>{''.join(metric_tiles)}</div>" if metric_tiles else ""

    def _mp_breadth_html(self, pulse: Dict[str, Any]) -> str:
        """Build sector breadth summary row (advancing count, leaders, laggards, RSP vs SPY)."""
        sb_raw = pulse.get("sector_breadth")
        sb = sb_raw if isinstance(sb_raw, dict) else None
        if not sb:
            return ""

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
                        "</span>"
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
                "title='Equal-weight S&amp;P 500 (RSP) vs cap-weight (SPY) 1d spread'>"
                f"RSP vs SPY {_esc(spread_text)}"
                "</span>"
            )

        if not (breadth_parts or spread_html):
            return ""

        summary_html = (
            "<div class='mp-breadth-summary'>"
            f"{'<span class=\"mp-sep\" aria-hidden=\"true\">\u00b7</span>'.join(breadth_parts)}"
            "</div>"
            if breadth_parts
            else ""
        )
        return f"<div class='mp-breadth-row'>{summary_html}{spread_html}</div>"

    def _mp_footer_html(self, pulse: Dict[str, Any]) -> str:
        """Build educational disclaimer footer + optional unavailable sections note."""
        footer_parts: List[str] = [
            f"<span class='mp-disclaimer'>{_esc(MARKET_PULSE_DISCLAIMER)}</span>"
        ]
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
        return f"<div class='mp-footer'>{''.join(footer_parts)}</div>"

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

        sections = [
            part
            for part in (
                self._mp_header_html(pulse),
                self._mp_indices_html(pulse),
                self._mp_metrics_html(pulse),
                self._mp_breadth_html(pulse),
            )
            if part
        ]
        if not sections:
            return ""

        sections.append(self._mp_footer_html(pulse))
        return f"<div class='market-pulse-card'>{''.join(sections)}</div>"
