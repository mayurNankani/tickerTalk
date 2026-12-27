"""Structural price levels, moving average states, volatility bands, and invalidation.

All levels are framed strictly as historical/statistical technical references
(never personalized stop-loss or trade execution orders).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Dict, List, Optional

from core.analysis.technical.models import (
    CleanBar,
    ExpectedMoveBand,
    IndicatorSnapshot,
    LevelStructure,
    MovingAverageState,
    PriceLevel,
)

_SQRT_5 = math.sqrt(5.0)


@dataclass(frozen=True, slots=True)
class _LevelCandidate:
    price: float
    weight: float
    priority: int  # higher priority wins the cluster label
    label: str
    is_swing: bool = False


def _collect_candidates(bars: Sequence[CleanBar]) -> List[_LevelCandidate]:
    """Extract fractal swing highs/lows, Donchian channels, and 52-week extremes."""
    n = len(bars)
    if n == 0:
        return []

    candidates: List[_LevelCandidate] = []

    # 1. 5-bar fractal swing highs & lows over trailing ~120 trading days
    swing_window = bars[-120:]
    m = len(swing_window)
    for i in range(2, m - 2):
        h = swing_window[i].high
        if (
            h > swing_window[i - 2].high
            and h > swing_window[i - 1].high
            and h >= swing_window[i + 1].high
            and h >= swing_window[i + 2].high
        ):
            recency_weight = 1.2 if i >= m - 60 else 1.0
            candidates.append(
                _LevelCandidate(
                    price=h,
                    weight=recency_weight,
                    priority=1,
                    label="Swing high",
                    is_swing=True,
                )
            )

        lo = swing_window[i].low
        if (
            lo < swing_window[i - 2].low
            and lo < swing_window[i - 1].low
            and lo <= swing_window[i + 1].low
            and lo <= swing_window[i + 2].low
        ):
            recency_weight = 1.2 if i >= m - 60 else 1.0
            candidates.append(
                _LevelCandidate(
                    price=lo,
                    weight=recency_weight,
                    priority=1,
                    label="Swing low",
                    is_swing=True,
                )
            )

    # 2. 20-day Donchian high/low
    if n >= 20:
        win20 = bars[-20:]
        candidates.append(
            _LevelCandidate(
                price=max(b.high for b in win20),
                weight=1.5,
                priority=2,
                label="20-day high",
            )
        )
        candidates.append(
            _LevelCandidate(
                price=min(b.low for b in win20),
                weight=1.5,
                priority=2,
                label="20-day low",
            )
        )

    # 3. 60-day Donchian high/low
    if n >= 40:
        win60 = bars[-60:]
        span_label = "60-day" if n >= 60 else f"{len(win60)}-day"
        candidates.append(
            _LevelCandidate(
                price=max(b.high for b in win60),
                weight=2.0,
                priority=3,
                label=f"{span_label} high",
            )
        )
        candidates.append(
            _LevelCandidate(
                price=min(b.low for b in win60),
                weight=2.0,
                priority=3,
                label=f"{span_label} low",
            )
        )

    # 4. 52-week (252d) high/low
    win252 = bars[-252:]
    range_label = "52-week" if n >= 200 else f"{len(win252)}-day"
    candidates.append(
        _LevelCandidate(
            price=max(b.high for b in win252),
            weight=2.5,
            priority=4,
            label=f"{range_label} high",
        )
    )
    candidates.append(
        _LevelCandidate(
            price=min(b.low for b in win252),
            weight=2.5,
            priority=4,
            label=f"{range_label} low",
        )
    )

    return candidates


def _cluster_side(
    candidates: Sequence[_LevelCandidate],
    tolerance: float,
    kind: str,
    current_price: float,
    atr_value: Optional[float],
) -> List[PriceLevel]:
    """Cluster nearby candidates within ``tolerance`` and convert to ``PriceLevel``."""
    if not candidates:
        return []

    ordered = sorted(candidates, key=lambda c: c.price)
    clusters: List[List[_LevelCandidate]] = []
    cur_cluster: List[_LevelCandidate] = [ordered[0]]
    cur_weighted_sum = ordered[0].price * ordered[0].weight
    cur_weight = ordered[0].weight

    for cand in ordered[1:]:
        centroid = cur_weighted_sum / cur_weight
        if abs(cand.price - centroid) <= tolerance:
            cur_cluster.append(cand)
            cur_weighted_sum += cand.price * cand.weight
            cur_weight += cand.weight
        else:
            clusters.append(cur_cluster)
            cur_cluster = [cand]
            cur_weighted_sum = cand.price * cand.weight
            cur_weight = cand.weight
    clusters.append(cur_cluster)

    levels: List[PriceLevel] = []
    for cluster in clusters:
        total_w = sum(c.weight for c in cluster)
        weighted_price = sum(c.price * c.weight for c in cluster) / total_w
        # Ensure clustered price remains strictly on the intended side of current_price
        if kind == "support" and weighted_price >= current_price:
            continue
        if kind == "resistance" and weighted_price <= current_price:
            continue

        # Pick strongest label by (priority, weight)
        best = max(cluster, key=lambda c: (c.priority, c.weight))
        touches = len(cluster)
        if best.is_swing:
            base = "Swing support" if kind == "support" else "Swing resistance"
            label = f"{base} ({touches} touches)" if touches >= 2 else base
        else:
            base_label = best.label
            if kind == "support" and base_label.endswith("high"):
                base_label = f"Former {base_label}"
            elif kind == "resistance" and base_label.endswith("low"):
                base_label = f"Former {base_label}"
            label = f"{base_label} ({touches} confluences)" if touches >= 2 else base_label

        dist_pct = ((weighted_price - current_price) / current_price) * 100.0
        dist_atr = (
            (weighted_price - current_price) / atr_value
            if (atr_value is not None and atr_value > 0.0)
            else None
        )
        levels.append(
            PriceLevel(
                price=round(weighted_price, 4),
                kind=kind,
                label=label,
                distance_pct=round(dist_pct, 2),
                distance_atr=round(dist_atr, 2) if dist_atr is not None else None,
                strength=round(total_w, 2),
            )
        )

    if kind == "support":
        levels.sort(key=lambda lv: lv.price, reverse=True)  # nearest below first
    else:
        levels.sort(key=lambda lv: lv.price)  # nearest above first
    return levels[:3]


def _build_ma_state(
    name: str,
    ma_value: Optional[float],
    slope_pct: Optional[float],
    close: float,
    atr_value: Optional[float],
) -> MovingAverageState:
    if ma_value is None or ma_value <= 0.0:
        return MovingAverageState(name=name)
    dist_pct = ((close - ma_value) / ma_value) * 100.0
    dist_atr = (
        (close - ma_value) / atr_value if (atr_value is not None and atr_value > 0.0) else None
    )
    return MovingAverageState(
        name=name,
        value=round(ma_value, 4),
        distance_pct=round(dist_pct, 2),
        distance_atr=round(dist_atr, 2) if dist_atr is not None else None,
        slope_pct=round(slope_pct, 2) if slope_pct is not None else None,
        above=close > ma_value,
    )


def _expected_band(close: float, atr_value: float, horizon: str, mult: float) -> ExpectedMoveBand:
    move = atr_value * mult
    return ExpectedMoveBand(
        horizon=horizon,
        atr_multiple=round(mult, 4),
        move_abs=round(move, 4),
        move_pct=round((move / close) * 100.0, 2),
        lower=round(max(0.0, close - move), 4),
        upper=round(close + move, 4),
    )


def compute_levels(bars: Sequence[CleanBar], indicators: IndicatorSnapshot) -> LevelStructure:
    """Compute support/resistance clusters, MA states, expected moves, and 52w position."""
    if not bars or indicators.close is None or indicators.close <= 0.0:
        return LevelStructure()

    close = indicators.close
    atr_val = indicators.atr_14
    tolerance = max(0.5 * atr_val, 0.015 * close) if (atr_val and atr_val > 0.0) else 0.015 * close

    candidates = _collect_candidates(bars[:-1] if len(bars) > 1 else bars)
    eps = close * 1e-6
    sup_candidates = [c for c in candidates if c.price < close - eps]
    res_candidates = [c for c in candidates if c.price > close + eps]

    supports = _cluster_side(sup_candidates, tolerance, "support", close, atr_val)
    resistances = _cluster_side(res_candidates, tolerance, "resistance", close, atr_val)

    moving_averages: Dict[str, MovingAverageState] = {
        "SMA20": _build_ma_state("SMA20", indicators.sma_20, indicators.sma_20_slope_pct, close, atr_val),
        "EMA20": _build_ma_state("EMA20", indicators.ema_20, indicators.ema_20_slope_pct, close, atr_val),
        "SMA50": _build_ma_state("SMA50", indicators.sma_50, indicators.sma_50_slope_pct, close, atr_val),
        "SMA200": _build_ma_state("SMA200", indicators.sma_200, indicators.sma_200_slope_pct, close, atr_val),
    }

    expected_1d = _expected_band(close, atr_val, "1d", 1.0) if (atr_val and atr_val > 0.0) else None
    expected_1w = _expected_band(close, atr_val, "1w", _SQRT_5) if (atr_val and atr_val > 0.0) else None

    win_52w = bars[-252:]
    high_52w = max(b.high for b in win_52w)
    low_52w = min(b.low for b in win_52w)
    pct_from_52w_high = ((close - high_52w) / high_52w) * 100.0 if high_52w > 0.0 else None
    if high_52w > low_52w:
        pos = ((close - low_52w) / (high_52w - low_52w)) * 100.0
        range_52w_position = max(0.0, min(100.0, pos))
    else:
        range_52w_position = 50.0

    return LevelStructure(
        supports=supports,
        resistances=resistances,
        moving_averages=moving_averages,
        expected_move_1d=expected_1d,
        expected_move_1w=expected_1w,
        high_52w=round(high_52w, 4),
        low_52w=round(low_52w, 4),
        pct_from_52w_high=round(pct_from_52w_high, 2) if pct_from_52w_high is not None else None,
        range_52w_position=round(range_52w_position, 2),
        invalidation_level=None,
    )


def attach_invalidation_level(
    levels: LevelStructure,
    close: Optional[float],
    atr_value: Optional[float],
    trend_regime: str,
) -> LevelStructure:
    """Attach a concrete structural invalidation reference appropriate to ``trend_regime``.

    Always labeled descriptively as a technical structure invalidation reference
    rather than a stop-loss or trade order.
    """
    if close is None or close <= 0.0:
        return levels

    sma50 = levels.moving_averages.get("SMA50")
    sma50_val = sma50.value if sma50 is not None else None
    atr_buf = 0.5 * atr_value if (atr_value is not None and atr_value > 0.0) else 0.015 * close

    chosen_price: Optional[float] = None
    chosen_label = ""
    chosen_strength = 1.5

    if trend_regime == "downtrend":
        # Downtrend structure invalidates on a decisive break above overhead resistance or SMA50 + 0.5 ATR
        res = levels.resistances[0] if levels.resistances else None
        ma_cap = (sma50_val + atr_buf) if (sma50_val is not None and sma50_val > close) else None

        if res is not None and (
            ma_cap is None
            or atr_value is None
            or abs(res.price - close) <= 4.0 * atr_value
            or res.price <= ma_cap
        ):
            chosen_price = res.price
            chosen_label = f"Technical structure invalidation (above {res.label})"
            chosen_strength = res.strength
        elif ma_cap is not None:
            chosen_price = ma_cap
            chosen_label = "Technical structure invalidation (SMA50 + 0.5 ATR)"
            chosen_strength = 2.0
        elif atr_value is not None and atr_value > 0.0:
            chosen_price = close + 2.0 * atr_value
            chosen_label = "Technical structure invalidation (2 ATR above close)"
            chosen_strength = 1.0
    else:
        # Uptrend / transition / range structure invalidates below key support or SMA50 - 0.5 ATR
        sup = levels.supports[0] if levels.supports else None
        ma_floor = (sma50_val - atr_buf) if (sma50_val is not None and sma50_val < close) else None

        if sup is not None and (
            ma_floor is None
            or atr_value is None
            or abs(close - sup.price) <= 4.0 * atr_value
            or sup.price >= ma_floor
        ):
            chosen_price = sup.price
            chosen_label = f"Technical structure invalidation (below {sup.label})"
            chosen_strength = sup.strength
        elif ma_floor is not None and ma_floor > 0.0:
            chosen_price = ma_floor
            chosen_label = "Technical structure invalidation (SMA50 − 0.5 ATR)"
            chosen_strength = 2.0
        elif atr_value is not None and atr_value > 0.0 and close > 2.0 * atr_value:
            chosen_price = close - 2.0 * atr_value
            chosen_label = "Technical structure invalidation (2 ATR below close)"
            chosen_strength = 1.0

    if chosen_price is None or chosen_price <= 0.0:
        return levels

    dist_pct = ((chosen_price - close) / close) * 100.0
    dist_atr = (
        (chosen_price - close) / atr_value if (atr_value is not None and atr_value > 0.0) else None
    )
    invalidation = PriceLevel(
        price=round(chosen_price, 4),
        kind="invalidation",
        label=chosen_label,
        distance_pct=round(dist_pct, 2),
        distance_atr=round(dist_atr, 2) if dist_atr is not None else None,
        strength=round(chosen_strength, 2),
    )
    return replace(levels, invalidation_level=invalidation)
