"""Offline read-only evaluator comparing RuleRanker against shadow rankers.

Reads ``cycles``, ``check_signals``, ``shadow_scores``, and ``outcomes`` from the local
TickerTradeLab SQLite database in read-only URI mode and evaluates each ranker across
realized ``15m``, ``30m``, ``60m``, and ``close`` returns.

Usage:
    python -m scripts.evaluate_paper_shadow_rankers [--db PATH] [--json]
    python scripts/evaluate_paper_shadow_rankers.py [--db PATH] [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Allow direct invocation (`python scripts/evaluate_paper_shadow_rankers.py`).
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.paper_trading import constants as c
from core.paper_trading.calendar import to_market_time
from core.paper_trading.features import Features
from core.paper_trading.paths import resolve_db_path
from core.paper_trading.ranking import RuleRanker

HORIZONS: tuple[str, ...] = ("15m", "30m", "60m", "close")
# PaperTradingRepository.resolve_outcomes writes status='observed'; accept 'ok' too for fixtures.
OBSERVED_OUTCOME_STATUSES: frozenset[str] = frozenset({"observed", "ok"})
MIN_SCREENING_TRADING_DAYS = 40
RECOMMENDED_SCREENING_TRADING_DAYS_MAX = 60
MIN_SCREENING_CLOSED_TRADES = 100
OPERATIONAL_SHAKEOUT_DAYS = 5


@dataclass(frozen=True)
class _OutcomePoint:
    gross_return: float
    net_return: float


def _average_ranks(values: Sequence[float]) -> list[float]:
    """Return 1-based midranks for tie-safe Spearman correlation."""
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
    """Tie-aware Spearman rank correlation; None when fewer than 2 items or zero variance."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    mean_x = sum(rx) / len(rx)
    mean_y = sum(ry) / len(ry)
    numerator = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry, strict=True))
    denom_x = math.sqrt(sum((a - mean_x) ** 2 for a in rx))
    denom_y = math.sqrt(sum((b - mean_y) ** 2 for b in ry))
    if denom_x <= 0.0 or denom_y <= 0.0:
        return None
    return max(-1.0, min(1.0, numerator / (denom_x * denom_y)))


def _connect_readonly(db_path: str) -> sqlite3.Connection:
    resolved = Path(db_path).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"SQLite database not found: {resolved}")
    conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _reconstruct_rule_score(features_json: str | None) -> float | None:
    if not features_json:
        return None
    try:
        payload = json.loads(features_json)
        feature_row = Features(**payload)
        scores = RuleRanker().score([feature_row])
        value = scores.get(feature_row.symbol)
        return float(value) if value is not None and math.isfinite(value) else None
    except Exception:
        return None


def _market_day_iso(timestamp: str) -> str:
    return to_market_time(timestamp).date().isoformat()


