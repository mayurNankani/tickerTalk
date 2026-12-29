"""Market-pulse formatting, compliance framing, and backdrop helpers."""
from __future__ import annotations

import html
import logging
from typing import Any, Dict, List

from .patterns import (
    _IMPERATIVE_DIRECTIVE_RE,
    _MARKET_DISCLAIMER,
    _SHORTING_INTENT_RE,
)

logger = logging.getLogger(__name__)


class AgentMarketPulseFormatMixin:
    """Mixin providing market-pulse LLM/deterministic formatting and compliance framing."""

    @staticmethod
    def _build_market_pulse_llm_context(payload: Dict[str, Any], focus: str) -> str:
        """Build a compact, strictly factual plain-text summary for 1-shot LLM synthesis."""
        lines: List[str] = [f"Focus: {focus}"]

        sess = payload.get("session") or {}
        if sess:
            sess_line = f"Session: {sess.get('label', 'Unknown')} ({sess.get('state', '')}) as of {sess.get('as_of_et', '')}"
            if sess.get("last_completed_session_date"):
                sess_line += f" | Last completed session: {sess['last_completed_session_date']}"
            if sess.get("delay_note"):
                sess_line += f" | Note: {sess['delay_note']}"
            lines.append(sess_line)

        posture = payload.get("posture") or {}
        if posture:
            lines.append(
                f"Regime Posture: {posture.get('regime_label', 'Mixed / Cautious')} "
                f"(pill: {posture.get('pill_label', 'Cautious')})"
            )
            if posture.get("supporting_signals"):
                lines.append("Supporting signals: " + " ; ".join(posture["supporting_signals"]))
            if posture.get("cautionary_signals"):
                lines.append("Cautionary signals: " + " ; ".join(posture["cautionary_signals"]))

        indices = payload.get("indices") or []
        if indices:
            idx_bits = []
            for item in indices:
                px = item.get("price")
                chg = item.get("change_pct")
                px_s = f"{px:,.2f}" if isinstance(px, (int, float)) else "N/A"
                chg_s = f"{chg:+.2f}%" if isinstance(chg, (int, float)) else "N/A"
                idx_bits.append(f"{item.get('name', item.get('symbol'))}: {px_s} ({chg_s})")
            lines.append("Indices: " + " | ".join(idx_bits))

        vr = payload.get("volatility_rates") or {}
        if vr:
            vr_bits = []
            if vr.get("vix_level") is not None:
                vix_chg = vr.get("vix_change_pct")
                vix_chg_s = f" ({vix_chg:+.1f}%)" if isinstance(vix_chg, (int, float)) else ""
                vr_bits.append(f"VIX: {vr['vix_level']:.2f}{vix_chg_s} [{vr.get('vix_band', '')}]")
            if vr.get("tnx_yield_pct") is not None:
                bps = vr.get("tnx_change_bps")
                bps_s = f" ({bps:+.1f} bps)" if isinstance(bps, (int, float)) else ""
                vr_bits.append(f"10Y Yield: {vr['tnx_yield_pct']:.2f}%{bps_s}")
            if vr_bits:
                lines.append("Volatility & Rates: " + " | ".join(vr_bits))

        vol = payload.get("volume") or {}
        if vol:
            paced = vol.get("composite_paced_rvol")
            raw_rv = vol.get("composite_raw_rvol")
            band = vol.get("band", "Unavailable")
            dir_ctx = vol.get("direction_context", "")
            vol_str = f"Composite ETF Volume (SPY/QQQ/IWM): band={band}"
            if isinstance(paced, (int, float)):
                vol_str += f", paced_rvol={paced:.2f}x"
            if isinstance(raw_rv, (int, float)):
                vol_str += f", raw_rvol={raw_rv:.2f}x"
            if dir_ctx:
                vol_str += f" ({dir_ctx})"
            if vol.get("caveat"):
                vol_str += f" | Caveat: {vol['caveat']}"
            lines.append(vol_str)
            comp_bits = []
            for comp in vol.get("components") or []:
                c_paced = comp.get("paced_rvol")
                c_raw = comp.get("raw_rvol")
                c_chg = comp.get("change_pct")
                rv_s = (
                    f"{c_paced:.2f}x paced"
                    if isinstance(c_paced, (int, float))
                    else (f"{c_raw:.2f}x raw" if isinstance(c_raw, (int, float)) else "N/A")
                )
                chg_s = f"{c_chg:+.2f}%" if isinstance(c_chg, (int, float)) else "N/A"
                comp_bits.append(f"{comp.get('symbol')}: {chg_s}, {rv_s} ({comp.get('band', '')})")
            if comp_bits:
                lines.append("ETF Volume Breakdown: " + " | ".join(comp_bits))

        sb = payload.get("sector_breadth") or {}
        if sb and sb.get("total_count"):
            leaders = ", ".join(
                f"{s.get('sector')} ({s.get('symbol')} {s.get('change_pct'):+.2f}%)"
                for s in (sb.get("leaders") or [])
                if isinstance(s.get("change_pct"), (int, float))
            )
            laggards = ", ".join(
                f"{s.get('sector')} ({s.get('symbol')} {s.get('change_pct'):+.2f}%)"
                for s in (sb.get("laggards") or [])
                if isinstance(s.get("change_pct"), (int, float))
            )
            sb_line = (
                f"Sector Breadth: {sb.get('advancing_count')}/{sb.get('total_count')} green | "
                f"Tilt: {sb.get('rotation_tilt', 'N/A')}"
            )
            if leaders:
                sb_line += f" | Leaders: {leaders}"
            if laggards:
                sb_line += f" | Laggards: {laggards}"
            if isinstance(sb.get("rsp_spy_spread_pct"), (int, float)):
                sb_line += f" | RSP vs SPY spread: {sb['rsp_spy_spread_pct']:+.2f}%"
            lines.append(sb_line)

        headlines = payload.get("headlines") or []
        if headlines:
            hl_bits = [f"{h.get('headline', '')} ({h.get('source', '')})" for h in headlines[:3] if h.get("headline")]
            if hl_bits:
                lines.append("Top Headlines: " + " | ".join(hl_bits))

        return "\n".join(lines)

    @staticmethod
    def _build_deterministic_market_pulse_reply(
        payload: Dict[str, Any],
        focus: str,
        user_message: str,
    ) -> str:
        """Grounded deterministic HTML fallback when LLM is unavailable or returns transient error."""
        sess = payload.get("session") or {}
        posture = payload.get("posture") or {}
        indices = payload.get("indices") or []
        vol = payload.get("volume") or {}
        vr = payload.get("volatility_rates") or {}
        sb = payload.get("sector_breadth") or {}

        bullets: List[str] = []
        sess_label = html.escape(str(sess.get("label") or "US Market"))
        as_of = html.escape(str(sess.get("as_of_et") or ""))
        regime_label = html.escape(str(posture.get("regime_label") or "Mixed / Cautious"))
        last_date = html.escape(str(sess.get("last_completed_session_date") or ""))

        if focus == "volume":
            paced = vol.get("composite_paced_rvol")
            raw_rv = vol.get("composite_raw_rvol")
            band = html.escape(str(vol.get("band") or "Unavailable"))
            dir_ctx = html.escape(str(vol.get("direction_context") or ""))
            if isinstance(paced, (int, float)):
                bullets.append(
                    f"<li><b>Participation ({sess_label} · {as_of}):</b> Composite liquid ETF volume "
                    f"(SPY/QQQ/IWM) is pacing at <b>{paced:.2f}x</b> the 20-day completed average "
                    f"(<b>{band}</b>{(' ' + dir_ctx) if dir_ctx else ''}).</li>"
                )
            elif isinstance(raw_rv, (int, float)):
                bullets.append(
                    f"<li><b>Participation ({sess_label} · {as_of}):</b> Raw ETF volume stands at "
                    f"<b>{raw_rv:.2f}x</b> of the 20-day average (<b>{band}</b>).</li>"
                )
            else:
                bullets.append(
                    f"<li><b>Participation ({sess_label} · {as_of}):</b> Volume status is currently <b>{band}</b>.</li>"
                )

            comp_parts = []
            for comp in vol.get("components") or []:
                sym = html.escape(str(comp.get("symbol") or ""))
                c_paced = comp.get("paced_rvol")
                c_raw = comp.get("raw_rvol")
                c_chg = comp.get("change_pct")
                rv_txt = (
                    f"{c_paced:.2f}x"
                    if isinstance(c_paced, (int, float))
                    else (f"{c_raw:.2f}x raw" if isinstance(c_raw, (int, float)) else "N/A")
                )
                chg_txt = f"{c_chg:+.2f}%" if isinstance(c_chg, (int, float)) else "N/A"
                comp_parts.append(f"{sym} {chg_txt} ({rv_txt})")
            if comp_parts:
                bullets.append(f"<li><b>ETF Breakdown:</b> {' · '.join(comp_parts)}.</li>")
            if vol.get("caveat"):
                bullets.append(f"<li><b>Session Context:</b> {html.escape(str(vol['caveat']))}</li>")

        elif focus == "sectors":
            if sb and sb.get("total_count"):
                leaders = ", ".join(
                    f"{html.escape(str(s.get('sector')))} ({html.escape(str(s.get('symbol')))} {s.get('change_pct'):+.2f}%)"
                    for s in (sb.get("leaders") or [])
                    if isinstance(s.get("change_pct"), (int, float))
                )
                laggards = ", ".join(
                    f"{html.escape(str(s.get('sector')))} ({html.escape(str(s.get('symbol')))} {s.get('change_pct'):+.2f}%)"
                    for s in (sb.get("laggards") or [])
                    if isinstance(s.get("change_pct"), (int, float))
                )
                bullets.append(
                    f"<li><b>Sector Breadth ({sess_label} · {as_of}):</b> "
                    f"<b>{sb.get('advancing_count')}/{sb.get('total_count')}</b> SPDR sectors are advancing "
                    f"with a <b>{html.escape(str(sb.get('rotation_tilt') or 'Balanced'))}</b> tilt.</li>"
                )
                if leaders or laggards:
                    bullets.append(
                        f"<li><b>Leaders & Laggards:</b> Leading: {leaders or 'N/A'} · Lagging: {laggards or 'N/A'}.</li>"
                    )
                if isinstance(sb.get("rsp_spy_spread_pct"), (int, float)):
                    spread = sb["rsp_spy_spread_pct"]
                    interp = "broader participation beyond mega-caps" if spread >= 0 else "narrower mega-cap leadership"
                    bullets.append(
                        f"<li><b>Equal-Weight Check (RSP vs SPY):</b> Spread is <b>{spread:+.2f}%</b>, pointing to {interp}.</li>"
                    )
            else:
                bullets.append(
                    f"<li><b>Sector Breadth ({sess_label} · {as_of}):</b> Sector ETF data is temporarily unavailable.</li>"
                )

        elif focus == "posture":
            supp = posture.get("supporting_signals") or []
            caut = posture.get("cautionary_signals") or []
            bullets.append(
                f"<li><b>Regime Posture ({sess_label} · {as_of}):</b> Current US market conditions read as "
                f"<b>{regime_label}</b> based on trend, breadth, volatility/rates, and ETF volume.</li>"
            )
            if supp:
                bullets.append(f"<li><b>Supporting Signals:</b> {html.escape(str(supp[0]))}</li>")
            if caut:
                bullets.append(f"<li><b>Cautionary Signals:</b> {html.escape(str(caut[0]))}</li>")
            bullets.append(
                "<li><b>Horizon Distinction:</b> Short-term tactical trading (intraday/days) is far more "
                "sensitive to VIX swings, rates, and volume confirmation than long-term investing (months/years), "
                "which relies on time horizon and diversification rather than single-day timing.</li>"
            )
            if _SHORTING_INTENT_RE.search(user_message or ""):
                bullets.append(
                    "<li><b>Short-Selling Risk:</b> Short positions carry asymmetric risk — theoretical "
                    "downside is unlimited, and sharp short-covering rallies or squeezes can occur rapidly, "
                    "especially when VIX is elevated or the primary trend remains upward.</li>"
                )

        else:
            # Default: pulse
            idx_bits = []
            for item in indices:
                chg = item.get("change_pct")
                px = item.get("price")
                if isinstance(px, (int, float)) and isinstance(chg, (int, float)):
                    idx_bits.append(f"{html.escape(str(item.get('name')))} {px:,.2f} ({chg:+.2f}%)")
            session_suffix = f" (last completed session: {last_date})" if (not sess.get("is_open") and last_date) else ""
            bullets.append(
                f"<li><b>Market Snapshot ({sess_label} · {as_of}{session_suffix}):</b> "
                f"Regime reads <b>{regime_label}</b>. "
                + ("; ".join(idx_bits) + "." if idx_bits else "")
                + "</li>"
            )
            vix_bits = []
            if vr.get("vix_level") is not None:
                vix_bits.append(f"VIX at <b>{vr['vix_level']:.2f}</b> ({html.escape(str(vr.get('vix_band', '')) )})")
            if vr.get("tnx_yield_pct") is not None:
                bps = vr.get("tnx_change_bps")
                bps_s = f" ({bps:+.1f} bps)" if isinstance(bps, (int, float)) else ""
                vix_bits.append(f"10Y yield at <b>{vr['tnx_yield_pct']:.2f}%</b>{bps_s}")
            if vol.get("composite_paced_rvol") is not None:
                vix_bits.append(
                    f"ETF volume pacing <b>{vol['composite_paced_rvol']:.2f}x</b> ({html.escape(str(vol.get('band', '')))})"
                )
            elif vol.get("band") and vol.get("band") != "Unavailable":
                vix_bits.append(f"ETF volume: <b>{html.escape(str(vol['band']))}</b>")
            if vix_bits:
                bullets.append(f"<li><b>Volatility, Rates & Volume:</b> {' · '.join(vix_bits)}.</li>")
            if sb and sb.get("total_count"):
                bullets.append(
                    f"<li><b>Breadth:</b> <b>{sb.get('advancing_count')}/{sb.get('total_count')}</b> SPDR sectors advancing "
                    f"({html.escape(str(sb.get('rotation_tilt') or 'Balanced'))}).</li>"
                )

        body = f"<ul>{''.join(bullets)}</ul>"
        if focus == "posture" or _SHORTING_INTENT_RE.search(user_message or ""):
            body += f"<br><small>{_MARKET_DISCLAIMER}</small>"
        return body

    @staticmethod
    def _ensure_market_compliance_framing(
        reply: str,
        payload: Dict[str, Any],
        focus: str,
        user_message: str,
    ) -> str:
        """Enforce non-directive framing, horizon separation, and short-risk callouts."""
        cleaned = _IMPERATIVE_DIRECTIVE_RE.sub("", (reply or "").strip()).strip()
        if not cleaned:
            cleaned = AgentService._build_deterministic_market_pulse_reply(payload, focus, user_message)

        asks_short = bool(_SHORTING_INTENT_RE.search(user_message or ""))
        needs_directional_guard = focus == "posture" or asks_short
        if not needs_directional_guard:
            return cleaned

        lowered = cleaned.lower()
        additions: List[str] = []

        if not any(term in lowered for term in ("short-term", "short term", "long-term", "long term", "tactical")):
            additions.append(
                "<b>Horizon note:</b> Short-term tactical trading (intraday/days) is driven by volatility, "
                "breadth, and volume confirmation, whereas long-term investing (months/years) depends on "
                "time horizon and diversification rather than single-day timing."
            )

        if asks_short and not any(
            term in lowered for term in ("squeeze", "short-covering", "short covering", "asymmetric", "unlimited")
        ):
            additions.append(
                "<b>Short-selling risk:</b> Shorting carries asymmetric risk (unlimited theoretical downside) "
                "and exposure to sharp short-covering rallies or squeezes, especially in elevated-VIX or uptrending regimes."
            )

        if additions:
            cleaned = cleaned + "<br><br>" + "<br>".join(additions)

        if "not personalized" not in cleaned.lower() and "educational" not in cleaned.lower():
            cleaned = cleaned + f"<br><small>{_MARKET_DISCLAIMER}</small>"

        return cleaned

    def _fetch_market_backdrop_line(self) -> str:
        """Fail-open helper returning a 1-line broad-market summary for contextual stock replies."""
        try:
            stock_svc = getattr(self.executor, "stock_service", None)
            if stock_svc is None or not hasattr(stock_svc, "get_market_pulse"):
                return ""
            report = stock_svc.get_market_pulse()
            if report is not None and hasattr(report, "to_one_line_backdrop"):
                return (report.to_one_line_backdrop() or "").strip()
        except Exception as exc:
            logger.debug("Market backdrop pre-fetch failed: %s", exc)
        return ""

    @staticmethod
    def _append_market_backdrop_if_missing(reply: str, backdrop_line: str) -> str:
        """Guarantee the 1-line broad-market backdrop is visible in bare-buy stock replies."""
        if not backdrop_line:
            return reply
        lowered = (reply or "").lower()
        if "broad market backdrop" in lowered or ("vix" in lowered and "s&p 500" in lowered):
            return reply
        return f"{reply}<br><br><b>Broad Market Context:</b> {html.escape(backdrop_line)}"
