"""Candle sanitization, deduplication, and sector-ETF mapping helpers.

Pure Python — stdlib + ``core.*`` only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple, Union
from zoneinfo import ZoneInfo

from core.analysis.technical.models import CleanBar
from core.models.price import Candle

SECTOR_ETF_MAP: Dict[str, str] = {
    "Technology": "XLK",
    "Financial Services": "XLF",
    "Healthcare": "XLV",
    "Consumer Cyclical": "XLY",
    "Consumer Defensive": "XLP",
    "Energy": "XLE",
    "Industrials": "XLI",
    "Basic Materials": "XLB",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
    "Communication Services": "XLC",
}

_SECTOR_ALIASES: Dict[str, str] = {
    **{k.lower(): v for k, v in SECTOR_ETF_MAP.items()},
    "information technology": "XLK",
    "tech": "XLK",
    "financials": "XLF",
    "financial": "XLF",
    "health care": "XLV",
    "consumer discretionary": "XLY",
    "consumer staples": "XLP",
    "materials": "XLB",
    "telecom": "XLC",
    "telecommunication services": "XLC",
    "communications": "XLC",
}

BarInput = Union[Candle, CleanBar]


def resolve_sector_etf(sector: Optional[str]) -> Optional[str]:
    """Map a Yahoo Finance sector string to its corresponding SPDR sector ETF."""
    if not sector or not isinstance(sector, str):
        return None
    cleaned = sector.strip()
    if not cleaned:
        return None
    if cleaned in SECTOR_ETF_MAP:
        return SECTOR_ETF_MAP[cleaned]
    return _SECTOR_ALIASES.get(cleaned.lower())


def clean_candles(candles: Optional[Sequence[BarInput]]) -> List[CleanBar]:
    """Validate, sanitize, deduplicate by calendar date, and sort candles ascending.

    - Drops rows with missing timestamp or invalid/non-positive close.
    - Fills missing/invalid open conservatively from close.
    - Ensures ``high >= max(open, close) >= min(open, close) >= low > 0``.
    - Converts invalid/negative volumes to ``None``.
    - Deduplicates same-day bars by keeping the latest timestamp for each date.
    """
    if not candles:
        return []

    isfinite = math.isfinite
    by_day: Dict[date, Tuple[datetime, CleanBar]] = {}
    for raw in candles:
        if isinstance(raw, CleanBar):
            c_val = raw.close
            if not (isfinite(c_val) and c_val > 0.0):
                continue
            bar = raw
            ts = raw.timestamp
            sort_ts = ts.replace(tzinfo=None) if ts.tzinfo is not None else ts
        else:
            ts = raw.timestamp
            if not isinstance(ts, datetime):
                continue
            close_raw = raw.close
            if close_raw is None:
                continue
            try:
                close_val = float(close_raw)
            except (TypeError, ValueError):
                continue
            if not (isfinite(close_val) and close_val > 0.0):
                continue

            open_raw = raw.open
            open_val = close_val
            if open_raw is not None:
                try:
                    ov = float(open_raw)
                    if isfinite(ov) and ov > 0.0:
                        open_val = ov
                except (TypeError, ValueError):
                    pass

            hi_floor = open_val if open_val >= close_val else close_val
            lo_ceil = close_val if open_val >= close_val else open_val

            high_raw = raw.high
            high_val = hi_floor
            if high_raw is not None:
                try:
                    hv = float(high_raw)
                    if isfinite(hv) and hv > hi_floor:
                        high_val = hv
                except (TypeError, ValueError):
                    pass

            low_raw = raw.low
            low_val = lo_ceil
            if low_raw is not None:
                try:
                    lv = float(low_raw)
                    if isfinite(lv) and 0.0 < lv < lo_ceil:
                        low_val = lv
                except (TypeError, ValueError):
                    pass

            vol_raw = raw.volume
            vol_val: Optional[float] = None
            if vol_raw is not None:
                try:
                    vv = float(vol_raw)
                    if isfinite(vv) and vv >= 0.0:
                        vol_val = vv
                except (TypeError, ValueError):
                    pass

            bar = CleanBar(
                timestamp=ts,
                day=ts.date(),
                open=open_val,
                high=high_val,
                low=low_val,
                close=close_val,
                volume=vol_val,
            )
            sort_ts = ts.replace(tzinfo=None) if ts.tzinfo is not None else ts

        prev = by_day.get(bar.day)
        if prev is None or sort_ts >= prev[0]:
            by_day[bar.day] = (sort_ts, bar)

    return [by_day[d][1] for d in sorted(by_day)]


def _ensure_clean_bars(candles: Sequence[BarInput]) -> List[CleanBar]:
    if not candles:
        return []
    if isinstance(candles[0], CleanBar) and isinstance(candles[-1], CleanBar):
        if all(isinstance(c, CleanBar) for c in candles):
            bars = list(candles)  # type: ignore[arg-type]
            if len(bars) <= 1 or all(bars[i].day <= bars[i + 1].day for i in range(len(bars) - 1)):
                return bars
            return clean_candles(bars)
    return clean_candles(candles)


def reconcile_candles_with_live_price(
    candles: Optional[Sequence[BarInput]],
    live_price: Optional[float],
    *,
    today_et: Optional[date] = None,
) -> List[BarInput]:
    """Return a reconciled copy of daily candles incorporating a live quote price.

    Never mutates the input sequence or any cached ``Candle``/``CleanBar`` object.
    When ``live_price`` is finite and positive and differs from the last candle's
    close by more than ``1e-4``:
      - If the latest candle is from an earlier calendar day than ``today_et``
        (``America/New_York``), appends an in-progress daily candle for today
        with ``open=high=low=close=live_price`` and ``volume=0`` so overnight
        gaps are reflected in True Range and all indicators/levels anchor to
        ``live_price``.
      - If the latest candle is already from ``today_et``, replaces it with a
        copy whose ``close=live_price``, ``high=max(last.high, live_price)``,
        and ``low=min(last.low, live_price)``.
    """
    if not candles:
        return []

    result: List[BarInput] = list(candles)

    if live_price is None:
        return result
    try:
        live_val = float(live_price)
    except (TypeError, ValueError):
        return result
    if not (math.isfinite(live_val) and live_val > 0.0):
        return result

    last = result[-1]
    last_ts = getattr(last, "timestamp", None)
    if last_ts is None:
        return result

    last_day = last_ts.date() if isinstance(last_ts, datetime) else last_ts
    if not isinstance(last_day, date):
        return result

    last_close_raw = getattr(last, "close", None)
    last_close: Optional[float] = None
    if last_close_raw is not None:
        try:
            cand_close = float(last_close_raw)
            if math.isfinite(cand_close) and cand_close > 0.0:
                last_close = cand_close
        except (TypeError, ValueError):
            last_close = None

    if last_close is not None and abs(live_val - last_close) <= 1e-4:
        return result

    if today_et is None:
        try:
            today_et = datetime.now(ZoneInfo("America/New_York")).date()
        except Exception:
            today_et = datetime.now(timezone.utc).date()

    if last_day < today_et:
        tz = last_ts.tzinfo if isinstance(last_ts, datetime) else None
        today_ts = datetime(today_et.year, today_et.month, today_et.day, 16, 0, tzinfo=tz)
        if isinstance(last, CleanBar):
            result.append(
                CleanBar(
                    timestamp=today_ts,
                    day=today_et,
                    open=live_val,
                    high=live_val,
                    low=live_val,
                    close=live_val,
                    volume=0.0,
                )
            )
        else:
            result.append(
                Candle(
                    timestamp=today_ts,
                    open=live_val,
                    high=live_val,
                    low=live_val,
                    close=live_val,
                    volume=0,
                )
            )
        return result

    if last_day >= today_et:
        open_raw = getattr(last, "open", None)
        high_raw = getattr(last, "high", None)
        low_raw = getattr(last, "low", None)

        new_open = live_val
        if open_raw is not None:
            try:
                ov = float(open_raw)
                if math.isfinite(ov) and ov > 0.0:
                    new_open = ov
            except (TypeError, ValueError):
                pass

        new_high = max(last_close, live_val) if last_close is not None else max(new_open, live_val)
        if high_raw is not None:
            try:
                hv = float(high_raw)
                if math.isfinite(hv) and hv > 0.0:
                    new_high = max(hv, live_val)
            except (TypeError, ValueError):
                pass

        new_low = min(last_close, live_val) if last_close is not None else min(new_open, live_val)
        if low_raw is not None:
            try:
                lv = float(low_raw)
                if math.isfinite(lv) and lv > 0.0:
                    new_low = min(lv, live_val)
            except (TypeError, ValueError):
                pass

        if isinstance(last, CleanBar):
            result[-1] = replace(last, open=new_open, high=new_high, low=new_low, close=live_val)
        else:
            result[-1] = Candle(
                timestamp=last_ts,
                open=new_open,
                high=new_high,
                low=new_low,
                close=live_val,
                volume=getattr(last, "volume", None),
            )
        return result

    return result