def _read_readiness(db: sqlite3.Connection) -> dict[str, Any]:
    total_complete_days = int(
        db.execute("SELECT COUNT(*) FROM complete_trading_days").fetchone()[0]
    )
    total_trading_days = int(db.execute("SELECT COUNT(*) FROM trading_days").fetchone()[0])
    total_closed_trades = int(
        db.execute("SELECT COUNT(*) FROM trades WHERE side = 'SELL'").fetchone()[0]
    )
    cohort = db.execute("SELECT * FROM frozen_cohort WHERE id = 1").fetchone()
    if cohort is None:
        return {
            "phase": "operational_shakeout",
            "frozen_cohort_started": False,
            "frozen_cohort_start_at": None,
            "frozen_strategy_version": None,
            "cohort_modified": False,
            "modified_reason": None,
            "total_trading_days": total_trading_days,
            "total_complete_trading_days": total_complete_days,
            "post_freeze_complete_trading_days": 0,
            "total_closed_trades": total_closed_trades,
            "post_freeze_closed_trades": 0,
            "target_trading_days": [
                MIN_SCREENING_TRADING_DAYS,
                RECOMMENDED_SCREENING_TRADING_DAYS_MAX,
            ],
            "target_closed_trades": MIN_SCREENING_CLOSED_TRADES,
            "gate_passed": False,
            "status": "NOT_READY",
            "reasons": [
                (
                    f"Still in operational shakeout ({total_complete_days}/"
                    f"{OPERATIONAL_SHAKEOUT_DAYS} complete trading days before frozen cohort)."
                ),
                (
                    f"Post-freeze complete trading days: 0 / {MIN_SCREENING_TRADING_DAYS}-"
                    f"{RECOMMENDED_SCREENING_TRADING_DAYS_MAX} minimum screening gate."
                ),
                f"Post-freeze closed trades: 0 / {MIN_SCREENING_CLOSED_TRADES} minimum gate.",
            ],
            "disclaimer": (
                "Paper-simulation screening only. Never treat shadow or paper metrics on "
                "thin samples as evidence of profitability."
            ),
        }

    start_at = str(cohort["start_at"])
    start_day = _market_day_iso(start_at)
    post_freeze_days = int(
        db.execute(
            "SELECT COUNT(*) FROM complete_trading_days WHERE day > ?",
            (start_day,),
        ).fetchone()[0]
    )
    post_freeze_closed = int(
        db.execute(
            "SELECT COUNT(*) FROM trades WHERE side = 'SELL' AND created_at >= ?",
            (start_at,),
        ).fetchone()[0]
    )
    modified = bool(cohort["modified"])
    modified_reason = cohort["modified_reason"]
    reasons: list[str] = []
    if modified:
        reasons.append(f"Frozen cohort was modified ({modified_reason or 'reason unspecified'}).")
    if post_freeze_days < MIN_SCREENING_TRADING_DAYS:
        reasons.append(
            f"Post-freeze complete trading days: {post_freeze_days} / "
            f"{MIN_SCREENING_TRADING_DAYS}-{RECOMMENDED_SCREENING_TRADING_DAYS_MAX} minimum gate."
        )
    if post_freeze_closed < MIN_SCREENING_CLOSED_TRADES:
        reasons.append(
            f"Post-freeze closed trades: {post_freeze_closed} / "
            f"{MIN_SCREENING_CLOSED_TRADES} minimum gate."
        )
    gate_passed = not reasons
    if gate_passed:
        reasons.append(
            "Minimum screening sample gate met; results remain paper-only screening evidence "
            "and do not prove live profitability."
        )
    return {
        "phase": "screening",
        "frozen_cohort_started": True,
        "frozen_cohort_start_at": start_at,
        "frozen_strategy_version": cohort["strategy_version"],
        "cohort_modified": modified,
        "modified_reason": modified_reason,
        "total_trading_days": total_trading_days,
        "total_complete_trading_days": total_complete_days,
        "post_freeze_complete_trading_days": post_freeze_days,
        "total_closed_trades": total_closed_trades,
        "post_freeze_closed_trades": post_freeze_closed,
        "target_trading_days": [
            MIN_SCREENING_TRADING_DAYS,
            RECOMMENDED_SCREENING_TRADING_DAYS_MAX,
        ],
        "target_closed_trades": MIN_SCREENING_CLOSED_TRADES,
        "gate_passed": gate_passed,
        "status": "SCREENING_GATE_MET" if gate_passed else "NOT_READY",
        "reasons": reasons,
        "disclaimer": (
            "Paper-simulation screening only. Meets/misses are sample-size gates from "
            "PAPER_TRADING.md, not statistical proof of profitability."
        ),
    }


