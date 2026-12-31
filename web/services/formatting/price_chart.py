"""Logo, quote header price, and Chart.js price/volume chart mixin."""

from __future__ import annotations

import html
import json
import math
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


class FormattingChartMixin:
    """Render stock card header logo, live price + delta, and interactive chart markup."""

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
        nested = quote.get("data")
        if isinstance(nested, dict):
            merged = dict(quote)
            merged.update(nested)
            return merged
        return quote

    def _get_display_name(self, company_name: str, quote: Dict[str, Any]) -> str:
        """Get best display name from quote data."""
        try:
            qdata = self._extract_quote_dict(quote)
            longname = qdata.get("name") or qdata.get("shortName") or qdata.get("longName")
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
        currency = self._clean_text(qdata.get("currency")) or "USD"

        price = self._as_finite_float(qdata.get("price"))
        prev_close = self._as_finite_float(
            qdata.get("previous_close")
            if qdata.get("previous_close") is not None
            else qdata.get("previousClose")
        )
        change_abs = self._as_finite_float(qdata.get("change"))
        change_pct = self._as_finite_float(
            qdata.get("change_pct")
            if qdata.get("change_pct") is not None
            else qdata.get("changePct")
        )

        # Fallback 1: structured technical_report indicators (close + 1D % change)
        indicators = (
            technical_report.get("indicators")
            if isinstance(technical_report, dict) and isinstance(technical_report.get("indicators"), dict)
            else {}
        )
        if price is None:
            price = self._as_finite_float(indicators.get("close"))
        if prev_close is None and change_abs is None and change_pct is None:
            ind_pct = self._as_finite_float(indicators.get("price_change_1d_pct"))
            if ind_pct is not None:
                change_pct = ind_pct
                if price is not None and (1.0 + ind_pct / 100.0) > 0:
                    prev_close = price / (1.0 + ind_pct / 100.0)
                    change_abs = price - prev_close

        # Fallback 2: daily price_history tail
        if (
            price is None or (prev_close is None and change_abs is None and change_pct is None)
        ) and isinstance(price_history, dict):
            raw_prices = price_history.get("prices") or []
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
            return ""

        delta_signal = change_abs if change_abs is not None else change_pct
        if delta_signal is not None and delta_signal > 1e-6:
            direction_cls = "price-up"
            arrow = "\u25b2"
            dollar_sign = "+"
            pct_sign = "+"
        elif delta_signal is not None and delta_signal < -1e-6:
            direction_cls = "price-down"
            arrow = "\u25bc"
            dollar_sign = "-"
            pct_sign = ""
        else:
            direction_cls = "price-flat"
            arrow = ""
            dollar_sign = ""
            pct_sign = ""

        fetched_at = datetime.now().strftime("%b %d, %H:%M")
        tooltip_parts: List[str] = []
        if prev_close is not None and prev_close > 0:
            tooltip_parts.append(f"Prev close: ${prev_close:,.2f}")
        tooltip_parts.append(f"Fetched {fetched_at}")
        tooltip = html.escape(" \u00b7 ".join(tooltip_parts), quote=True)

        change_html = ""
        if change_abs is not None and change_pct is not None:
            arrow_prefix = f"{arrow} " if arrow else ""
            change_text = (
                f"{arrow_prefix}{dollar_sign}${abs(change_abs):,.2f} "
                f"({pct_sign}{change_pct:.2f}%)"
            )
            change_html = (
                "<div class='stock-header-price-change'>"
                f"{html.escape(change_text, quote=True)}"
                "</div>"
            )
        elif change_pct is not None:
            arrow_prefix = f"{arrow} " if arrow else ""
            change_text = f"{arrow_prefix}{pct_sign}{change_pct:.2f}%"
            change_html = (
                "<div class='stock-header-price-change'>"
                f"{html.escape(change_text, quote=True)}"
                "</div>"
            )

        currency_html = (
            f"<span class='stock-header-price-currency'>{html.escape(currency, quote=True)}</span>"
            if currency
            else ""
        )

        return (
            f"<div class='stock-header-price {direction_cls}' title='{tooltip}' "
            f"aria-label='Current price ${price:,.2f} {html.escape(currency, quote=True)}'>"
            "<div class='stock-header-price-main'>"
            f"<span class='stock-header-price-value'>${price:,.2f}</span>"
            f"{currency_html}"
            "</div>"
            f"{change_html}"
            "</div>"
        )

    def _format_price_line(self, quote: Dict[str, Any]) -> str:
        """Format current price line with data freshness timestamp (legacy helper)."""
        try:
            qdata = self._extract_quote_dict(quote)
            price = qdata.get("price")
            currency = qdata.get("currency", "")

            if price is not None and price != "N/A":
                try:
                    price_val = float(price)
                    price_text = f"${price_val:,.2f}"
                except Exception:
                    price_text = str(price)

                fetched_at = datetime.now().strftime("%b %d, %H:%M")
                return (
                    "<span style='font-size:0.95em;color:#6b7280;'>"
                    f"{price_text} {currency}"
                    f"<span title='Data fetched at {fetched_at}' "
                    "style='margin-left:6px;font-size:0.85em;color:#9ca3af;cursor:help;'>"
                    f"&#128337; {fetched_at}</span>"
                    "</span>"
                )
        except Exception:
            pass

        return ""

    def _format_price_chart(
        self,
        ticker: str,
        price_history: Dict[str, Any],
        card_uid: Optional[str] = None,
        technical_report: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Format expanded price + volume chart section with embedded initial JSON payload (1D default)."""
        if not isinstance(price_history, dict):
            return ""

        dates = price_history.get("dates") or []
        prices_raw = price_history.get("prices") or []
        volumes_raw = price_history.get("volumes")
        if not dates or not prices_raw:
            return ""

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
            return ""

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
        raw_period = str(price_history.get("period") or "1d").strip().lower()
        active_period = raw_period if raw_period in period_labels else "1d"
        active_label = period_labels[active_period]

        uid = card_uid or uuid.uuid4().hex[:8]
        safe_ticker = re.sub(r"[^A-Za-z0-9_]", "_", str(ticker or "stock"))
        escaped_ticker = html.escape(str(ticker or ""), quote=True)
        chart_id = f"chart_{safe_ticker}_{uid}"

        first_price = valid_points[0][1]
        last_price = valid_points[-1][1]
        overall_change = last_price - first_price
        overall_change_pct = (overall_change / first_price) * 100 if first_price else 0.0
        change_color = "#10b981" if overall_change >= 0 else "#ef4444"
        pct_sign = "+" if overall_change >= 0 else ""
        dollar_sign = "+" if overall_change >= 0 else "-"
        perf_class = "positive" if overall_change >= 0 else "negative"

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
            f'aria-haspopup="true" aria-expanded="false" '
            f'title="Select chart indicators (levels &amp; moving averages)">'
            "Indicators ▾"
            "</button>"
            if chart_levels
            else ""
        )

        period_buttons_html = "".join(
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
            f"{pct_sign}{overall_change_pct:.2f}% ({dollar_sign}${abs(overall_change):.2f})"
            "</span>"
            "</span>"
            '<div class="period-control" role="group" aria-label="Chart timeframe">'
            f"{period_buttons_html}"
            "</div>"
            f"{levels_btn_html}"
            f'<button type="button" class="toggle-chart-btn" data-action="toggle-chart" data-chart-id="{chart_id}" data-ticker="{escaped_ticker}" aria-expanded="true" aria-controls="{chart_id}">'
            f'<span id="btn_{chart_id}">Hide ▴</span>'
            "</button>"
            "</div>"
            f'<div id="{chart_id}" class="chart-container" data-auto-init="true" data-ticker="{escaped_ticker}" data-default-period="{active_period}" data-initial-chart="{escaped_initial_json}">'
            f'<canvas id="canvas_{chart_id}" class="chart-canvas"></canvas>'
            f'<div id="loading_{chart_id}" class="chart-loading" style="display:none;">Loading chart...</div>'
            "</div>"
            "</div>"
        )
