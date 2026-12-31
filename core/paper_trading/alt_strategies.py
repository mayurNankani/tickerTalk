"""Complementary intraday paper-trading strategies for side-by-side comparison.

Pure domain module: zero I/O, no clock reads, and no external dependencies.
Supports:
  - ``vwap_pullback`` (VWAP Pullback-in-Trend)
  - ``orb_rvol`` (Opening Range Breakout + RVOL)
  - ``vwap_reversion`` (Intraday VWAP Mean Reversion)
  - ``defensive_rs`` (Defensive Low-Vol & Relative-Strength)
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from core.paper_trading import constants as c
from core.paper_trading.calendar import (
    MARKET_TZ,
    Session,
    is_covered,
    last_completed_minute,
    session_for,
    to_market_time,
)
from core.paper_trading.features import (
    PROBLEM_CALENDAR,
    PROBLEM_CLOSED,
    Features,
    MinuteBar,
    compute_features,
    session_bars,
)
from core.paper_trading.flags import ordered_flags
from core.paper_trading.models import EntryOrder, PortfolioState
from core.paper_trading.profiles import TradingProfile
from core.paper_trading.ranking import Ranked, Ranker, rank
from core.paper_trading.shadow_rankers import (
    VwapPullbackContrastRanker,
    _cross_sectional_zscores,
)
from core.paper_trading.sizing import stop_fraction
from core.paper_trading.strategy import (
    DOES_NOT_QUALIFY,
    QUALIFIES,
    STATUS_ENTRIES_SELECTED,
    STATUS_NO_ENTRIES,
    EntryDecision,
    Signal,
    _known,
    _limit_codes,
    _loss_codes,
    _PROBLEM_TEXT,
    _size,
    evaluate_entries,
)

# Strategy-specific constants.
PULLBACK_MIN_HIGH_VWAP_RATIO = 1.005
PULLBACK_MIN_FRAC_ABOVE_VWAP = 0.65
PULLBACK_MIN_VWAP_DISTANCE = 0.0005
PULLBACK_MAX_VWAP_DISTANCE = 0.0045

ORB_MIN_BARS = 15
ORB_MIN_WIDTH = 0.0035
ORB_MAX_WIDTH = 0.025
ORB_MIN_BREAKOUT_RATIO = 1.001
ORB_MAX_BREAKOUT_RATIO = 1.015
ORB_MIN_RVOL_15M = 1.3

REVERSION_MAX_CRASH_MEDIAN_30M = -0.015
REVERSION_MIN_STRETCH = 0.010
REVERSION_VOL_STRETCH_MULT = 2.0
REVERSION_MAX_VOL_MULTIPLE = 2.0

DEFENSIVE_MIN_EXCESS_60M = 0.004


@dataclass(frozen=True)
class IntradayContext:
    """Extra per-symbol intraday metrics derived strictly from bars <= ``last``."""

    return_5m: float | None
    return_60m: float | None
    intraday_high: float | None
    frac_above_vwap_60m: float | None
    or_high: float | None
    or_low: float | None
    or_width: float | None
    rvol_15m: float | None


def _compute_intraday_context(
    observed: Mapping[datetime, MinuteBar],
    session: Session,
    last: datetime,
) -> IntradayContext:
    last_bar = observed.get(last)
    if last_bar is None:
        return IntradayContext(None, None, None, None, None, None, None, None)

    ordered = [observed[m] for m in sorted(observed)]
    intraday_high = max(bar.high for bar in ordered)

    # 5-minute return (anchor at last - 5m, or earliest bar in [last - 5m, last - 1m]).
    target_5m = last - timedelta(minutes=5)
    anchor_5m = observed.get(target_5m)
    if anchor_5m is None:
        candidates_5m = [b for b in ordered if target_5m <= b.minute < last]
        anchor_5m = candidates_5m[0] if candidates_5m else None
    return_5m = (last_bar.close / anchor_5m.close - 1.0) if anchor_5m is not None else None

    # 60-minute return & fraction of last 60m spent above running session VWAP.
    window_60m_start = max(session.open_at, last - timedelta(minutes=60))
    window_60m = [b for b in ordered if window_60m_start <= b.minute <= last]
    anchor_60m = window_60m[0] if window_60m and window_60m[0].minute < last else None
    return_60m = (last_bar.close / anchor_60m.close - 1.0) if anchor_60m is not None else None

    cum_vol = 0.0
    cum_val = 0.0
    above_count = 0
    window_count = 0
    for bar in ordered:
        cum_vol += bar.volume
        cum_val += bar.trade_value
        if bar.minute >= window_60m_start:
            window_count += 1
            if cum_vol > 0:
                running_vwap = cum_val / cum_vol
                if bar.close > running_vwap:
                    above_count += 1
    frac_above_vwap_60m = (above_count / window_count) if window_count > 0 else None

    # Opening range (09:30-09:59 inclusive).
    or_end = session.open_at + timedelta(minutes=29)
    or_bars = [b for b in ordered if session.open_at <= b.minute <= or_end]
    if len(or_bars) >= ORB_MIN_BARS:
        or_high = max(b.high for b in or_bars)
        or_low = min(b.low for b in or_bars)
        or_width = (or_high - or_low) / or_low if or_low > 0 else None
    else:
        or_high = or_low = or_width = None

    # Trailing 15m volume vs average 15m volume since open.
    trailing_start = last - timedelta(minutes=14)
    trailing_15m_vol = sum(b.volume for b in ordered if b.minute >= trailing_start)
    total_vol = sum(b.volume for b in ordered)
    elapsed_minutes = int((last - session.open_at).total_seconds() // 60) + 1
    avg_15m_vol = (total_vol / elapsed_minutes) * 15.0 if elapsed_minutes > 0 else 0.0
    rvol_15m = (trailing_15m_vol / avg_15m_vol) if avg_15m_vol > 0 else None

    return IntradayContext(
        return_5m=return_5m,
        return_60m=return_60m,
        intraday_high=intraday_high,
        frac_above_vwap_60m=frac_above_vwap_60m,
        or_high=or_high,
        or_low=or_low,
        or_width=or_width,
        rvol_15m=rvol_15m,
    )


def _rank_from_scores(scores: Mapping[str, float]) -> tuple[Ranked, ...]:
    scored = [
        (symbol, float(value))
        for symbol, value in scores.items()
        if math.isfinite(value)
    ]
    scored.sort(key=lambda item: (-item[1], item[0]))
    return tuple(Ranked(sym, pos, val) for pos, (sym, val) in enumerate(scored, start=1))


def _score_orb_rvol(
    rows: Sequence[Features],
    contexts: Mapping[str, IntradayContext],
) -> tuple[str, tuple[Ranked, ...]]:
    breakout_vals: dict[str, float] = {}
    rvol_vals: dict[str, float] = {}
    for row in rows:
        ctx = contexts.get(row.symbol)
        if (
            ctx is None
            or ctx.or_high is None
            or ctx.or_low is None
            or ctx.or_high <= ctx.or_low
            or ctx.rvol_15m is None
            or not math.isfinite(ctx.rvol_15m)
        ):
            continue
        breakout_vals[row.symbol] = (row.close - ctx.or_high) / (ctx.or_high - ctx.or_low)
        rvol_vals[row.symbol] = ctx.rvol_15m

    if len(breakout_vals) >= 2:
        b_z = _cross_sectional_zscores(breakout_vals)
        r_z = _cross_sectional_zscores(rvol_vals)
        scores = {sym: 0.5 * b_z[sym] + 0.5 * r_z[sym] for sym in breakout_vals}
    else:
        scores = {
            sym: breakout_vals[sym] + math.log(max(rvol_vals[sym], 1e-6))
            for sym in breakout_vals
        }
    return "rule-orb-rvol-v1", _rank_from_scores(scores)


def _score_vwap_reversion(rows: Sequence[Features]) -> tuple[str, tuple[Ranked, ...]]:
    scale = math.sqrt(c.MOMENTUM_WINDOW_MINUTES)
    scores: dict[str, float] = {}
    for row in rows:
        if row.vwap_distance is None or not math.isfinite(row.vwap_distance):
            continue
        expected_30m_vol = max(row.volatility, c.RANK_VOLATILITY_FLOOR) * scale
        scores[row.symbol] = (-row.vwap_distance) / expected_30m_vol
    return "rule-vwap-reversion-v1", _rank_from_scores(scores)


def _score_defensive_rs(
    rows: Sequence[Features],
    contexts: Mapping[str, IntradayContext],
    median_return_60m: float,
) -> tuple[str, tuple[Ranked, ...]]:
    scale = math.sqrt(60.0)
    excess_over_vol: dict[str, float] = {}
    neg_log_vol: dict[str, float] = {}
    for row in rows:
        ctx = contexts.get(row.symbol)
        if ctx is None or ctx.return_60m is None or not math.isfinite(ctx.return_60m):
            continue
        vol = max(row.volatility, c.RANK_VOLATILITY_FLOOR)
        excess_over_vol[row.symbol] = (ctx.return_60m - median_return_60m) / (vol * scale)
        neg_log_vol[row.symbol] = -math.log(vol)

    rs_z = _cross_sectional_zscores(excess_over_vol)
    vol_z = _cross_sectional_zscores(neg_log_vol)
    scores = {sym: 0.5 * rs_z[sym] + 0.5 * vol_z[sym] for sym in excess_over_vol}
    return "rule-defensive-rs-v1", _rank_from_scores(scores)


def _qualifies_for_profile(
    profile: TradingProfile,
    features: Features,
    ctx: IntradayContext,
    *,
    median_volatility: float,
    median_return_60m: float | None,
) -> tuple[bool, str]:
    kind = profile.strategy_kind
    if features.vwap is None or features.vwap_distance is None:
        return False, "VWAP unavailable"

    if kind == "vwap_pullback":
        has_trend = (
            ctx.return_60m is not None
            and ctx.return_60m > 0.0
            and ctx.intraday_high is not None
            and ctx.intraday_high >= features.vwap * PULLBACK_MIN_HIGH_VWAP_RATIO - c.EPSILON
            and ctx.frac_above_vwap_60m is not None
            and ctx.frac_above_vwap_60m >= PULLBACK_MIN_FRAC_ABOVE_VWAP - c.EPSILON
        )
        in_zone = (
            PULLBACK_MIN_VWAP_DISTANCE - c.EPSILON
            <= features.vwap_distance
            <= PULLBACK_MAX_VWAP_DISTANCE + c.EPSILON
        )
        stabilized = ctx.return_5m is not None and ctx.return_5m > 0.0
        ok = has_trend and in_zone and stabilized
        why = (
            f"60m: {ctx.return_60m:+.2%}" if ctx.return_60m is not None else "60m: n/a"
        ) + (
            f" · VWAP dist: {features.vwap_distance:+.2%}"
            f" · 5m: {ctx.return_5m:+.2%}" if ctx.return_5m is not None else " · 5m: n/a"
        )
        return ok, why

    if kind == "orb_rvol":
        has_or = (
            ctx.or_high is not None
            and ctx.or_low is not None
            and ctx.or_width is not None
            and ORB_MIN_WIDTH - c.EPSILON <= ctx.or_width <= ORB_MAX_WIDTH + c.EPSILON
        )
        breakout = (
            has_or
            and features.close >= ctx.or_high * ORB_MIN_BREAKOUT_RATIO - c.EPSILON
            and features.close <= ctx.or_high * ORB_MAX_BREAKOUT_RATIO + c.EPSILON
            and features.close > features.vwap + c.EPSILON
            and ctx.rvol_15m is not None
            and ctx.rvol_15m >= ORB_MIN_RVOL_15M - c.EPSILON
        )
        or_text = f"ORH ${ctx.or_high:,.2f}" if ctx.or_high is not None else "OR n/a"
        rvol_text = f"RVOL {ctx.rvol_15m:.2f}x" if ctx.rvol_15m is not None else "RVOL n/a"
        return breakout, f"{or_text} · {rvol_text} · VWAP ${features.vwap:,.2f}"

    if kind == "vwap_reversion":
        stretch_threshold = max(
            REVERSION_MIN_STRETCH,
            REVERSION_VOL_STRETCH_MULT * features.volatility * math.sqrt(c.MOMENTUM_WINDOW_MINUTES),
        )
        stretched = features.vwap_distance <= -stretch_threshold + c.EPSILON
        turning_up = ctx.return_5m is not None and ctx.return_5m > 0.0
        vol_ok = median_volatility <= 0.0 or features.volatility < REVERSION_MAX_VOL_MULTIPLE * median_volatility
        ok = stretched and turning_up and vol_ok
        r5 = f"{ctx.return_5m:+.2%}" if ctx.return_5m is not None else "n/a"
        return ok, f"VWAP dist: {features.vwap_distance:+.2%} (need <= {-stretch_threshold:+.2%}) · 5m: {r5}"

    if kind == "defensive_rs":
        above_vwap = features.close > features.vwap + c.EPSILON
        excess_60m = (
            (ctx.return_60m - median_return_60m)
            if (ctx.return_60m is not None and median_return_60m is not None)
            else None
        )
        rs_ok = excess_60m is not None and excess_60m >= DEFENSIVE_MIN_EXCESS_60M - c.EPSILON
        low_vol = features.volatility <= median_volatility + c.EPSILON
        ok = above_vwap and rs_ok and low_vol
        ex_text = f"{excess_60m:+.2%}" if excess_60m is not None else "n/a"
        return ok, f"Excess 60m: {ex_text} · Vol: {features.volatility:.4f} (med {median_volatility:.4f})"

    raise ValueError(f"Unsupported strategy_kind: {kind}")


def _stop_for_profile(
    profile: TradingProfile, features: Features, ctx: IntradayContext
) -> float:
    if profile.strategy_kind == "orb_rvol":
        if ctx.or_high is not None and ctx.or_low is not None and features.close > 0:
            or_midpoint = 0.5 * (ctx.or_high + ctx.or_low)
            raw = 1.0 - or_midpoint / features.close
            return min(profile.stop_max_fraction, max(profile.stop_min_fraction, raw))
        return profile.stop_max_fraction
    return stop_fraction(
        features.volatility,
        multiple=profile.stop_volatility_multiple,
        min_fraction=profile.stop_min_fraction,
        max_fraction=profile.stop_max_fraction,
    )


def evaluate_profile_entries(
    *,
    profile: TradingProfile,
    as_of: str | datetime,
    watchlist: Mapping[str, str | None],
    bars_by_symbol: Mapping[str, Sequence[Mapping]],
    portfolio: PortfolioState,
    shadow_rankers: Sequence[Ranker] = (),
    use_vwap: bool = True,
) -> EntryDecision:
    """Evaluate entries for any TradingProfile (momentum or complementary intraday strategy)."""
    if profile.strategy_kind == "momentum":
        return evaluate_entries(
            as_of=as_of,
            watchlist=watchlist,
            bars_by_symbol=bars_by_symbol,
            portfolio=portfolio,
            shadow_rankers=shadow_rankers,
            use_vwap=use_vwap,
            min_return_30m=profile.min_return_30m,
        )

    now = to_market_time(as_of)
    last = last_completed_minute(now)
    session = session_for(last.date())

    results = {
        symbol: compute_features(symbol, bars_by_symbol.get(symbol, ()), now, use_vwap=use_vwap)
        for symbol in sorted(watchlist)
    }
    contexts: dict[str, IntradayContext] = {}
    if session is not None:
        for symbol in sorted(watchlist):
            observed = session_bars(bars_by_symbol.get(symbol, ()), session, last)
            contexts[symbol] = _compute_intraday_context(observed, session, last)
    else:
        empty_ctx = IntradayContext(None, None, None, None, None, None, None, None)
        contexts = {symbol: empty_ctx for symbol in watchlist}

    rows = tuple(item.features for item in results.values() if item.features is not None)
    coverage = len(rows) / len(watchlist) if watchlist else 0.0
    breadth = (
        sum(row.vwap is not None and row.close > row.vwap for row in rows) / len(rows)
        if rows
        else 0.0
    )
    covered_enough = coverage >= c.MIN_WATCHLIST_COVERAGE - c.EPSILON
    median_volatility = statistics.median(row.volatility for row in rows) if rows else 0.0
    median_return_30m = statistics.median(row.return_30m for row in rows) if rows else 0.0
    ret_60m_values = [
        contexts[row.symbol].return_60m
        for row in rows
        if contexts[row.symbol].return_60m is not None
    ]
    median_return_60m = statistics.median(ret_60m_values) if ret_60m_values else None

    if profile.strategy_kind == "vwap_reversion":
        broad_enough = (
            bool(rows)
            and breadth >= profile.min_breadth_above_vwap - c.EPSILON
            and median_return_30m >= REVERSION_MAX_CRASH_MEDIAN_30M - c.EPSILON
        )
    else:
        broad_enough = bool(rows) and breadth >= profile.min_breadth_above_vwap - c.EPSILON

    if profile.strategy_kind == "vwap_pullback":
        pullback_ranker = VwapPullbackContrastRanker()
        ranker_id = pullback_ranker.ranker_id
        ranking = rank(rows, pullback_ranker)
    elif profile.strategy_kind == "orb_rvol":
        ranker_id, ranking = _score_orb_rvol(rows, contexts)
    elif profile.strategy_kind == "vwap_reversion":
        ranker_id, ranking = _score_vwap_reversion(rows)
    elif profile.strategy_kind == "defensive_rs":
        ranker_id, ranking = _score_defensive_rs(rows, contexts, median_return_60m or 0.0)
    else:
        raise ValueError(f"Unsupported strategy_kind: {profile.strategy_kind}")

    shadow_scores: dict[str, dict[str, float]] = {}
    for shadow in shadow_rankers if use_vwap else ():
        try:
            shadow_scores[shadow.ranker_id] = {
                item.symbol: item.score for item in rank(rows, shadow)
            }
        except Exception:
            shadow_scores[getattr(shadow, "ranker_id", "unknown")] = {}

    market_open = session is not None and session.open_at <= last < session.close_at
    first_entry = (
        datetime.combine(session.day, time(*profile.entry_start_time), MARKET_TZ)
        if session is not None
        else None
    )
    if session is not None:
        configured_end = (
            datetime.combine(session.day, time(*profile.entry_end_time), MARKET_TZ)
            if profile.entry_end_time is not None
            else session.last_entry_minute
        )
        last_entry = min(configured_end, session.last_entry_minute)
    else:
        last_entry = None

    global_codes = _loss_codes(portfolio) + _limit_codes(
        portfolio,
        portfolio.pending_entries,
        max_entries=profile.max_new_entries_per_day,
        max_positions=profile.max_positions,
    )
    time_status = None
    if not is_covered(last.date()):
        time_status = "calendar_unavailable"
    elif not market_open:
        time_status = "market_closed"
    elif first_entry is not None and last < first_entry:
        time_status = "too_early"
        global_codes.append("too_early")
    elif last_entry is not None and last > last_entry:
        time_status = "too_close_to_close"
        global_codes.append("near_close")

    if market_open and first_entry is not None and last >= first_entry:
        if not covered_enough:
            global_codes.append("low_coverage")
        if use_vwap and rows and not broad_enough:
            global_codes.append("weak_breadth")

    held = {item.symbol for item in portfolio.positions} | {
        item.symbol for item in portfolio.pending_entries
    }
    codes: dict[str, list[str]] = {}
    qualifies: dict[str, bool] = {}
    why_text: dict[str, str] = {}
    stops: dict[str, float] = {}

    for symbol, result in results.items():
        features = result.features
        sector = watchlist[symbol]
        symbol_codes = list(global_codes)
        if not use_vwap:
            symbol_codes.append("vwap_disabled")
        if result.problem:
            symbol_codes.append(result.problem)
        if result.has_gaps and result.problem not in {PROBLEM_CALENDAR, PROBLEM_CLOSED}:
            symbol_codes.append("data_gaps")
        if not _known(sector):
            symbol_codes.append("sector_unknown")
        if symbol in held:
            symbol_codes.append("already_held")
        if symbol in portfolio.symbols_entered_today:
            symbol_codes.append("already_traded_today")

        if features is None or not use_vwap:
            qualifies[symbol] = False
            why_text[symbol] = (
                "VWAP rules disabled today"
                if features is not None and not use_vwap
                else _PROBLEM_TEXT.get(result.problem or "", "Not enough price data yet")
            )
        else:
            ok, reason = _qualifies_for_profile(
                profile,
                features,
                contexts[symbol],
                median_volatility=median_volatility,
                median_return_60m=median_return_60m,
            )
            qualifies[symbol] = ok
            why_text[symbol] = reason
            stops[symbol] = _stop_for_profile(profile, features, contexts[symbol])
            if features.vwap_coverage < c.PARTIAL_VWAP_COVERAGE:
                symbol_codes.append("partial_day_average")
            if (
                len(rows) >= c.CHOPPY_MIN_COVERED
                and median_volatility > 0
                and features.volatility >= c.CHOPPY_VOLATILITY_MULTIPLE * median_volatility
            ):
                symbol_codes.append("choppy")
            if ok and symbol not in held:
                preview = _size(
                    features.close,
                    stops[symbol],
                    sector,
                    portfolio,
                    portfolio.pending_entries,
                    profile=profile,
                )
                if preview.block_code:
                    symbol_codes.append(preview.block_code)
        codes[symbol] = symbol_codes

    orders: list[EntryOrder] = []
    if time_status:
        status = time_status
    elif last.minute % c.ENTRY_INTERVAL_MINUTES != 0:
        status = "waiting_for_check"
    elif not portfolio.automation_enabled:
        status = "automation_off"
    elif portfolio.daily_loss_halted or portfolio.weekly_loss_halted:
        status = "loss_limit"
    elif not covered_enough:
        status = "low_coverage"
    elif not use_vwap:
        status = STATUS_NO_ENTRIES
    elif not broad_enough:
        status = "weak_breadth"
    else:
        pending = list(portfolio.pending_entries)
        for item in ranking:
            symbol = item.symbol
            features = results[symbol].features
            if (
                features is None
                or not qualifies[symbol]
                or symbol in held
                or symbol in portfolio.symbols_entered_today
                or features.vwap_coverage < c.PARTIAL_VWAP_COVERAGE - c.EPSILON
            ):
                continue
            limits = _limit_codes(
                portfolio,
                pending,
                max_entries=profile.max_new_entries_per_day,
                max_positions=profile.max_positions,
            )
            if limits:
                codes[symbol].extend(limits)
                continue
            sector = watchlist[symbol]
            sized = _size(
                features.close,
                stops[symbol],
                sector,
                portfolio,
                pending,
                profile=profile,
            )
            if sized.block_code:
                codes[symbol].append(sized.block_code)
                continue
            order = EntryOrder(
                symbol=symbol,
                rank=item.rank,
                score=item.score,
                bar_at=last.isoformat(),
                reference_price=features.close,
                quantity=sized.quantity,
                notional=sized.notional,
                stop_fraction=sized.stop_fraction,
                risk_amount=sized.risk_amount,
                sector=sector,
            )
            pending.append(order)
            orders.append(order)
        status = STATUS_ENTRIES_SELECTED if orders else STATUS_NO_ENTRIES

    ranks = {item.symbol: item for item in ranking}
    unranked = len(results) + 1
    ordered_symbols = sorted(
        results, key=lambda name: (ranks[name].rank if name in ranks else unranked, name)
    )
    signals = tuple(
        Signal(
            symbol=symbol,
            rank=ranks[symbol].rank if symbol in ranks else None,
            score=ranks[symbol].score if symbol in ranks else None,
            qualifies=qualifies[symbol],
            label=QUALIFIES if qualifies[symbol] else DOES_NOT_QUALIFY,
            why=why_text[symbol],
            bar_at=last.isoformat(),
            flags=ordered_flags(codes[symbol]),
            features=results[symbol].features,
        )
        for symbol in ordered_symbols
    )
    return EntryDecision(
        status=status,
        bar_at=last.isoformat(),
        signals=signals,
        orders=tuple(orders),
        coverage=coverage,
        breadth_above_vwap=breadth,
        ranker_id=ranker_id,
        shadow_scores=shadow_scores,
    )
