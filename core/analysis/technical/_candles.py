"""Candle sanitization, deduplication, and sector-ETF mapping helpers.

Pure Python — stdlib + ``core.*`` only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple, Union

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
