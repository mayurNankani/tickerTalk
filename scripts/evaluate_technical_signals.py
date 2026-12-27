"""Offline diagnostic audit comparing legacy TA vs. core/analysis/technical/.

Evaluates:
1. Self-cancellation rate on strong uptrends and falling-knife downtrends.
2. Date-purged, non-overlapping walk-forward Spearman Rank IC (+ t-stat) and
   Top-quintile vs. Bottom-quintile forward excess return vs. SPY at 5d, 20d, and 60d.

Modes:
    --synthetic  Deterministic multi-regime 3-year synthetic universe (default; offline-safe).
    --live       Fetches 3y-5y Yahoo Finance daily bars for SEED_UNIVERSE (or --symbols) + SPY.

Usage:
    python -m scripts.evaluate_technical_signals --synthetic
    python -m scripts.evaluate_technical_signals --synthetic --json
    python -m scripts.evaluate_technical_signals --live --period 3y
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

# Allow direct invocation (`python scripts/evaluate_technical_signals.py`).
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.analysis.technical import CleanBar, analyze_technical
from core.analysis.technical.indicators import (
    adx as calc_adx,
    bollinger_bands as calc_bb,
    clean_candles,
    macd as calc_macd,
    rsi as calc_rsi,
    sma as calc_sma,
)
from core.paper_trading.universe import SEED_UNIVERSE, UNIVERSE_AS_OF

HORIZONS: tuple[int, ...] = (5, 20, 60)
WARMUP_BARS = 220
WEEKLY_STEP_BARS = 5
SIGNAL_NAMES: tuple[str, ...] = (
    "legacy_ta",
    "new_headline",
    "new_short",
    "new_medium",
    "new_long",
)

SURVIVORSHIP_CAVEAT = (
    "CAVEAT (Educational & Diagnostic Screening Only): Historical Yahoo Finance daily bars "
    f"over the fixed S&P-derived universe (as of {UNIVERSE_AS_OF}) suffer from survivorship "
    "and look-back constituent selection bias, exclude delisted stocks, and omit realistic "
    "execution costs/slippage. Synthetic mode tests regime mechanics and zero-lookahead only. "
    "Neither mode constitutes proof of live profitability or trading alpha."
)


# ---------------------------------------------------------------------------
# Pure-Python legacy TA parity (matches TechnicalAnalysis + StockAnalysisAgentImproved)
# ---------------------------------------------------------------------------


def _stochastic_kd(
    bars: Sequence[CleanBar], window: int = 14, smooth: int = 3
) -> tuple[float | None, float | None]:
    if len(bars) < window + smooth - 1:
        return None, None
    k_vals: list[float] = []
    start = len(bars) - smooth
    for idx in range(start, len(bars)):
        slice_bars = bars[idx - window + 1 : idx + 1]
        hi = max(b.high for b in slice_bars)
        lo = min(b.low for b in slice_bars)
        span = hi - lo
        k = 50.0 if span <= 0.0 else ((bars[idx].close - lo) / span) * 100.0
        k_vals.append(k)
    return k_vals[-1], sum(k_vals) / len(k_vals)


def _money_flow_index(bars: Sequence[CleanBar], window: int = 14) -> float | None:
    if len(bars) < window + 1:
        return None
    recent = bars[-(window + 1) :]
    pos_flow = 0.0
    neg_flow = 0.0
    for prev, cur in zip(recent, recent[1:], strict=False):
        if cur.volume is None or cur.volume < 0.0:
            return None
        tp_prev = (prev.high + prev.low + prev.close) / 3.0
        tp_cur = (cur.high + cur.low + cur.close) / 3.0
        raw_mf = tp_cur * cur.volume
        if tp_cur > tp_prev:
            pos_flow += raw_mf
        elif tp_cur < tp_prev:
            neg_flow += raw_mf
    if neg_flow == 0.0:
        return 100.0 if pos_flow > 0.0 else 50.0
    ratio = pos_flow / neg_flow
    return 100.0 - (100.0 / (1.0 + ratio))


def compute_legacy_technical_score(bars: Sequence[CleanBar]) -> float | None:
    """Pure-Python equivalent of TechnicalAnalysis + StockAnalysisAgentImproved TA scoring."""
    if len(bars) < 50:
        return None
    closes = [b.close for b in bars]
    price = closes[-1]
    if not (math.isfinite(price) and price > 0.0):
        return None

    rsi_val = calc_rsi(closes, 14)
    stoch_k, stoch_d = _stochastic_kd(bars, 14, 3)
    mfi_val = _money_flow_index(bars, 14)
    macd_state = calc_macd(closes)
    adx_state = calc_adx(bars, 14)
    bb_state = calc_bb(closes, 20, 2.0)

    sma20 = calc_sma(closes, 20)
    sma50 = calc_sma(closes, 50)
    sma200 = calc_sma(closes, 200)
    prev_closes = closes[:-1]
    prev_sma20 = calc_sma(prev_closes, 20)
    prev_sma50 = calc_sma(prev_closes, 50)
    prev_sma200 = calc_sma(prev_closes, 200)

    total_score = 0.0
    max_possible = 0.0

    # RSI (weight 5.0)
    if rsi_val is not None and math.isfinite(rsi_val):
        if rsi_val < 30.0:
            rsi_score = 0.8 + (30.0 - rsi_val) / 30.0 * 0.2
        elif rsi_val < 40.0:
            rsi_score = 0.6 + (40.0 - rsi_val) * 0.02
        elif rsi_val > 70.0:
            rsi_score = max(0.0, 0.3 - (rsi_val - 70.0) * 0.02)
        elif rsi_val > 60.0:
            rsi_score = 0.6 - (rsi_val - 60.0) * 0.02
        else:
            rsi_score = 0.5
        total_score += rsi_score * 5.0
        max_possible += 5.0

    # Stochastic (weight 4.0)
    if stoch_k is not None and stoch_d is not None:
        if stoch_k < 20.0 and stoch_d < 20.0:
            level_score = 1.0
        elif stoch_k > 80.0 and stoch_d > 80.0:
            level_score = 0.0
        else:
            level_score = 0.5
        diff = stoch_k - stoch_d
        if diff > 5.0:
            cross_score = 0.8
        elif diff > 0.0:
            cross_score = 0.6
        elif diff > -5.0:
            cross_score = 0.4
        else:
            cross_score = 0.2
        total_score += (level_score * 0.6 + cross_score * 0.4) * 4.0
        max_possible += 4.0

    # MFI (weight 4.0)
    if mfi_val is not None and math.isfinite(mfi_val):
        if mfi_val < 20.0:
            mfi_score = 1.0
        elif mfi_val < 30.0:
            mfi_score = 0.7 + (30.0 - mfi_val) * 0.03
        elif mfi_val > 80.0:
            mfi_score = 0.0
        elif mfi_val > 70.0:
            mfi_score = 0.3 - (mfi_val - 70.0) * 0.03
        else:
            mfi_score = 0.5
        total_score += mfi_score * 4.0
        max_possible += 4.0

    # MACD histogram (weight 5.0)
    if macd_state.histogram is not None and math.isfinite(macd_state.histogram):
        strength = min(0.4, abs(macd_state.histogram) / price * 100.0 * 0.1)
        if macd_state.histogram > 0.0:
            macd_score = 0.6 + strength
        elif macd_state.histogram < 0.0:
            macd_score = 0.4 - strength
        else:
            macd_score = 0.5
        total_score += macd_score * 5.0
        max_possible += 5.0

    # ADX (weight 4.5)
    if (
        adx_state.adx is not None
        and adx_state.plus_di is not None
        and adx_state.minus_di is not None
    ):
        if adx_state.adx > 25.0:
            trend_strength = min(1.0, (adx_state.adx - 25.0) / 25.0)
            if adx_state.plus_di > adx_state.minus_di:
                adx_score = 0.6 + trend_strength * 0.4
            else:
                adx_score = 0.4 - trend_strength * 0.4
        else:
            adx_score = 0.5
        total_score += adx_score * 4.5
        max_possible += 4.5

    # Moving averages & 1-bar crossovers
    if sma20 is not None:
        total_score += (0.7 if price > sma20 else 0.3) * 2.0
        max_possible += 2.0
    if sma50 is not None:
        total_score += (0.75 if price > sma50 else 0.25) * 2.5
        max_possible += 2.5
    if sma200 is not None:
        total_score += (0.8 if price > sma200 else 0.2) * 3.0
        max_possible += 3.0
    if (
        prev_sma20 is not None
        and prev_sma50 is not None
        and sma20 is not None
        and sma50 is not None
        and prev_sma20 <= prev_sma50
        and sma20 > sma50
    ):
        total_score += 3.0
        max_possible += 3.0
    if (
        prev_sma50 is not None
        and prev_sma200 is not None
        and sma50 is not None
        and sma200 is not None
        and prev_sma50 <= prev_sma200
        and sma50 > sma200
    ):
        total_score += 4.0
        max_possible += 4.0

    # Bollinger Bands (weight 3.5)
    if (
        bb_state.upper is not None
        and bb_state.lower is not None
        and bb_state.width is not None
    ):
        if price < bb_state.lower:
            bb_pos = 1.0
        elif price > bb_state.upper:
            bb_pos = 0.0
        else:
            band_range = bb_state.upper - bb_state.lower
            bb_pos = 1.0 - (price - bb_state.lower) / band_range if band_range > 0.0 else 0.5
        if bb_state.width > 0.2:
            vol_factor = 0.7
        elif bb_state.width > 0.1:
            vol_factor = 0.85
        else:
            vol_factor = 1.0
        adjusted = 0.5 + (bb_pos - 0.5) * vol_factor
        total_score += adjusted * 3.5
        max_possible += 3.5

    if max_possible <= 0.0:
        return None
    return round((total_score / max_possible) * 100.0, 1)


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------


def _average_ranks(values: Sequence[float]) -> list[float]:
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        midrank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = midrank
        i = j
    return ranks


def spearman_correlation(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mx = sum(rx) / len(rx)
    my = sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx <= 0.0 or dy <= 0.0:
        return None
    return max(-1.0, min(1.0, num / (dx * dy)))


def _mean_or_none(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _t_stat(values: Sequence[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    std = statistics.stdev(values)
    if std <= 0.0:
        return None
    return mean / (std / math.sqrt(len(values)))


# ---------------------------------------------------------------------------
# Deterministic multi-regime synthetic universe generator
# ---------------------------------------------------------------------------


def _trading_days(count: int, start: date = date(2023, 1, 3)) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_clean_bar(
    day: date,
    open_p: float,
    close_p: float,
    rng: random.Random,
    vol_base: float,
    vol_mult: float = 1.0,
) -> CleanBar:
    hi_pad = abs(rng.gauss(0.0, 0.0055))
    lo_pad = abs(rng.gauss(0.0, 0.0055))
    high = max(open_p, close_p) * (1.0 + hi_pad)
    low = max(0.01, min(open_p, close_p) * (1.0 - lo_pad))
    volume = max(10_000.0, vol_base * vol_mult * math.exp(rng.gauss(0.0, 0.25)))
    return CleanBar(
        timestamp=datetime(day.year, day.month, day.day, 16, 0),
        day=day,
        open=open_p,
        high=high,
        low=low,
        close=close_p,
        volume=volume,
    )


def generate_synthetic_universe(
    *,
    num_days: int = 750,
    seed: int = 2026,
) -> tuple[list[CleanBar], dict[str, list[CleanBar]], dict[str, str]]:
    """Build a deterministic 25-stock multi-regime universe + SPY over ~3 trading years."""
    rng = random.Random(seed)
    days = _trading_days(num_days)

    # SPY benchmark: gentle uptrend with one realistic mid-sample pullback.
    spy_bars: list[CleanBar] = []
    spy_rets: list[float] = []
    spy_price = 400.0
    for idx, day in enumerate(days):
        drift = -0.0005 if 380 <= idx <= 440 else 0.00035
        ret = drift + rng.gauss(0.0, 0.0075)
        open_p = spy_price * (1.0 + rng.gauss(0.0, 0.002))
        next_p = max(10.0, spy_price * (1.0 + ret))
        spy_bars.append(_make_clean_bar(day, open_p, next_p, rng, 50_000_000.0))
        spy_rets.append(ret)
        spy_price = next_p

    cohorts = (
        ("UP", "uptrend", 5),
        ("EXT", "extended_uptrend", 5),
        ("KNIFE", "falling_knife", 5),
        ("RNG", "range", 5),
        ("FLIP", "regime_flip", 5),
    )

    series_by_symbol: dict[str, list[CleanBar]] = {}
    archetypes: dict[str, str] = {}

    for prefix, archetype, count in cohorts:
        for k in range(1, count + 1):
            sym = f"{prefix}{k}"
            archetypes[sym] = archetype
            bars: list[CleanBar] = []
            price = 100.0 + 10.0 * k
            base_anchor = price
            vol_base = 2_000_000.0 + 300_000.0 * k
            phase_offset = k * 13

            for idx, day in enumerate(days):
                spy_r = spy_rets[idx]
                vol_mult = 1.0
                if archetype == "uptrend":
                    # Persistent trend with periodic mild pullbacks (healthy continuation).
                    cycle = math.sin(2.0 * math.pi * (idx + phase_offset) / 45.0)
                    drift = 0.0011 + 0.00025 * k + 0.0012 * cycle
                    sigma = 0.0085
                    beta = 0.65
                    ret = beta * spy_r + drift + rng.gauss(0.0, sigma)
                    vol_mult = 1.25 if ret > 0 else 0.85
                elif archetype == "extended_uptrend":
                    # Strong primary uptrend with periodic blow-off bursts then short-term cools.
                    pos = (idx + phase_offset) % 55
                    if pos < 12:
                        drift = 0.0065  # parabolic burst
                        vol_mult = 1.8
                    elif pos < 20:
                        drift = -0.0040  # short-term mean reversion pullback
                        vol_mult = 1.2
                    else:
                        drift = 0.0008
                    sigma = 0.011
                    ret = 0.7 * spy_r + drift + rng.gauss(0.0, sigma)
                elif archetype == "falling_knife":
                    # Persistent downtrend with capitulation waves (RSI < 30 inside downtrend).
                    pos = (idx + phase_offset) % 50
                    if pos < 10:
                        drift = -0.0060
                        vol_mult = 1.7
                    elif pos < 16:
                        drift = 0.0015  # brief dead-cat bounce
                        vol_mult = 0.85
                    else:
                        drift = -0.0012 - 0.00015 * k
                    sigma = 0.011
                    ret = 0.55 * spy_r + drift + rng.gauss(0.0, sigma)
                elif archetype == "range":
                    # Mean-reverting around anchor with bounded oscillations.
                    gap = (base_anchor - price) / base_anchor
                    osc = 0.0035 * math.sin(2.0 * math.pi * (idx + phase_offset) / 30.0)
                    ret = 0.35 * spy_r + 0.08 * gap + osc + rng.gauss(0.0, 0.008)
                else:
                    # Regime flip: uptrend -> downtrend -> uptrend (alternating order by k).
                    segment = (idx // 250) % 3
                    bull_first = k % 2 == 1
                    bullish = (segment in (0, 2)) if bull_first else (segment == 1)
                    drift = 0.0016 if bullish else -0.0018
                    sigma = 0.010
                    ret = 0.65 * spy_r + drift + rng.gauss(0.0, sigma)
                    vol_mult = 1.2 if (bullish and ret > 0) or (not bullish and ret < 0) else 0.9

                open_p = max(1.0, price * (1.0 + rng.gauss(0.0, 0.0025)))
                next_p = max(1.0, price * (1.0 + ret))
                bars.append(_make_clean_bar(day, open_p, next_p, rng, vol_base, vol_mult))
                price = next_p

            series_by_symbol[sym] = bars

    return spy_bars, series_by_symbol, archetypes


# ---------------------------------------------------------------------------
# Live Yahoo Finance loader (optional --live mode)
# ---------------------------------------------------------------------------


def load_live_universe(
    symbols: Sequence[str],
    *,
    period: str = "3y",
) -> tuple[list[CleanBar], dict[str, list[CleanBar]], list[str]]:
    """Fetch daily candles via YahooFinanceAdapter for SPY and target symbols."""
    from adapters.market_data.yahoo_finance_adapter import YahooFinanceAdapter

    adapter = YahooFinanceAdapter()
    spy_hist = adapter.get_price_history("SPY", period=period)
    spy_bars = clean_candles(spy_hist.candles if spy_hist else [])
    if len(spy_bars) < WARMUP_BARS + max(HORIZONS):
        raise RuntimeError(
            f"Insufficient SPY history ({len(spy_bars)} bars) for period={period!r}."
        )

    series_by_symbol: dict[str, list[CleanBar]] = {}
    failed: list[str] = []
    for raw in symbols:
        sym = raw.strip().upper()
        if not sym or sym == "SPY":
            continue
        hist = adapter.get_price_history(sym, period=period)
        bars = clean_candles(hist.candles if hist else [])
        if len(bars) >= 60:
            series_by_symbol[sym] = bars
        else:
            failed.append(sym)
    return spy_bars, series_by_symbol, failed


# ---------------------------------------------------------------------------
# Walk-forward evaluation engine (strict zero-lookahead + horizon purging)
# ---------------------------------------------------------------------------


def verify_zero_lookahead(
    bars: Sequence[CleanBar],
    spy_bars: Sequence[CleanBar],
    *,
    cutoff_idx: int,
) -> bool:
    """Confirm mutating all bars strictly after ``cutoff_idx`` changes zero scores at cutoff."""
    prefix = list(bars[: cutoff_idx + 1])
    spy_prefix = list(spy_bars[: cutoff_idx + 1])
    base_report = analyze_technical(prefix, symbol="CHECK", spy_candles=spy_prefix)
    base_legacy = compute_legacy_technical_score(prefix)

    # Construct an identical cutoff slice from a mutated full series (extreme future shock).
    mutated_tail = [
        CleanBar(
            timestamp=b.timestamp,
            day=b.day,
            open=b.open * 3.0,
            high=b.high * 3.0,
            low=b.low * 3.0,
            close=b.close * 3.0,
            volume=(b.volume or 0.0) * 5.0,
        )
        for b in bars[cutoff_idx + 1 :]
    ]
    mutated_full = prefix + mutated_tail
    cutoff_day = prefix[-1].day
    re_sliced = [b for b in mutated_full if b.day <= cutoff_day]
    check_report = analyze_technical(re_sliced, symbol="CHECK", spy_candles=spy_prefix)
    check_legacy = compute_legacy_technical_score(re_sliced)

    return (
        base_report.score == check_report.score
        and base_report.horizons["short"].score == check_report.horizons["short"].score
        and base_report.horizons["medium"].score == check_report.horizons["medium"].score
        and base_report.horizons["long"].score == check_report.horizons["long"].score
        and base_legacy == check_legacy
    )


def evaluate_universe(
    spy_bars: Sequence[CleanBar],
    series_by_symbol: Mapping[str, Sequence[CleanBar]],
    *,
    mode: str,
    embargo_bars: int = 0,
    rebalance_step: int = WEEKLY_STEP_BARS,
    failed_symbols: Sequence[str] = (),
) -> dict[str, Any]:
    """Run point-in-time walk-forward evaluation across legacy TA and new TA scores."""
    spy_clean = clean_candles(spy_bars)
    spy_days = [b.day for b in spy_clean]
    spy_close_by_day = {b.day: b.close for b in spy_clean}
    n_days = len(spy_days)
    if n_days < WARMUP_BARS + min(HORIZONS) + 1:
        min_needed = WARMUP_BARS + min(HORIZONS) + 1
        raise ValueError(f"Not enough benchmark bars ({n_days}); need at least {min_needed}.")

    # Index symbol bars by calendar date for O(1) prefix lookup & exact forward returns.
    cleaned_by_symbol: dict[str, list[CleanBar]] = {}
    day_index_by_symbol: dict[str, dict[date, int]] = {}
    for sym, raw_bars in sorted(series_by_symbol.items()):
        cleaned = clean_candles(raw_bars)
        if not cleaned:
            continue
        cleaned_by_symbol[sym] = cleaned
        day_index_by_symbol[sym] = {bar.day: i for i, bar in enumerate(cleaned)}

    # Explicit zero-lookahead check on the first symbol with enough history.
    zero_lookahead_verified = False
    for sym, bars in cleaned_by_symbol.items():
        if len(bars) > WARMUP_BARS + 20:
            zero_lookahead_verified = verify_zero_lookahead(
                bars, spy_clean, cutoff_idx=WARMUP_BARS
            )
            break

    # Weekly rebalance calendar indices on SPY trading days.
    rebalance_indices = list(range(WARMUP_BARS, n_days - min(HORIZONS), rebalance_step))

    # Trailing window sufficient for all indicators (12-1m RS = 253, vol_pct = 272 -> use 300).
    indicator_window = 300

    # Per-date snapshot cache: date_idx -> signal_name -> {symbol: score}
    scores_by_date: dict[int, dict[str, dict[str, float]]] = {}
    uptrend_counts = 0
    falling_knife_counts = 0
    uptrend_cancel: dict[str, int] = {name: 0 for name in SIGNAL_NAMES}
    knife_cancel: dict[str, int] = {name: 0 for name in SIGNAL_NAMES}
    knife_false_buy: dict[str, int] = {name: 0 for name in SIGNAL_NAMES}

    for spy_idx in rebalance_indices:
        as_of_day = spy_days[spy_idx]
        spy_slice = spy_clean[max(0, spy_idx - indicator_window + 1) : spy_idx + 1]
        date_scores: dict[str, dict[str, float]] = {name: {} for name in SIGNAL_NAMES}

        for sym, bars in cleaned_by_symbol.items():
            sym_idx = day_index_by_symbol[sym].get(as_of_day)
            if sym_idx is None or sym_idx < 50:
                continue
            sym_slice = bars[max(0, sym_idx - indicator_window + 1) : sym_idx + 1]
            # Strict point-in-time guarantee: last bar day == as_of_day.
            report = analyze_technical(sym_slice, symbol=sym, spy_candles=spy_slice)
            legacy_score = compute_legacy_technical_score(sym_slice)
            if not report.has_data or legacy_score is None:
                continue

            signal_values = {
                "legacy_ta": legacy_score,
                "new_headline": report.score,
                "new_short": report.horizons["short"].score,
                "new_medium": report.horizons["medium"].score,
                "new_long": report.horizons["long"].score,
            }
            for name, val in signal_values.items():
                date_scores[name][sym] = val

            ind = report.indicators
            is_strong_uptrend = (
                report.regime.trend_regime == "uptrend"
                and ind.close is not None
                and ind.sma_50 is not None
                and ind.sma_200 is not None
                and ind.close > ind.sma_50 > ind.sma_200
                and (ind.sma_50_slope_pct is None or ind.sma_50_slope_pct > 0.0)
            )
            is_falling_knife = any(f.code == "falling_knife" for f in report.regime.risk_flags)

            if is_strong_uptrend:
                uptrend_counts += 1
                for name, val in signal_values.items():
                    if val < 55.0:
                        uptrend_cancel[name] += 1
            if is_falling_knife:
                falling_knife_counts += 1
                for name, val in signal_values.items():
                    if val > 45.0:
                        knife_cancel[name] += 1
                    if val >= 55.0:
                        knife_false_buy[name] += 1

        scores_by_date[spy_idx] = date_scores

    # Self-cancellation summary
    total_extreme_obs = uptrend_counts + falling_knife_counts
    self_cancellation: dict[str, dict[str, Any]] = {}
    for name in SIGNAL_NAMES:
        u_rate = uptrend_cancel[name] / uptrend_counts if uptrend_counts > 0 else None
        k_rate = knife_cancel[name] / falling_knife_counts if falling_knife_counts > 0 else None
        k_buy = knife_false_buy[name] / falling_knife_counts if falling_knife_counts > 0 else None
        combined = (
            (uptrend_cancel[name] + knife_cancel[name]) / total_extreme_obs
            if total_extreme_obs > 0
            else None
        )
        self_cancellation[name] = {
            "uptrend_observations": uptrend_counts,
            "uptrend_self_cancel_count": uptrend_cancel[name],
            "uptrend_self_cancel_rate": u_rate,
            "falling_knife_observations": falling_knife_counts,
            "falling_knife_self_cancel_count": knife_cancel[name],
            "falling_knife_self_cancel_rate": k_rate,
            "falling_knife_false_buy_count": knife_false_buy[name],
            "falling_knife_false_buy_rate": k_buy,
            "overall_self_cancel_rate": combined,
        }

    # Date-purged / embargoed walk-forward evaluation per horizon
    horizon_results: dict[str, dict[str, Any]] = {}
    for horizon in HORIZONS:
        min_spacing = horizon + max(0, embargo_bars)
        purged_dates: list[int] = []
        last_used: int | None = None
        for spy_idx in rebalance_indices:
            if spy_idx + horizon >= n_days:
                continue
            if last_used is None or spy_idx - last_used >= min_spacing:
                purged_dates.append(spy_idx)
                last_used = spy_idx

        per_signal: dict[str, Any] = {}
        for name in SIGNAL_NAMES:
            ics: list[float] = []
            top_q_excess: list[float] = []
            bot_q_excess: list[float] = []
            spreads: list[float] = []
            top_q_obs = 0
            top_q_hits = 0
            spread_hits = 0
            symbols_per_date: list[int] = []

            for spy_idx in purged_dates:
                start_day = spy_days[spy_idx]
                end_day = spy_days[spy_idx + horizon]
                spy_start = spy_close_by_day[start_day]
                spy_end = spy_close_by_day[end_day]
                spy_fwd = (spy_end / spy_start) - 1.0

                sym_scores = scores_by_date.get(spy_idx, {}).get(name, {})
                paired: list[tuple[str, float, float]] = []
                for sym, score in sym_scores.items():
                    idx_map = day_index_by_symbol[sym]
                    i0 = idx_map.get(start_day)
                    i1 = idx_map.get(end_day)
                    if i0 is None or i1 is None:
                        continue
                    c0 = cleaned_by_symbol[sym][i0].close
                    c1 = cleaned_by_symbol[sym][i1].close
                    excess = ((c1 / c0) - 1.0) - spy_fwd
                    if math.isfinite(excess):
                        paired.append((sym, score, excess))

                if len(paired) < 5:
                    continue

                symbols_per_date.append(len(paired))
                paired.sort(key=lambda item: (-item[1], item[0]))

                ic = spearman_correlation([p[1] for p in paired], [p[2] for p in paired])
                if ic is not None:
                    ics.append(ic)

                q_size = max(1, len(paired) // 5)
                top_q = paired[:q_size]
                bot_q = paired[-q_size:]
                top_mean = sum(p[2] for p in top_q) / q_size
                bot_mean = sum(p[2] for p in bot_q) / q_size
                spread = top_mean - bot_mean

                top_q_excess.append(top_mean)
                bot_q_excess.append(bot_mean)
                spreads.append(spread)
                if spread > 0.0:
                    spread_hits += 1
                for item in top_q:
                    top_q_obs += 1
                    if item[2] > 0.0:
                        top_q_hits += 1

            per_signal[name] = {
                "purged_dates_evaluated": len(spreads),
                "mean_symbols_per_date": _mean_or_none([float(x) for x in symbols_per_date]),
                "mean_spearman_ic": _mean_or_none(ics),
                "ic_t_stat": _t_stat(ics),
                "top_quintile_mean_excess": _mean_or_none(top_q_excess),
                "bottom_quintile_mean_excess": _mean_or_none(bot_q_excess),
                "top_minus_bottom_mean_excess": _mean_or_none(spreads),
                "spread_t_stat": _t_stat(spreads),
                "top_quintile_excess_hit_rate": (
                    top_q_hits / top_q_obs if top_q_obs > 0 else None
                ),
                "spread_positive_rate": (
                    spread_hits / len(spreads) if spreads else None
                ),
            }

        horizon_results[f"{horizon}d"] = {
            "horizon_days": horizon,
            "min_rebalance_spacing_days": min_spacing,
            "purged_rebalance_dates": len(purged_dates),
            "signals": per_signal,
        }

    return {
        "mode": mode,
        "caveat": SURVIVORSHIP_CAVEAT,
        "zero_lookahead_verified": zero_lookahead_verified,
        "dataset": {
            "benchmark": "SPY",
            "benchmark_bars": n_days,
            "date_range": [spy_days[0].isoformat(), spy_days[-1].isoformat()],
            "symbols_evaluated": len(cleaned_by_symbol),
            "symbols_failed": list(failed_symbols),
            "weekly_rebalance_dates": len(rebalance_indices),
            "embargo_bars": embargo_bars,
        },
        "self_cancellation": self_cancellation,
        "horizons": horizon_results,
    }


# ---------------------------------------------------------------------------
# Report formatting & CLI
# ---------------------------------------------------------------------------


def _fmt_pct(value: float | None, width: int = 7) -> str:
    return " " * (width - 3) + "n/a" if value is None else f"{value * 100:+{width - 1}.2f}%"


def _fmt_rate(value: float | None, width: int = 6) -> str:
    return " " * (width - 3) + "n/a" if value is None else f"{value * 100:{width - 1}.1f}%"


def _fmt_num(value: float | None, width: int = 7, decimals: int = 3) -> str:
    return " " * (width - 3) + "n/a" if value is None else f"{value:+{width}.{decimals}f}"


def format_audit_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    bar = "=" * 96
    lines.append(bar)
    lines.append(f"DAILY TECHNICAL SIGNAL DIAGNOSTIC AUDIT ({report['mode'].upper()} MODE)")
    lines.append(bar)
    lines.append(report["caveat"])
    lines.append("")

    ds = report["dataset"]
    lines.append(
        f"Benchmark: {ds['benchmark']} ({ds['benchmark_bars']} bars, "
        f"{ds['date_range'][0]} -> {ds['date_range'][1]}) | "
        f"Symbols: {ds['symbols_evaluated']} (failed: {len(ds['symbols_failed'])})"
    )
    lines.append(
        f"Weekly rebalance dates: {ds['weekly_rebalance_dates']} | "
        f"Embargo bars: {ds['embargo_bars']} | "
        f"Zero-lookahead check: {'PASS' if report['zero_lookahead_verified'] else 'FAIL'}"
    )

    lines.append("")
    lines.append("1) Self-Cancellation Audit (Strong Uptrends score<55 | Falling Knives score>45)")
    sc_header = (
        f"{'Signal':<15} {'UpObs':>6} {'UpCancel%':>10} "
        f"{'KnifeObs':>9} {'KnifeCanc%':>11} {'KnifeBuy%':>10} {'Overall%':>9}"
    )
    lines.append(sc_header)
    lines.append("-" * len(sc_header))
    for name in SIGNAL_NAMES:
        sc = report["self_cancellation"][name]
        lines.append(
            f"{name:<15} {sc['uptrend_observations']:>6d} "
            f"{_fmt_rate(sc['uptrend_self_cancel_rate'], 10)} "
            f"{sc['falling_knife_observations']:>9d} "
            f"{_fmt_rate(sc['falling_knife_self_cancel_rate'], 11)} "
            f"{_fmt_rate(sc['falling_knife_false_buy_rate'], 10)} "
            f"{_fmt_rate(sc['overall_self_cancel_rate'], 9)}"
        )

    lines.append("")
    lines.append("2) Purged Walk-Forward Excess Return vs. SPY (Non-Overlapping Rebalance Dates)")
    wf_header = (
        f"{'Signal':<15} {'Dates':>5} {'IC':>7} {'t(IC)':>7} "
        f"{'TopQ':>8} {'BotQ':>8} {'T-B':>8} {'t(T-B)':>7} {'TopHit%':>8} {'Sprd+%':>7}"
    )
    for h_key in ("5d", "20d", "60d"):
        h = report["horizons"][h_key]
        lines.append("")
        lines.append(
            f"Horizon: {h_key} (min spacing: {h['min_rebalance_spacing_days']} trading days, "
            f"purged dates: {h['purged_rebalance_dates']})"
        )
        lines.append(wf_header)
        lines.append("-" * len(wf_header))
        for name in SIGNAL_NAMES:
            m = h["signals"][name]
            lines.append(
                f"{name:<15} {m['purged_dates_evaluated']:>5d} "
                f"{_fmt_num(m['mean_spearman_ic'], 7, 3)} "
                f"{_fmt_num(m['ic_t_stat'], 7, 2)} "
                f"{_fmt_pct(m['top_quintile_mean_excess'], 8)} "
                f"{_fmt_pct(m['bottom_quintile_mean_excess'], 8)} "
                f"{_fmt_pct(m['top_minus_bottom_mean_excess'], 8)} "
                f"{_fmt_num(m['spread_t_stat'], 7, 2)} "
                f"{_fmt_rate(m['top_quintile_excess_hit_rate'], 8)} "
                f"{_fmt_rate(m['spread_positive_rate'], 7)}"
            )

    lines.append("")
    lines.append(
        "Columns: IC=mean cross-sectional Spearman rank IC on purged dates, TopQ/BotQ=mean "
        "forward excess return vs SPY, T-B=TopQ minus BotQ spread, TopHit%=share of TopQ picks "
        "beating SPY, Sprd+%=share of purged dates with TopQ > BotQ."
    )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Offline diagnostic audit comparing legacy TA scoring against "
            "core/analysis/technical/ across regimes and purged walk-forward horizons."
        )
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--synthetic",
        action="store_true",
        help="Run on deterministic multi-regime synthetic universe (default).",
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Fetch Yahoo Finance daily bars for SEED_UNIVERSE (or --symbols) + SPY.",
    )
    parser.add_argument(
        "--symbols",
        default=None,
        help="Comma-separated tickers for --live mode (defaults to 50-stock SEED_UNIVERSE).",
    )
    parser.add_argument(
        "--period",
        default="3y",
        help="Yahoo Finance history period for --live mode (e.g. 3y or 5y; default 3y).",
    )
    parser.add_argument(
        "--embargo-bars",
        type=int,
        default=0,
        help=(
            "Additional embargo trading bars beyond exact non-overlapping "
            "horizon spacing (default 0)."
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=2026,
        help="Random seed for --synthetic mode (default 2026).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON instead of the formatted table.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.live:
            symbols = (
                [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
                if args.symbols
                else sorted(SEED_UNIVERSE)
            )
            spy_bars, series_by_symbol, failed = load_live_universe(symbols, period=args.period)
            report = evaluate_universe(
                spy_bars,
                series_by_symbol,
                mode="live",
                embargo_bars=args.embargo_bars,
                failed_symbols=failed,
            )
        else:
            spy_bars, series_by_symbol, _ = generate_synthetic_universe(seed=args.seed)
            report = evaluate_universe(
                spy_bars,
                series_by_symbol,
                mode="synthetic",
                embargo_bars=args.embargo_bars,
            )
    except Exception as exc:
        print(f"[evaluate-technical-signals] {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_audit_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