def _mean_or_none(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _evaluate_ranker_horizon(
    *,
    ranker_scores_by_cycle: dict[str, dict[str, float]],
    cycle_session_dates: dict[str, str],
    complete_days_set: set[str],
    outcomes_by_cycle: dict[str, dict[str, tuple[str, _OutcomePoint | None]]],
) -> dict[str, Any]:
    total_cycles_scored = 0
    complete_cycles = 0
    evaluated_sessions: set[str] = set()
    evaluated_complete_days: set[str] = set()

    observed_outcomes = 0
    missing_outcomes = 0
    pending_outcomes = 0
    symbols_per_complete_cycle: list[int] = []

    cycle_ics: list[float] = []
    session_ics: dict[str, list[float]] = defaultdict(list)

    top2_gross_list: list[float] = []
    top2_net_list: list[float] = []
    bottom_half_gross_list: list[float] = []
    bottom_half_net_list: list[float] = []
    universe_median_gross_list: list[float] = []
    universe_median_net_list: list[float] = []
    t2_vs_bh_gross_list: list[float] = []
    t2_vs_bh_net_list: list[float] = []
    t2_vs_med_gross_list: list[float] = []
    t2_vs_med_net_list: list[float] = []

    top2_obs_count = 0
    top2_net_hits = 0
    universe_obs_count = 0
    universe_net_hits = 0

    for bar_at in sorted(ranker_scores_by_cycle):
        symbol_scores = ranker_scores_by_cycle[bar_at]
        if not symbol_scores:
            continue
        total_cycles_scored += 1
        cycle_outcomes = outcomes_by_cycle.get(bar_at, {})

        paired: list[tuple[str, float, _OutcomePoint]] = []
        for symbol, score in symbol_scores.items():
            outcome_entry = cycle_outcomes.get(symbol)
            if outcome_entry is None:
                missing_outcomes += 1
                continue
            status, point = outcome_entry
            if status in OBSERVED_OUTCOME_STATUSES and point is not None:
                observed_outcomes += 1
                paired.append((symbol, score, point))
            elif status == "pending":
                pending_outcomes += 1
            else:
                missing_outcomes += 1

        if len(paired) < 2:
            continue

        complete_cycles += 1
        symbols_per_complete_cycle.append(len(paired))
        session_date = cycle_session_dates[bar_at]
        evaluated_sessions.add(session_date)
        if session_date in complete_days_set:
            evaluated_complete_days.add(session_date)

        # Deterministic ranking: score descending, ticker ascending.
        paired.sort(key=lambda item: (-item[1], item[0]))

        scores_vec = [item[1] for item in paired]
        net_vec = [item[2].net_return for item in paired]
        gross_vec = [item[2].gross_return for item in paired]

        ic = spearman_correlation(scores_vec, net_vec)
        if ic is not None:
            cycle_ics.append(ic)
            session_ics[session_date].append(ic)

        n = len(paired)
        top2 = paired[:2]
        bottom_half_count = max(1, n // 2)
        bottom_half = paired[n - bottom_half_count :]

        top2_gross = sum(item[2].gross_return for item in top2) / len(top2)
        top2_net = sum(item[2].net_return for item in top2) / len(top2)
        bh_gross = sum(item[2].gross_return for item in bottom_half) / len(bottom_half)
        bh_net = sum(item[2].net_return for item in bottom_half) / len(bottom_half)
        med_gross = float(statistics.median(gross_vec))
        med_net = float(statistics.median(net_vec))

        top2_gross_list.append(top2_gross)
        top2_net_list.append(top2_net)
        bottom_half_gross_list.append(bh_gross)
        bottom_half_net_list.append(bh_net)
        universe_median_gross_list.append(med_gross)
        universe_median_net_list.append(med_net)
        t2_vs_bh_gross_list.append(top2_gross - bh_gross)
        t2_vs_bh_net_list.append(top2_net - bh_net)
        t2_vs_med_gross_list.append(top2_gross - med_gross)
        t2_vs_med_net_list.append(top2_net - med_net)

        for item in top2:
            top2_obs_count += 1
            if item[2].net_return > 0.0:
                top2_net_hits += 1
        for item in paired:
            universe_obs_count += 1
            if item[2].net_return > 0.0:
                universe_net_hits += 1

    resolved_total = observed_outcomes + missing_outcomes
    missing_outcome_rate = missing_outcomes / resolved_total if resolved_total > 0 else None

    per_session_mean_ics = [
        sum(values) / len(values) for _, values in sorted(session_ics.items()) if values
    ]
    mean_session_ic = _mean_or_none(per_session_mean_ics)
    session_ic_t_stat: float | None = None
    if len(per_session_mean_ics) >= 2 and mean_session_ic is not None:
        session_std = statistics.stdev(per_session_mean_ics)
        if session_std > 0.0:
            session_ic_t_stat = mean_session_ic / (
                session_std / math.sqrt(len(per_session_mean_ics))
            )

    return {
        "total_cycles_scored": total_cycles_scored,
        "complete_cycles": complete_cycles,
        "evaluated_sessions": len(evaluated_sessions),
        "complete_trading_days": len(evaluated_complete_days),
        "mean_symbols_per_cycle": _mean_or_none(
            [float(v) for v in symbols_per_complete_cycle]
        ),
        "observed_outcomes": observed_outcomes,
        "missing_outcomes": missing_outcomes,
        "pending_outcomes": pending_outcomes,
        "missing_outcome_rate": missing_outcome_rate,
        "ic_cycles": len(cycle_ics),
        "mean_cycle_spearman_ic": _mean_or_none(cycle_ics),
        "ic_sessions": len(per_session_mean_ics),
        "mean_session_spearman_ic": mean_session_ic,
        "session_ic_t_stat": session_ic_t_stat,
        "top2_mean_gross_return": _mean_or_none(top2_gross_list),
        "top2_mean_net_return": _mean_or_none(top2_net_list),
        "bottom_half_mean_gross_return": _mean_or_none(bottom_half_gross_list),
        "bottom_half_mean_net_return": _mean_or_none(bottom_half_net_list),
        "universe_median_gross_return": _mean_or_none(universe_median_gross_list),
        "universe_median_net_return": _mean_or_none(universe_median_net_list),
        "top2_vs_bottom_half_gross": _mean_or_none(t2_vs_bh_gross_list),
        "top2_vs_bottom_half_net": _mean_or_none(t2_vs_bh_net_list),
        "top2_vs_universe_median_gross": _mean_or_none(t2_vs_med_gross_list),
        "top2_vs_universe_median_net": _mean_or_none(t2_vs_med_net_list),
        "top2_net_hit_rate": (
            top2_net_hits / top2_obs_count if top2_obs_count > 0 else None
        ),
        "universe_net_hit_rate": (
            universe_net_hits / universe_obs_count if universe_obs_count > 0 else None
        ),
    }


def evaluate_database(
    db_path: str,
    *,
    include_all_versions: bool = False,
    post_freeze_only: bool = False,
) -> dict[str, Any]:
    """Read SQLite DB in read-only mode and compute shadow-ranker comparison metrics."""
    resolved_path = str(Path(db_path).expanduser().resolve())
    with _connect_readonly(resolved_path) as db:
        readiness = _read_readiness(db)
        complete_days_set = {
            row["day"] for row in db.execute("SELECT day FROM complete_trading_days")
        }

        all_cycles = db.execute(
            "SELECT bar_at, session_date, ranker_id, strategy_version FROM cycles ORDER BY bar_at"
        ).fetchall()

        freeze_start = readiness["frozen_cohort_start_at"] if post_freeze_only else None
        evaluated_cycles: list[sqlite3.Row] = []
        excluded_version_cycles = 0
        excluded_pre_freeze_cycles = 0
        for row in all_cycles:
            if not include_all_versions and row["strategy_version"] != c.STRATEGY_VERSION:
                excluded_version_cycles += 1
                continue
            if freeze_start is not None and row["bar_at"] < freeze_start:
                excluded_pre_freeze_cycles += 1
                continue
            evaluated_cycles.append(row)

        cycle_session_dates = {row["bar_at"]: row["session_date"] for row in evaluated_cycles}
        cycle_live_ranker = {row["bar_at"]: row["ranker_id"] for row in evaluated_cycles}
        valid_bars = set(cycle_session_dates)

        # Load outcomes grouped by horizon -> bar_at -> symbol -> (status, point | None).
        outcomes_by_horizon: dict[
            str, dict[str, dict[str, tuple[str, _OutcomePoint | None]]]
        ] = {horizon: defaultdict(dict) for horizon in HORIZONS}
        if valid_bars:
            for row in db.execute(
                """SELECT bar_at, symbol, horizon, gross_return, net_return, status
                   FROM outcomes"""
            ):
                bar_at = row["bar_at"]
                horizon = row["horizon"]
                if bar_at not in valid_bars or horizon not in outcomes_by_horizon:
                    continue
                status = str(row["status"])
                gross = row["gross_return"]
                net = row["net_return"]
                point: _OutcomePoint | None = None
                if (
                    status in OBSERVED_OUTCOME_STATUSES
                    and gross is not None
                    and net is not None
                    and math.isfinite(float(gross))
                    and math.isfinite(float(net))
                ):
                    point = _OutcomePoint(gross_return=float(gross), net_return=float(net))
                outcomes_by_horizon[horizon][bar_at][row["symbol"]] = (status, point)

        # Load live RuleRanker scores (logged, falling back to reconstruction if NULL).
        scores_by_ranker: dict[str, dict[str, dict[str, float]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        live_ranker_ids: set[str] = set()
        reconstructed_live_scores = 0
        if valid_bars:
            for row in db.execute(
                "SELECT bar_at, symbol, score, features_json FROM check_signals"
            ):
                bar_at = row["bar_at"]
                if bar_at not in valid_bars:
                    continue
                ranker_id = cycle_live_ranker[bar_at]
                score_val = row["score"]
                if score_val is not None and math.isfinite(float(score_val)):
                    parsed = float(score_val)
                else:
                    parsed = _reconstruct_rule_score(row["features_json"])
                    if parsed is not None:
                        reconstructed_live_scores += 1
                if parsed is not None:
                    live_ranker_ids.add(ranker_id)
                    scores_by_ranker[ranker_id][bar_at][row["symbol"]] = parsed

            for row in db.execute("SELECT bar_at, symbol, ranker_id, score FROM shadow_scores"):
                bar_at = row["bar_at"]
                if bar_at not in valid_bars:
                    continue
                score_val = row["score"]
                if score_val is not None and math.isfinite(float(score_val)):
                    scores_by_ranker[row["ranker_id"]][bar_at][row["symbol"]] = float(score_val)

        # Order live ranker(s) first, then shadow rankers alphabetically.
        ordered_rankers = sorted(live_ranker_ids) + sorted(
            rid for rid in scores_by_ranker if rid not in live_ranker_ids
        )

        metrics: dict[str, dict[str, Any]] = {}
        for ranker_id in ordered_rankers:
            role = "live" if ranker_id in live_ranker_ids else "shadow"
            per_horizon = {
                horizon: _evaluate_ranker_horizon(
                    ranker_scores_by_cycle=scores_by_ranker[ranker_id],
                    cycle_session_dates=cycle_session_dates,
                    complete_days_set=complete_days_set,
                    outcomes_by_cycle=outcomes_by_horizon[horizon],
                )
                for horizon in HORIZONS
            }
            metrics[ranker_id] = {"role": role, "horizons": per_horizon}

    round_trip_cost_bps = round(2 * (c.SLIPPAGE_RATE + c.COMMISSION_RATE) * 10_000, 2)
    return {
        "database_path": resolved_path,
        "strategy_version_filter": None if include_all_versions else c.STRATEGY_VERSION,
        "post_freeze_only": post_freeze_only,
        "round_trip_cost_bps": round_trip_cost_bps,
        "observed_outcome_statuses": sorted(OBSERVED_OUTCOME_STATUSES),
        "dataset": {
            "total_cycles_in_db": len(all_cycles),
            "evaluated_cycles": len(evaluated_cycles),
            "excluded_non_standard_version_cycles": excluded_version_cycles,
            "excluded_pre_freeze_cycles": excluded_pre_freeze_cycles,
            "reconstructed_live_scores": reconstructed_live_scores,
            "rankers_found": ordered_rankers,
        },
        "readiness": readiness,
        "rankers": metrics,
    }


def _fmt_pct(value: float | None) -> str:
    return "   n/a" if value is None else f"{value * 100:+6.2f}%"


def _fmt_rate(value: float | None) -> str:
    return "  n/a" if value is None else f"{value * 100:5.1f}%"


def _fmt_float(value: float | None, width: int = 6, decimals: int = 3) -> str:
    return " " * (width - 3) + "n/a" if value is None else f"{value:+{width}.{decimals}f}"


def format_report(report: dict[str, Any]) -> str:
    """Render a readable CLI summary with readiness banner and per-horizon tables."""
    lines: list[str] = []
    readiness = report["readiness"]
    banner_title = (
        "READINESS GATE: SCREENING SAMPLE TARGET MET (STILL PAPER-ONLY — NOT PROOF OF PROFIT)"
        if readiness["gate_passed"]
        else "READINESS GATE: NOT READY FOR STRATEGY PROMOTION (SCREENING SAMPLE NOT MET)"
    )
    bar = "=" * 92
    lines.append(bar)
    lines.append(banner_title)
    lines.append(bar)
    lines.append(
        f"Phase: {readiness['phase']} | "
        f"Complete trading days (total / post-freeze): "
        f"{readiness['total_complete_trading_days']} / "
        f"{readiness['post_freeze_complete_trading_days']} "
        f"(target: {readiness['target_trading_days'][0]}-{readiness['target_trading_days'][1]}+)"
    )
    lines.append(
        f"Closed trades (total / post-freeze): "
        f"{readiness['total_closed_trades']} / {readiness['post_freeze_closed_trades']} "
        f"(target: {readiness['target_closed_trades']}+) | "
        f"Cohort modified: {'YES' if readiness['cohort_modified'] else 'no'}"
    )
    for reason in readiness["reasons"]:
        lines.append(f"  - {reason}")
    lines.append(f"Note: {readiness['disclaimer']}")
    lines.append("")

    ds = report["dataset"]
    lines.append(f"Database: {report['database_path']} (read-only)")
    lines.append(
        f"Evaluated cycles: {ds['evaluated_cycles']} / {ds['total_cycles_in_db']} "
        f"(filter: {report['strategy_version_filter'] or 'all versions'}, "
        f"excluded non-standard: {ds['excluded_non_standard_version_cycles']}, "
        f"excluded pre-freeze: {ds['excluded_pre_freeze_cycles']})"
    )
    lines.append(
        f"Cost assumption embedded in net_return: {report['round_trip_cost_bps']:.1f} bps "
        f"round-trip (25 bps adverse slippage per side)"
    )

    if not report["rankers"]:
        lines.append("")
        lines.append("No scored cycles found for the selected filter.")
        return "\n".join(lines)

    header = (
        f"{'Ranker':<36} {'Role':<6} {'Cyc':>4} {'Days':>4} {'Miss%':>6} "
        f"{'IC(c)':>7} {'IC(s)':>7} {'t(s)':>6} "
        f"{'T2Grs':>7} {'T2Net':>7} {'T2-BH':>7} {'T2-Med':>7} {'Hit%':>6}"
    )
    divider = "-" * len(header)

    for horizon in HORIZONS:
        lines.append("")
        lines.append(f"Horizon: {horizon}")
        lines.append(header)
        lines.append(divider)
        for ranker_id, info in report["rankers"].items():
            m = info["horizons"][horizon]
            label = ranker_id if len(ranker_id) <= 36 else ranker_id[:33] + "..."
            lines.append(
                f"{label:<36} {info['role']:<6} "
                f"{m['complete_cycles']:>4d} {m['complete_trading_days']:>4d} "
                f"{_fmt_rate(m['missing_outcome_rate']):>6} "
                f"{_fmt_float(m['mean_cycle_spearman_ic'], 7, 3)} "
                f"{_fmt_float(m['mean_session_spearman_ic'], 7, 3)} "
                f"{_fmt_float(m['session_ic_t_stat'], 6, 2)} "
                f"{_fmt_pct(m['top2_mean_gross_return']):>7} "
                f"{_fmt_pct(m['top2_mean_net_return']):>7} "
                f"{_fmt_pct(m['top2_vs_bottom_half_net']):>7} "
                f"{_fmt_pct(m['top2_vs_universe_median_net']):>7} "
                f"{_fmt_rate(m['top2_net_hit_rate']):>6}"
            )
    lines.append("")
    lines.append(
        "Columns: Cyc=complete cycles (>=2 observed symbols), Days=complete trading days with "
        "cycles, Miss%=missing/(observed+missing), IC(c)=mean cycle Spearman IC, "
        "IC(s)=mean session Spearman IC, t(s)=t-stat across sessions, T2Grs/T2Net=Top-2 mean "
        "gross/net return, T2-BH=Top-2 minus bottom-half net return, T2-Med=Top-2 minus "
        "universe-median net return, Hit%=Top-2 share with net_return > 0."
    )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Offline read-only evaluator comparing live RuleRanker vs. shadow rankers "
            "on realized TickerTradeLab outcomes."
        )
    )
    parser.add_argument(
        "--db",
        default=None,
        help=(
            "Path to the local paper-trading SQLite database "
            "(defaults to PAPER_TRADING_DB_PATH or ~/.tickertalk/paper_trading_v3.sqlite3)."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON instead of the formatted table.",
    )
    parser.add_argument(
        "--post-freeze-only",
        action="store_true",
        help="Evaluate only cycles at or after frozen_cohort.start_at.",
    )
    parser.add_argument(
        "--include-all-versions",
        action="store_true",
        help="Include non-standard strategy versions (such as one-day VWAP-override cycles).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    db_path = resolve_db_path(args.db)
    try:
        report = evaluate_database(
            db_path,
            include_all_versions=args.include_all_versions,
            post_freeze_only=args.post_freeze_only,
        )
    except (FileNotFoundError, sqlite3.Error, OSError) as exc:
        print(f"[evaluate-shadow-rankers] {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
