"""Horizon-detail and live technical-indicator context builders for AgentService."""
from __future__ import annotations

from typing import Any, Dict


class AgentIndicatorContextMixin:
    """Mixin building horizon-detail and technical-indicator context blocks for follow-up turns."""

    def _build_horizon_detail_context(self, user_message: str, ticker: str) -> str:
        """Fetch the last analyzed stock's recommendation data and inject horizon-specific follow-up context."""
        horizon = self._requested_horizon(user_message)
        if not horizon:
            return ''

        try:
            analysis = self.executor.stock_service.get_analysis(ticker, ticker)
            recs = getattr(analysis, 'recommendations', {}) or {}
            horizon_key = f'{horizon}_term'
            horizon_rec = recs.get(horizon_key) or {}
            if not horizon_rec:
                return ''

            horizon_labels = {
                'short': 'Short-term (1 week)',
                'medium': 'Medium-term (3 months)',
                'long': 'Long-term (6-12 months)',
            }
            lines = [
                f"[FOLLOW-UP CONTEXT for {ticker}]",
                f"The user is asking for more detail on the previous {horizon_labels.get(horizon, horizon)} outlook.",
                f"Previous rating: {horizon_rec.get('label', 'N/A')} | "
                f"Score: {'N/A' if horizon_rec.get('score') is None else horizon_rec['score']}",
            ]

            if horizon_rec.get('summary'):
                lines.append(f"Prior horizon rationale: {horizon_rec.get('summary')}")

            if horizon == 'short':
                tech = (recs.get('technical') or {}).get('summary')
                sent = (recs.get('sentiment') or {}).get('summary')
                if tech:
                    lines.append(f"Technical support: {tech}")
                if sent:
                    lines.append(f"Sentiment support: {sent}")
            elif horizon == 'medium':
                fund = (recs.get('fundamental') or {}).get('summary')
                tech = (recs.get('technical') or {}).get('summary')
                sent = (recs.get('sentiment') or {}).get('summary')
                if fund:
                    lines.append(f"Fundamental support: {fund}")
                if tech:
                    lines.append(f"Technical support: {tech}")
                if sent:
                    lines.append(f"Sentiment support: {sent}")
            else:
                fund = (recs.get('fundamental') or {}).get('summary')
                tech = (recs.get('technical') or {}).get('summary')
                if fund:
                    lines.append(f"Long-term fundamental support: {fund}")
                if tech:
                    lines.append(f"Structural trend support: {tech}")

            tech_brief = recs.get('technical_brief')
            if not isinstance(tech_brief, dict) and isinstance(recs.get('technical'), dict):
                tech_brief = recs['technical'].get('technical_brief')
            if isinstance(tech_brief, dict) and tech_brief.get('has_data'):
                reg = tech_brief.get('regime') or {}
                h_scores = tech_brief.get('horizon_scores') or {}
                lines.append(
                    f"Technical setup: {tech_brief.get('setup_label', 'N/A')} | "
                    f"Trend: {reg.get('trend', 'N/A')} | Volatility: {reg.get('volatility', 'N/A')} | "
                    f"Extension: {reg.get('extension', 'N/A')} | "
                    f"Horizon technical score ({horizon}): {h_scores.get(horizon, 'N/A')}"
                )
                supports = tech_brief.get('supports') or []
                resistances = tech_brief.get('resistances') or []
                if supports:
                    s0 = supports[0]
                    lines.append(
                        f"Nearest support: ${s0['price']:.2f} ({s0['distance_pct']:+.1f}%, {s0['label']})"
                    )
                if resistances:
                    r0 = resistances[0]
                    lines.append(
                        f"Nearest resistance: ${r0['price']:.2f} ({r0['distance_pct']:+.1f}%, {r0['label']})"
                    )
                inv = tech_brief.get('invalidation_level')
                if isinstance(inv, dict) and inv.get('price') is not None:
                    lines.append(
                        f"{inv.get('label', 'Technical structure invalidation')}: "
                        f"${inv['price']:.2f} ({inv.get('distance_pct', 0):+.1f}%)"
                    )
                flags = tech_brief.get('risk_flags') or []
                if flags:
                    flag_str = ", ".join(f.get('label', f.get('code', '')) for f in flags[:4])
                    lines.append(f"Active technical risk flags: {flag_str}")

            lines.append(
                "[Expand specifically on this horizon only. Reference the prior conclusion, explain what drives it, "
                "and add nuance about what could improve or weaken the outlook. Do NOT rerun or restate the entire full analysis card. "
                "Answer in 2-4 short paragraphs.]"
            )
            return "\n".join(lines)
        except Exception as exc:
            print(f"[Agent] Horizon detail context fetch failed for {ticker}: {exc}")
            return ''

    def _format_technical_setup_context(self, ticker: str, setup: Dict[str, Any]) -> str:
        """Format cached core/analysis/technical setup into grounded LLM context."""
        brief = setup.get("technical_brief")
        report = setup.get("technical_report")
        if not isinstance(brief, dict) or not brief.get("has_data"):
            return ""

        reg = brief.get("regime") or {}
        h_scores = brief.get("horizon_scores") or {}
        close = brief.get("close")
        price_str = f"${close:.2f}" if isinstance(close, (int, float)) else "N/A"
        lines = [
            f"[TECHNICAL DATA for {ticker}]",
            (
                f"Price: {price_str}  |  Setup: {brief.get('setup_label', 'N/A')}  |  "
                f"Score: {brief.get('score', 'N/A')} ({brief.get('label', 'N/A')})"
            ),
            (
                f"Regime — Trend: {reg.get('trend', 'N/A')} | Volatility: {reg.get('volatility', 'N/A')} | "
                f"Extension: {reg.get('extension', 'N/A')} | Market: {reg.get('market', 'N/A')}"
            ),
            (
                f"Horizon technical scores — Short (1W): {h_scores.get('short', 'N/A')} | "
                f"Medium (3M): {h_scores.get('medium', 'N/A')} | Long (6-12M): {h_scores.get('long', 'N/A')}"
            ),
        ]

        ind = report.get("indicators") if isinstance(report, dict) else None
        if isinstance(ind, dict):
            def _f(val: Any, spec: str = ".2f") -> str:
                return format(val, spec) if isinstance(val, (int, float)) else "N/A"

            macd_d = ind.get("macd") or {}
            adx_d = ind.get("adx") or {}
            bb_d = ind.get("bollinger") or {}
            vol_d = ind.get("volume") or {}
            lines.append(
                f"RSI(14): {_f(ind.get('rsi_14'))}  |  "
                f"MACD: {_f(macd_d.get('macd_line'), '.4f')} / Signal: {_f(macd_d.get('signal_line'), '.4f')} / "
                f"Hist: {_f(macd_d.get('histogram'), '.4f')} ({macd_d.get('histogram_direction', 'unknown')})"
            )
            lines.append(
                f"ADX(14): {_f(adx_d.get('adx'))} (+DI: {_f(adx_d.get('plus_di'))}, -DI: {_f(adx_d.get('minus_di'))})  |  "
                f"ATR(14): {_f(ind.get('atr_14'))} ({_f(ind.get('atr_pct'))}%)"
            )
            lines.append(
                f"Bollinger — Upper: {_f(bb_d.get('upper'))} | Mid: {_f(bb_d.get('middle'))} | "
                f"Lower: {_f(bb_d.get('lower'))} | %B: {_f(bb_d.get('percent_b'))}"
                + (" (squeeze)" if bb_d.get("is_squeeze") else "")
            )
            lines.append(
                f"Volume — RVOL: {_f(vol_d.get('rvol'))}x | OBV trend: {vol_d.get('obv_trend', 'unknown')} | "
                f"Up/Down ratio: {_f(vol_d.get('up_down_volume_ratio'))}x"
            )

        mas = brief.get("moving_averages") or {}
        if mas:
            ma_bits = []
            for key in ("SMA20", "EMA20", "SMA50", "SMA200"):
                m = mas.get(key)
                if isinstance(m, dict) and isinstance(m.get("value"), (int, float)):
                    side = "above" if m.get("above") else "below"
                    dist_p = m.get("distance_pct")
                    dist_a = m.get("distance_atr")
                    extra = f"{dist_p:+.1f}%" if isinstance(dist_p, (int, float)) else side
                    if isinstance(dist_a, (int, float)):
                        extra += f", {dist_a:+.1f} ATR"
                    ma_bits.append(f"{key} ${m['value']:.2f} ({extra})")
            if ma_bits:
                lines.append("Moving averages: " + " | ".join(ma_bits))

        supports = brief.get("supports") or []
        if supports:
            sup_str = "; ".join(
                f"${s['price']:.2f} ({s['distance_pct']:+.1f}%, {s['label']})" for s in supports[:3]
            )
            lines.append(f"Support levels: {sup_str}")

        resistances = brief.get("resistances") or []
        if resistances:
            res_str = "; ".join(
                f"${r['price']:.2f} ({r['distance_pct']:+.1f}%, {r['label']})" for r in resistances[:3]
            )
            lines.append(f"Resistance levels: {res_str}")

        exp = brief.get("expected_move") or {}
        em1d = exp.get("1d")
        em1w = exp.get("1w")
        if isinstance(em1d, dict) and isinstance(em1w, dict):
            lines.append(
                f"ATR expected move — 1D: ±${em1d['move_abs']:.2f} (±{em1d['move_pct']:.1f}%) | "
                f"1W: ±${em1w['move_abs']:.2f} (±{em1w['move_pct']:.1f}%)"
            )

        inv = brief.get("invalidation_level")
        if isinstance(inv, dict) and isinstance(inv.get("price"), (int, float)):
            lines.append(
                f"{inv.get('label', 'Technical structure invalidation')}: "
                f"${inv['price']:.2f} ({inv.get('distance_pct', 0):+.1f}%)"
            )

        rs = brief.get("relative_strength") or {}
        rs_spy = rs.get("spy")
        if isinstance(rs_spy, dict):
            rs_bits = []
            for lbl, key in (("1M", "rs_1m"), ("3M", "rs_3m"), ("6M", "rs_6m")):
                val = rs_spy.get(key)
                if isinstance(val, (int, float)):
                    rs_bits.append(f"{lbl} {val:+.1f}%")
            if rs_bits:
                lines.append("Relative strength vs SPY: " + ", ".join(rs_bits))

        flags = brief.get("risk_flags") or []
        if flags:
            lines.append(
                "Risk flags: "
                + "; ".join(f"{f.get('label', '')}: {f.get('detail', '')}" for f in flags[:4])
            )

        lines.append(
            "[Use these exact values in your explanation. Frame levels as historical/technical references "
            "(never personalized stop-loss or trade orders). Do NOT repeat the full analysis card. "
            "Answer in 2-3 short paragraphs: first explain what the indicator/level means, "
            "then what the current values show for this stock specifically.]"
        )
        return "\n".join(lines)

    def _build_indicator_context(self, user_message: str, ticker: str) -> str:
        """Fetch live technical values for *ticker* and return a context note
        scoped to the indicators mentioned in the question."""
        # Prefer the cached pure daily technical engine when stock_service is available.
        if self is not None:
            executor = getattr(self, "executor", None)
            stock_service = getattr(executor, "stock_service", None)
            if stock_service is not None and hasattr(stock_service, "get_technical_setup"):
                try:
                    setup = stock_service.get_technical_setup(ticker)
                    if isinstance(setup, dict):
                        formatted = self._format_technical_setup_context(ticker, setup)
                        if formatted:
                            return formatted
                except Exception as exc:
                    print(f"[Agent] Cached technical setup context failed for {ticker}: {exc}")

        try:
            from src.tools.base import is_finite
            from src.tools.technical_analysis import TechnicalAnalysis
            result = TechnicalAnalysis().analyze(ticker)
            if not result or not result.data:
                return ""
            d = result.data

            def _num(key: str, spec: str = ".2f") -> str:
                value = d.get(key)
                return format(value, spec) if is_finite(value) else "N/A"

            # Always include price + MACD block since it's the most common follow-up.
            price = f"${_num('current_price')}" if is_finite(d.get("current_price")) else "N/A"
            change = f"{_num('price_change')}%" if is_finite(d.get("price_change")) else "N/A"
            lines = [
                f"[TECHNICAL DATA for {ticker}]",
                f"Price: {price}  |  Day change: {change}",
            ]

            q = (user_message or "").lower()

            if any(k in q for k in ("macd", "crossover", "signal line", "histogram", "divergence")):
                macd = d.get("macd")
                sig  = d.get("macd_signal")
                if not (is_finite(macd) and is_finite(sig)):
                    status = "N/A"
                elif macd > sig:
                    status = "MACD above its signal line"
                elif macd < sig:
                    status = "MACD below its signal line"
                else:
                    status = "MACD level with its signal line"
                lines.append(
                    f"MACD: {_num('macd', '.4f')}  |  Signal: {_num('macd_signal', '.4f')}  |  "
                    f"Histogram: {_num('macd_hist', '.4f')}  |  Status: {status}"
                )

            if any(k in q for k in ("rsi", "overbought", "oversold")):
                rsi = d.get("rsi")
                state = ""
                if is_finite(rsi):
                    state = " (overbought)" if rsi > 70 else " (oversold)" if rsi < 30 else " (neutral)"
                lines.append(f"RSI: {_num('rsi')}{state}")

            if any(k in q for k in ("stoch", "stochastic")):
                lines.append(f"Stoch %K: {_num('stoch_k')}  |  %D: {_num('stoch_d')}")

            if any(k in q for k in ("adx", "trend strength", "directional")):
                adx = d.get("adx")
                strength = ""
                if is_finite(adx):
                    strength = " (strong trend)" if adx > 25 else " (weak trend)"
                lines.append(
                    f"ADX: {_num('adx')}{strength}  |  +DI: {_num('adx_positive')}  |  -DI: {_num('adx_negative')}"
                )

            if any(k in q for k in ("bollinger", "bb", "band")):
                lines.append(
                    f"Bollinger Bands — Upper: {_num('bb_upper')}  |  Mid: {_num('bb_middle')}  |  Lower: {_num('bb_lower')}"
                )

            if any(k in q for k in ("sma", "ema", "moving average", "golden cross", "death cross")):
                lines.append(
                    f"SMA20: {_num('sma_20')}  |  SMA50: {_num('sma_50')}  |  SMA200: {_num('sma_200')}  |  EMA20: {_num('ema_20')}"
                )

            if any(k in q for k in ("obv", "on-balance", "on balance")):
                lines.append(f"OBV: {_num('obv', '.0f')}")

            if any(k in q for k in ("mfi", "money flow")):
                lines.append(f"MFI: {_num('mfi')}")

            # Always append SMA position flags for context.
            flags = []
            if d.get("above_sma_20") is not None:
                flags.append(f"{'above' if d['above_sma_20'] else 'below'} SMA20")
            if d.get("above_sma_50") is not None:
                flags.append(f"{'above' if d['above_sma_50'] else 'below'} SMA50")
            if d.get("above_sma_200") is not None:
                flags.append(f"{'above' if d['above_sma_200'] else 'below'} SMA200")
            if flags:
                lines.append("Price is " + ", ".join(flags))

            lines.append(
                "[Use these exact values in your explanation. Do NOT repeat the full analysis card. "
                "Answer in 2-3 short paragraphs: first explain what the indicator means, "
                "then what the current values show for this stock specifically.]"
            )
            return "\n".join(lines)
        except Exception as exc:
            print(f"[Agent] Indicator context fetch failed for {ticker}: {exc}")
            return ""

    def _requested_horizon(self, user_message: str) -> str:
        """Map the user's wording to short/medium/long horizon buckets."""
        text = (user_message or "").lower()
        if any(term in text for term in ('short term', 'short-term', 'next week', 'near term', 'near-term')):
            return 'short'
        if any(term in text for term in ('medium term', 'medium-term', 'next few months', 'next quarter', '3 months')):
            return 'medium'
        if any(term in text for term in ('long term', 'long-term', '6-12 months', 'long run', 'long-run', 'long horizon')):
            return 'long'
        # If the user asks for more detail on the outlook/thesis without naming a
        # horizon, default to long-term because that is the most natural reading.
        return 'long'
