"""5-pillar continuous fundamental scoring engine.

Pure domain logic — no I/O, HTTP, Flask, or database imports.
"""

from __future__ import annotations

import math
from statistics import median
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.analysis.fundamental.models import (
    FundamentalReport,
    FundamentalRiskFlag,
    MetricEvaluation,
    PillarScore,
)
from core.analysis.fundamental.narratives import (
    build_horizon_fundamentals,
    build_overall_summary,
    build_pillar_summary,
    collect_strengths_and_concerns,
    fmt_number,
    fmt_pct,
    fmt_ratio,
)
from core.analysis.fundamental.sector_profiles import (
    PILLAR_LABELS,
    PILLAR_ORDER,
    SectorProfile,
    resolve_sector_profile,
)


def _finite(value: Any) -> Optional[float]:
    """Return a finite float or None (explicitly preserving 0.0!)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _lerp(value: float, points: Sequence[Tuple[float, float]]) -> float:
    """Piecewise-linear continuous interpolation with clamping at endpoints."""
    if value <= points[0][0]:
        return float(points[0][1])
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if value <= x1:
            if x1 == x0:
                return float(y1)
            t = (value - x0) / (x1 - x0)
            return float(y0 + t * (y1 - y0))
    return float(points[-1][1])


def _status_from_score(score: Optional[float]) -> str:
    if score is None:
        return "na"
    if score >= 72.0:
        return "strong"
    if score >= 58.0:
        return "good"
    if score >= 42.0:
        return "neutral"
    if score >= 28.0:
        return "weak"
    return "risk"


def _fundamental_label(score: float) -> str:
    if score >= 75.0:
        return "STRONG BUY"
    if score >= 62.0:
        return "BUY"
    if score >= 42.0:
        return "HOLD"
    if score >= 28.0:
        return "SELL"
    return "STRONG SELL"


def _extract_peer_medians(peers: Optional[Sequence[Dict[str, Any]]]) -> Dict[str, float]:
    """Extract finite median peer multiples (e.g., P/E) when peer list is available."""
    if not peers:
        return {}
    pe_vals: List[float] = []
    for p in peers:
        if not isinstance(p, dict):
            continue
        pe = _finite(p.get("pe_ratio"))
        if pe is not None and 2.0 <= pe <= 150.0:
            pe_vals.append(pe)
    out: Dict[str, float] = {}
    if len(pe_vals) >= 2:
        out["pe_ratio"] = round(median(pe_vals), 2)
    return out


def _score_pillar_metrics(
    key: str,
    metrics: List[MetricEvaluation],
    total_possible_weight: float,
    pillar_weight: float,
) -> PillarScore:
    scored = [m for m in metrics if m.score is not None and m.weight > 0]
    if not scored:
        return PillarScore(
            key=key,
            label=PILLAR_LABELS[key],
            score=50.0,
            weight=pillar_weight,
            confidence=0.0,
            has_data=False,
            metrics=metrics,
            summary=f"Limited {PILLAR_LABELS[key].lower()} data available",
            highlights=[],
        )

    w_sum = sum(m.weight for m in scored)
    score = sum((m.score or 50.0) * m.weight for m in scored) / w_sum
    denom = max(total_possible_weight, w_sum, 1e-6)
    confidence = min(100.0, (w_sum / denom) * 100.0)

    # Top highlights: most extreme (strongest or weakest) metrics with notes
    ranked = sorted(
        [m for m in scored if m.note],
        key=lambda m: (abs((m.score or 50.0) - 50.0) * m.weight),
        reverse=True,
    )
    highlights = [m.note for m in ranked[:2]]

    pillar = PillarScore(
        key=key,
        label=PILLAR_LABELS[key],
        score=round(score, 1),
        weight=pillar_weight,
        confidence=round(confidence, 1),
        has_data=True,
        metrics=metrics,
        highlights=highlights,
    )
    pillar.summary = build_pillar_summary(pillar)
    return pillar


def score_fundamental_report(
    data: Optional[Dict[str, Any]],
    *,
    symbol: str = "",
    peers: Optional[Sequence[Dict[str, Any]]] = None,
) -> FundamentalReport:
    """Compute a complete 5-pillar FundamentalReport from raw fundamental metrics."""
    sym = (symbol or "").strip().upper()
    if not isinstance(data, dict) or not data or data.get("error"):
        empty_pillars = {
            k: PillarScore(
                key=k,
                label=PILLAR_LABELS[k],
                score=50.0,
                weight=0.20,
                confidence=0.0,
                has_data=False,
                summary=f"No {PILLAR_LABELS[k].lower()} data",
            )
            for k in PILLAR_ORDER
        }
        return FundamentalReport(
            symbol=sym,
            sector=None,
            industry=None,
            canonical_sector="Default",
            profile_type="standard",
            score=50.0,
            label="N/A",
            confidence=0.0,
            has_data=False,
            data_coverage_pct=0.0,
            pillars=empty_pillars,
            horizons=build_horizon_fundamentals(
                50.0,
                50.0,
                empty_pillars,
                [],
                has_data=False,
                label_fn=_fundamental_label,
            ),
            summary="Not enough fundamental data available.",
        )

    sector_raw = data.get("sector") if isinstance(data.get("sector"), str) else None
    industry_raw = data.get("industry") if isinstance(data.get("industry"), str) else None

    # Extract all numeric fields safely (preserving 0.0)
    market_cap = _finite(data.get("market_cap"))
    pe = _finite(data.get("pe_ratio"))
    forward_pe = _finite(data.get("forward_pe"))
    peg = _finite(data.get("peg_ratio"))
    pb = _finite(data.get("price_to_book"))
    ps = _finite(data.get("price_to_sales"))
    ev_rev = _finite(data.get("enterprise_to_revenue"))
    ev_ebitda = _finite(data.get("enterprise_to_ebitda"))

    rev_growth = _finite(data.get("revenue_growth"))
    earn_growth = _finite(data.get("earnings_growth"))
    q_earn_growth = _finite(data.get("earnings_quarterly_growth"))

    profit_margin = _finite(data.get("profit_margins"))
    op_margin = _finite(data.get("operating_margins"))
    gross_margin = _finite(data.get("gross_margins"))
    roe = _finite(data.get("return_on_equity"))
    roa = _finite(data.get("return_on_assets"))

    fcf = _finite(data.get("free_cash_flow"))
    ocf = _finite(data.get("operating_cash_flow"))
    ebitda = _finite(data.get("ebitda"))
    total_revenue = _finite(data.get("total_revenue"))
    net_income = _finite(data.get("net_income"))

    debt_to_equity = _finite(data.get("debt_to_equity"))
    current_ratio = _finite(data.get("current_ratio"))
    quick_ratio = _finite(data.get("quick_ratio"))
    total_cash = _finite(data.get("total_cash"))
    total_debt = _finite(data.get("total_debt"))

    dividend_yield = _finite(data.get("dividend_yield"))
    payout_ratio = _finite(data.get("payout_ratio"))
    book_value = _finite(data.get("book_value"))

    # Derived ratios
    fcf_yield: Optional[float] = None
    if fcf is not None and market_cap is not None and market_cap > 0:
        fcf_yield = fcf / market_cap

    fcf_margin: Optional[float] = None
    if fcf is not None and total_revenue is not None and total_revenue > 0:
        fcf_margin = fcf / total_revenue

    fcf_conversion: Optional[float] = None
    if fcf is not None and net_income is not None and net_income > 0:
        fcf_conversion = fcf / net_income

    net_debt_to_ebitda: Optional[float] = None
    if total_debt is not None and total_cash is not None and ebitda is not None and ebitda > 0:
        net_debt_to_ebitda = (total_debt - total_cash) / ebitda

    cash_to_debt: Optional[float] = None
    if total_cash is not None and total_debt is not None and total_debt > 0:
        cash_to_debt = total_cash / total_debt
    elif total_cash is not None and total_cash > 0 and total_debt == 0:
        cash_to_debt = 10.0  # Net cash, zero debt

    # Detect unprofitable / growth profile
    is_unprofitable = (
        (pe is not None and pe <= 0)
        or (profit_margin is not None and profit_margin < 0)
        or (op_margin is not None and op_margin < 0)
    )
    is_unprofitable_growth = is_unprofitable and (rev_growth is not None and rev_growth >= 0.10)

    profile: SectorProfile = resolve_sector_profile(
        sector_raw, is_unprofitable_growth=is_unprofitable_growth
    )
    peer_medians = _extract_peer_medians(peers)
    peer_pe_med = peer_medians.get("pe_ratio")

    risk_flags: List[FundamentalRiskFlag] = []
    data_notes: List[str] = []

    if is_unprofitable:
        risk_flags.append(
            FundamentalRiskFlag(
                code="unprofitable",
                severity="high" if not is_unprofitable_growth else "medium",
                label="Unprofitable",
                detail="Negative trailing earnings or margins — valuation relies on forward/sales multiples",
            )
        )

    # Detect buyback-heavy negative book equity vs distressed negative equity
    has_negative_equity = (pb is not None and pb <= 0) or (book_value is not None and book_value < 0)
    if has_negative_equity:
        high_quality_buyback = (op_margin is not None and op_margin >= 0.15) and (
            fcf is None or fcf > 0
        )
        risk_flags.append(
            FundamentalRiskFlag(
                code="negative_equity",
                severity="low" if high_quality_buyback else "high",
                label="Negative Book Equity",
                detail=(
                    "Negative book equity (likely buyback-driven; P/B & ROE excluded)"
                    if high_quality_buyback
                    else "Negative book equity with weak profitability (balance sheet risk)"
                ),
            )
        )

    # =========================================================================
    # PILLAR 1: VALUATION
    # =========================================================================
    val_metrics: List[MetricEvaluation] = []
    val_max_weight = 0.0

    # 1a. Forward P/E (preferred over trailing P/E when positive)
    fpe_ref = peer_pe_med if (peer_pe_med and not profile.de_emphasize_pe) else profile.pe_fair
    if not profile.de_emphasize_pe:
        val_max_weight += 3.0
        if forward_pe is not None and forward_pe > 0:
            ratio = forward_pe / max(fpe_ref, 8.0)
            s = _lerp(
                ratio,
                [(0.50, 92.0), (0.80, 80.0), (1.00, 64.0), (1.35, 44.0), (1.85, 24.0), (2.60, 10.0)],
            )
            note = (
                f"Attractive forward P/E ({fmt_ratio(forward_pe)})"
                if s >= 68
                else (
                    f"Rich forward P/E ({fmt_ratio(forward_pe)})"
                    if s <= 38
                    else f"Fair forward P/E ({fmt_ratio(forward_pe)})"
                )
            )
            val_metrics.append(
                MetricEvaluation(
                    key="forward_pe",
                    label="Forward P/E",
                    pillar="valuation",
                    raw_value=forward_pe,
                    formatted_value=fmt_ratio(forward_pe),
                    score=round(s, 1),
                    weight=3.0,
                    status=_status_from_score(s),
                    note=note,
                    peer_median=peer_pe_med,
                )
            )

    # 1b. Trailing P/E (explicitly penalize negative P/E instead of silently skipping!)
    if not profile.de_emphasize_pe:
        val_max_weight += 2.5
        if pe is not None:
            if pe <= 0:
                s = 22.0
                val_metrics.append(
                    MetricEvaluation(
                        key="pe_ratio",
                        label="Trailing P/E",
                        pillar="valuation",
                        raw_value=pe,
                        formatted_value="Neg",
                        score=s,
                        weight=2.0,
                        status="risk",
                        note="Negative trailing P/E (unprofitable)",
                        peer_median=peer_pe_med,
                    )
                )
            else:
                ratio = pe / max(fpe_ref, 8.0)
                s = _lerp(
                    ratio,
                    [
                        (0.45, 88.0),
                        (0.75, 78.0),
                        (1.00, 62.0),
                        (1.40, 42.0),
                        (2.00, 22.0),
                        (3.00, 8.0),
                    ],
                )
                note = (
                    f"Low trailing P/E ({fmt_ratio(pe)})"
                    if s >= 68
                    else (
                        f"Elevated P/E ({fmt_ratio(pe)})"
                        if s <= 38
                        else f"Moderate P/E ({fmt_ratio(pe)})"
                    )
                )
                val_metrics.append(
                    MetricEvaluation(
                        key="pe_ratio",
                        label="Trailing P/E",
                        pillar="valuation",
                        raw_value=pe,
                        formatted_value=fmt_ratio(pe),
                        score=round(s, 1),
                        weight=2.5,
                        status=_status_from_score(s),
                        note=note,
                        peer_median=peer_pe_med,
                    )
                )

    # 1c. EV / EBITDA (capital-structure neutral; skipped for Financials)
    if not profile.skip_ev_ebitda:
        val_max_weight += 2.5
        if ev_ebitda is not None and ev_ebitda > 0:
            ratio = ev_ebitda / max(profile.ev_ebitda_fair, 5.0)
            s = _lerp(
                ratio,
                [(0.50, 90.0), (0.80, 78.0), (1.00, 62.0), (1.40, 42.0), (2.00, 20.0), (2.80, 8.0)],
            )
            note = (
                f"Compelling EV/EBITDA ({fmt_ratio(ev_ebitda)})"
                if s >= 68
                else (
                    f"Expensive EV/EBITDA ({fmt_ratio(ev_ebitda)})"
                    if s <= 38
                    else f"EV/EBITDA ({fmt_ratio(ev_ebitda)})"
                )
            )
            val_metrics.append(
                MetricEvaluation(
                    key="enterprise_to_ebitda",
                    label="EV / EBITDA",
                    pillar="valuation",
                    raw_value=ev_ebitda,
                    formatted_value=fmt_ratio(ev_ebitda),
                    score=round(s, 1),
                    weight=2.5,
                    status=_status_from_score(s),
                    note=note,
                )
            )

    # 1d. FCF Yield (universal valuation anchor)
    val_max_weight += 2.5
    if fcf_yield is not None:
        s = _lerp(
            fcf_yield,
            [(-0.04, 12.0), (0.0, 26.0), (0.02, 48.0), (0.045, 70.0), (0.075, 86.0), (0.11, 95.0)],
        )
        note = (
            f"Strong FCF yield ({fmt_pct(fcf_yield)})"
            if s >= 68
            else (
                f"Negative/thin FCF yield ({fmt_pct(fcf_yield)})"
                if s <= 38
                else f"FCF yield ({fmt_pct(fcf_yield)})"
            )
        )
        val_metrics.append(
            MetricEvaluation(
                key="fcf_yield",
                label="FCF Yield",
                pillar="valuation",
                raw_value=fcf_yield,
                formatted_value=fmt_pct(fcf_yield),
                score=round(s, 1),
                weight=2.5,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 1e. PEG Ratio (lower weight due to Yahoo Finance noise)
    val_max_weight += 1.5
    if peg is not None and peg > 0:
        s = _lerp(
            peg,
            [(0.5, 92.0), (1.0, 80.0), (1.5, 62.0), (2.2, 42.0), (3.0, 24.0), (4.5, 10.0)],
        )
        note = (
            f"Attractive PEG ({fmt_number(peg, 2)})"
            if s >= 68
            else (f"High PEG ({fmt_number(peg, 2)})" if s <= 38 else f"PEG ({fmt_number(peg, 2)})")
        )
        val_metrics.append(
            MetricEvaluation(
                key="peg_ratio",
                label="PEG Ratio",
                pillar="valuation",
                raw_value=peg,
                formatted_value=fmt_number(peg, 2),
                score=round(s, 1),
                weight=1.5,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 1f. Price/Book (key for Financials; otherwise secondary; skip distortion on buyback negative equity)
    if profile.profile_type == "financials":
        val_max_weight += 3.0
        if pb is not None and pb > 0:
            s = _lerp(
                pb,
                [(0.6, 88.0), (1.0, 78.0), (1.5, 62.0), (2.2, 44.0), (3.2, 24.0), (4.5, 10.0)],
            )
            note = (
                f"Attractive P/B ({fmt_ratio(pb)})"
                if s >= 68
                else (f"Premium P/B ({fmt_ratio(pb)})" if s <= 38 else f"P/B ({fmt_ratio(pb)})")
            )
            val_metrics.append(
                MetricEvaluation(
                    key="price_to_book",
                    label="Price / Book",
                    pillar="valuation",
                    raw_value=pb,
                    formatted_value=fmt_ratio(pb),
                    score=round(s, 1),
                    weight=3.0,
                    status=_status_from_score(s),
                    note=note,
                )
            )
    elif pb is not None and pb > 0 and not has_negative_equity:
        val_max_weight += 1.0
        s = _lerp(pb, [(1.0, 82.0), (2.5, 68.0), (5.0, 52.0), (10.0, 38.0), (20.0, 24.0)])
        val_metrics.append(
            MetricEvaluation(
                key="price_to_book",
                label="Price / Book",
                pillar="valuation",
                raw_value=pb,
                formatted_value=fmt_ratio(pb),
                score=round(s, 1),
                weight=1.0,
                status=_status_from_score(s),
                note=f"P/B ({fmt_ratio(pb)})",
            )
        )

    # 1g. EV/Revenue or Price/Sales (essential for unprofitable growth & REITs; supplementary otherwise)
    sales_mult = ev_rev if (ev_rev is not None and ev_rev > 0) else (ps if (ps is not None and ps > 0) else None)
    if sales_mult is not None:
        w_sales = 3.0 if profile.profile_type in ("unprofitable_growth", "reit") else 1.2
        val_max_weight += w_sales
        s = _lerp(
            sales_mult,
            [(1.0, 88.0), (2.5, 74.0), (5.0, 56.0), (9.0, 38.0), (15.0, 20.0), (25.0, 8.0)],
        )
        lbl = "EV / Revenue" if (ev_rev is not None and ev_rev > 0) else "Price / Sales"
        note = (
            f"Reasonable {lbl} ({fmt_ratio(sales_mult)})"
            if s >= 68
            else (
                f"Stretched {lbl} ({fmt_ratio(sales_mult)})"
                if s <= 38
                else f"{lbl} ({fmt_ratio(sales_mult)})"
            )
        )
        val_metrics.append(
            MetricEvaluation(
                key="enterprise_to_revenue" if lbl == "EV / Revenue" else "price_to_sales",
                label=lbl,
                pillar="valuation",
                raw_value=sales_mult,
                formatted_value=fmt_ratio(sales_mult),
                score=round(s, 1),
                weight=w_sales,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 1h. Dividend Yield (meaningful for REITs & Utilities)
    if profile.profile_type == "reit" or profile.canonical_sector == "Utilities":
        val_max_weight += 2.0
        if dividend_yield is not None and dividend_yield >= 0:
            # yfinance sometimes returns 0.04 or 4.0 depending on version; normalize
            dy = dividend_yield / 100.0 if dividend_yield > 0.35 else dividend_yield
            s = _lerp(dy, [(0.0, 25.0), (0.02, 50.0), (0.035, 70.0), (0.055, 84.0), (0.08, 72.0), (0.12, 45.0)])
            val_metrics.append(
                MetricEvaluation(
                    key="dividend_yield",
                    label="Dividend Yield",
                    pillar="valuation",
                    raw_value=dy,
                    formatted_value=fmt_pct(dy),
                    score=round(s, 1),
                    weight=2.0,
                    status=_status_from_score(s),
                    note=f"Dividend yield ({fmt_pct(dy)})",
                )
            )

    # =========================================================================
    # PILLAR 2: PROFITABILITY & CAPITAL EFFICIENCY
    # =========================================================================
    prof_metrics: List[MetricEvaluation] = []
    prof_max_weight = 0.0

    # 2a. Operating Margin (sector-calibrated!)
    prof_max_weight += 3.0
    if op_margin is not None:
        good = profile.op_margin_good
        s = _lerp(
            op_margin,
            [
                (-0.15, 8.0),
                (0.0, 24.0),
                (good * 0.5, 48.0),
                (good, 70.0),
                (good * 1.6, 86.0),
                (good * 2.4, 96.0),
            ],
        )
        note = (
            f"Strong operating margin ({fmt_pct(op_margin)})"
            if s >= 68
            else (
                f"Weak operating margin ({fmt_pct(op_margin)})"
                if s <= 38
                else f"Operating margin ({fmt_pct(op_margin)})"
            )
        )
        prof_metrics.append(
            MetricEvaluation(
                key="operating_margins",
                label="Operating Margin",
                pillar="profitability",
                raw_value=op_margin,
                formatted_value=fmt_pct(op_margin),
                score=round(s, 1),
                weight=3.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 2b. Gross Margin (sector-calibrated)
    prof_max_weight += 2.0
    if gross_margin is not None:
        good_gm = profile.gross_margin_good
        s = _lerp(
            gross_margin,
            [
                (0.0, 15.0),
                (good_gm * 0.5, 42.0),
                (good_gm, 68.0),
                (good_gm * 1.35, 84.0),
                (min(0.90, good_gm * 1.75), 94.0),
            ],
        )
        note = (
            f"Healthy gross margin ({fmt_pct(gross_margin)})"
            if s >= 68
            else (
                f"Thin gross margin ({fmt_pct(gross_margin)})"
                if s <= 38
                else f"Gross margin ({fmt_pct(gross_margin)})"
            )
        )
        prof_metrics.append(
            MetricEvaluation(
                key="gross_margins",
                label="Gross Margin",
                pillar="profitability",
                raw_value=gross_margin,
                formatted_value=fmt_pct(gross_margin),
                score=round(s, 1),
                weight=2.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 2c. Net Profit Margin (sector-calibrated)
    prof_max_weight += 2.0
    if profit_margin is not None:
        good_pm = profile.profit_margin_good
        s = _lerp(
            profit_margin,
            [
                (-0.15, 8.0),
                (0.0, 24.0),
                (good_pm * 0.5, 48.0),
                (good_pm, 70.0),
                (good_pm * 1.8, 88.0),
                (good_pm * 2.8, 96.0),
            ],
        )
        note = (
            f"Strong net margin ({fmt_pct(profit_margin)})"
            if s >= 68
            else (
                f"Negative/weak net margin ({fmt_pct(profit_margin)})"
                if s <= 38
                else f"Net margin ({fmt_pct(profit_margin)})"
            )
        )
        prof_metrics.append(
            MetricEvaluation(
                key="profit_margins",
                label="Net Profit Margin",
                pillar="profitability",
                raw_value=profit_margin,
                formatted_value=fmt_pct(profit_margin),
                score=round(s, 1),
                weight=2.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 2d. Return on Equity (skip if negative book equity distorts denominator)
    prof_max_weight += 2.5
    if roe is not None and not has_negative_equity:
        # Cap extreme leverage-distorted ROE > 150%
        roe_eff = min(roe, 0.80)
        s = _lerp(
            roe_eff,
            [(-0.10, 10.0), (0.0, 24.0), (0.08, 48.0), (0.15, 70.0), (0.25, 86.0), (0.40, 95.0)],
        )
        note = (
            f"High ROE ({fmt_pct(roe)})"
            if s >= 68
            else (f"Weak ROE ({fmt_pct(roe)})" if s <= 38 else f"ROE ({fmt_pct(roe)})")
        )
        prof_metrics.append(
            MetricEvaluation(
                key="return_on_equity",
                label="Return on Equity",
                pillar="profitability",
                raw_value=roe,
                formatted_value=fmt_pct(roe),
                score=round(s, 1),
                weight=2.5,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 2e. Return on Assets (un-distorted by buybacks / leverage; key for Banks & Retail)
    prof_max_weight += 2.5
    if roa is not None:
        if profile.profile_type == "financials":
            # Banks: 1.0% ROA is solid, 1.5%+ is elite
            s = _lerp(
                roa,
                [(-0.005, 10.0), (0.003, 32.0), (0.008, 56.0), (0.012, 76.0), (0.018, 92.0)],
            )
        else:
            s = _lerp(
                roa,
                [(-0.05, 10.0), (0.0, 24.0), (0.04, 48.0), (0.08, 70.0), (0.14, 86.0), (0.22, 95.0)],
            )
        note = (
            f"Strong ROA ({fmt_pct(roa)})"
            if s >= 68
            else (f"Low ROA ({fmt_pct(roa)})" if s <= 38 else f"ROA ({fmt_pct(roa)})")
        )
        prof_metrics.append(
            MetricEvaluation(
                key="return_on_assets",
                label="Return on Assets",
                pillar="profitability",
                raw_value=roa,
                formatted_value=fmt_pct(roa),
                score=round(s, 1),
                weight=2.5,
                status=_status_from_score(s),
                note=note,
            )
        )

    # =========================================================================
    # PILLAR 3: CASH FLOW & EARNINGS QUALITY
    # =========================================================================
    cf_metrics: List[MetricEvaluation] = []
    cf_max_weight = 0.0

    # 3a. Free Cash Flow Margin
    cf_max_weight += 3.0
    if fcf_margin is not None:
        s = _lerp(
            fcf_margin,
            [(-0.10, 10.0), (0.0, 26.0), (0.06, 52.0), (0.14, 74.0), (0.24, 88.0), (0.35, 96.0)],
        )
        note = (
            f"Strong FCF margin ({fmt_pct(fcf_margin)})"
            if s >= 68
            else (
                f"Negative/weak FCF margin ({fmt_pct(fcf_margin)})"
                if s <= 38
                else f"FCF margin ({fmt_pct(fcf_margin)})"
            )
        )
        cf_metrics.append(
            MetricEvaluation(
                key="fcf_margin",
                label="FCF Margin",
                pillar="cash_flow",
                raw_value=fcf_margin,
                formatted_value=fmt_pct(fcf_margin),
                score=round(s, 1),
                weight=3.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 3b. FCF-to-Net-Income Conversion (Earnings Quality / Accruals)
    cf_max_weight += 2.5
    if fcf_conversion is not None:
        s = _lerp(
            fcf_conversion,
            [(-0.2, 14.0), (0.3, 36.0), (0.7, 58.0), (1.0, 78.0), (1.3, 90.0)],
        )
        note = (
            f"High cash conversion ({fmt_pct(fcf_conversion, 0)} of net income)"
            if s >= 68
            else (
                f"Weak cash conversion ({fmt_pct(fcf_conversion, 0)} of net income)"
                if s <= 38
                else f"Cash conversion ({fmt_pct(fcf_conversion, 0)})"
            )
        )
        cf_metrics.append(
            MetricEvaluation(
                key="fcf_conversion",
                label="FCF / Net Income",
                pillar="cash_flow",
                raw_value=fcf_conversion,
                formatted_value=fmt_pct(fcf_conversion, 0),
                score=round(s, 1),
                weight=2.5,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 3c. Operating Cash Flow / FCF Sign & Yield
    cf_max_weight += 2.0
    if fcf is not None:
        if fcf < 0:
            risk_flags.append(
                FundamentalRiskFlag(
                    code="negative_fcf",
                    severity="high" if (ocf is not None and ocf < 0) else "medium",
                    label="Negative Free Cash Flow",
                    detail="Company is burning free cash flow over the trailing 12 months",
                )
            )
        if fcf_yield is not None:
            s = _lerp(
                fcf_yield,
                [(-0.04, 12.0), (0.0, 26.0), (0.025, 52.0), (0.05, 74.0), (0.08, 88.0)],
            )
            cf_metrics.append(
                MetricEvaluation(
                    key="fcf_quality_yield",
                    label="Free Cash Flow Yield",
                    pillar="cash_flow",
                    raw_value=fcf_yield,
                    formatted_value=fmt_pct(fcf_yield),
                    score=round(s, 1),
                    weight=2.0,
                    status=_status_from_score(s),
                    note=(
                        f"Cash generative ({fmt_pct(fcf_yield)} FCF yield)"
                        if s >= 68
                        else (f"Cash burn ({fmt_pct(fcf_yield)} FCF yield)" if s <= 38 else "")
                    ),
                )
            )
        elif ocf is not None:
            s = 72.0 if (fcf > 0 and ocf > 0) else (42.0 if ocf > 0 else 18.0)
            cf_metrics.append(
                MetricEvaluation(
                    key="operating_cash_flow",
                    label="Operating Cash Flow",
                    pillar="cash_flow",
                    raw_value=ocf,
                    formatted_value="Positive" if ocf > 0 else "Negative",
                    score=s,
                    weight=2.0,
                    status=_status_from_score(s),
                    note="Positive operating & free cash flow" if s >= 68 else "Cash flow strain",
                )
            )

    # 3d. Payout Sustainability (for dividend payers / REITs)
    if payout_ratio is not None and payout_ratio > 0:
        cf_max_weight += 1.5
        if profile.profile_type == "reit":
            s = _lerp(payout_ratio, [(0.40, 72.0), (0.75, 78.0), (0.95, 60.0), (1.20, 32.0), (1.50, 15.0)])
        else:
            s = _lerp(payout_ratio, [(0.15, 78.0), (0.45, 76.0), (0.70, 58.0), (0.95, 34.0), (1.25, 14.0)])
        cf_metrics.append(
            MetricEvaluation(
                key="payout_ratio",
                label="Payout Ratio",
                pillar="cash_flow",
                raw_value=payout_ratio,
                formatted_value=fmt_pct(payout_ratio, 0),
                score=round(s, 1),
                weight=1.5,
                status=_status_from_score(s),
                note=(
                    f"Well-covered dividend ({fmt_pct(payout_ratio, 0)} payout)"
                    if s >= 68
                    else (f"Stretched payout ratio ({fmt_pct(payout_ratio, 0)})" if s <= 38 else "")
                ),
            )
        )

    # =========================================================================
    # PILLAR 4: GROWTH & MOMENTUM
    # =========================================================================
    grow_metrics: List[MetricEvaluation] = []
    grow_max_weight = 0.0

    # 4a. Revenue Growth
    grow_max_weight += 3.0
    if rev_growth is not None:
        if rev_growth < -0.05:
            risk_flags.append(
                FundamentalRiskFlag(
                    code="revenue_contraction",
                    severity="high" if rev_growth < -0.15 else "medium",
                    label="Revenue Contraction",
                    detail=f"Revenue declined {fmt_pct(rev_growth)} YoY",
                )
            )
        s = _lerp(
            rev_growth,
            [(-0.20, 10.0), (-0.05, 28.0), (0.02, 46.0), (0.08, 64.0), (0.16, 80.0), (0.30, 94.0)],
        )
        note = (
            f"Strong revenue growth ({fmt_pct(rev_growth)})"
            if s >= 68
            else (
                f"Declining revenue ({fmt_pct(rev_growth)})"
                if s <= 38
                else f"Moderate revenue growth ({fmt_pct(rev_growth)})"
            )
        )
        grow_metrics.append(
            MetricEvaluation(
                key="revenue_growth",
                label="Revenue Growth",
                pillar="growth",
                raw_value=rev_growth,
                formatted_value=fmt_pct(rev_growth),
                score=round(s, 1),
                weight=3.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 4b. Earnings Growth
    grow_max_weight += 3.0
    if earn_growth is not None:
        s = _lerp(
            earn_growth,
            [(-0.30, 10.0), (-0.10, 26.0), (0.0, 44.0), (0.10, 64.0), (0.22, 82.0), (0.40, 95.0)],
        )
        note = (
            f"Strong earnings growth ({fmt_pct(earn_growth)})"
            if s >= 68
            else (
                f"Contracting earnings ({fmt_pct(earn_growth)})"
                if s <= 38
                else f"Earnings growth ({fmt_pct(earn_growth)})"
            )
        )
        grow_metrics.append(
            MetricEvaluation(
                key="earnings_growth",
                label="Earnings Growth",
                pillar="growth",
                raw_value=earn_growth,
                formatted_value=fmt_pct(earn_growth),
                score=round(s, 1),
                weight=3.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 4c. Quarterly Earnings Growth
    grow_max_weight += 2.0
    if q_earn_growth is not None:
        s = _lerp(
            q_earn_growth,
            [(-0.30, 12.0), (-0.10, 28.0), (0.0, 46.0), (0.12, 66.0), (0.25, 82.0), (0.45, 94.0)],
        )
        note = (
            f"Accelerating quarterly EPS ({fmt_pct(q_earn_growth)})"
            if s >= 68
            else (
                f"Weak quarterly EPS ({fmt_pct(q_earn_growth)})"
                if s <= 38
                else f"Quarterly EPS ({fmt_pct(q_earn_growth)})"
            )
        )
        grow_metrics.append(
            MetricEvaluation(
                key="earnings_quarterly_growth",
                label="Quarterly Earnings Growth",
                pillar="growth",
                raw_value=q_earn_growth,
                formatted_value=fmt_pct(q_earn_growth),
                score=round(s, 1),
                weight=2.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # =========================================================================
    # PILLAR 5: BALANCE SHEET & FINANCIAL HEALTH
    # =========================================================================
    bs_metrics: List[MetricEvaluation] = []
    bs_max_weight = 0.0

    # 5a. Net Debt / EBITDA (skipped for Financials)
    if not profile.skip_ev_ebitda:
        bs_max_weight += 3.0
        if net_debt_to_ebitda is not None:
            if net_debt_to_ebitda > 4.0:
                risk_flags.append(
                    FundamentalRiskFlag(
                        code="high_leverage",
                        severity="high" if net_debt_to_ebitda > 5.5 else "medium",
                        label="High Leverage",
                        detail=f"Net Debt / EBITDA is elevated at {fmt_ratio(net_debt_to_ebitda)}",
                    )
                )
            s = _lerp(
                net_debt_to_ebitda,
                [(-1.0, 95.0), (0.0, 86.0), (1.0, 74.0), (2.2, 56.0), (3.5, 36.0), (5.5, 14.0)],
            )
            note = (
                f"Net cash / low leverage ({fmt_ratio(net_debt_to_ebitda)} Net Debt/EBITDA)"
                if s >= 68
                else (
                    f"High leverage ({fmt_ratio(net_debt_to_ebitda)} Net Debt/EBITDA)"
                    if s <= 38
                    else f"Net Debt/EBITDA ({fmt_ratio(net_debt_to_ebitda)})"
                )
            )
            bs_metrics.append(
                MetricEvaluation(
                    key="net_debt_to_ebitda",
                    label="Net Debt / EBITDA",
                    pillar="balance_sheet",
                    raw_value=net_debt_to_ebitda,
                    formatted_value=fmt_ratio(net_debt_to_ebitda),
                    score=round(s, 1),
                    weight=3.0,
                    status=_status_from_score(s),
                    note=note,
                )
            )

    # 5b. Cash-to-Debt Ratio
    bs_max_weight += 2.0
    if cash_to_debt is not None:
        s = _lerp(
            cash_to_debt,
            [(0.05, 18.0), (0.20, 38.0), (0.50, 58.0), (1.00, 78.0), (2.00, 92.0)],
        )
        note = (
            f"Strong cash cushion ({fmt_ratio(min(cash_to_debt, 9.9))} Cash/Debt)"
            if s >= 68
            else (f"Thin cash vs debt ({fmt_ratio(cash_to_debt)})" if s <= 38 else "")
        )
        bs_metrics.append(
            MetricEvaluation(
                key="cash_to_debt",
                label="Cash / Debt",
                pillar="balance_sheet",
                raw_value=cash_to_debt,
                formatted_value=">9.9x" if cash_to_debt >= 9.9 else fmt_ratio(cash_to_debt),
                score=round(s, 1),
                weight=2.0,
                status=_status_from_score(s),
                note=note,
            )
        )

    # 5c. Debt-to-Equity (sector-calibrated; skipped when negative equity or de-emphasized for banks)
    if not has_negative_equity and not profile.de_emphasize_debt_to_equity:
        bs_max_weight += 2.0
        if debt_to_equity is not None:
            ref_de = profile.de_comfortable
            if debt_to_equity > max(3.0, ref_de * 3.0) and not any(
                f.code == "high_leverage" for f in risk_flags
            ):
                risk_flags.append(
                    FundamentalRiskFlag(
                        code="high_leverage",
                        severity="medium",
                        label="High Debt/Equity",
                        detail=f"Debt-to-Equity ratio is {fmt_ratio(debt_to_equity)}",
                    )
                )
            ratio = debt_to_equity / max(ref_de, 0.3)
            s = _lerp(
                ratio,
                [(0.20, 90.0), (0.60, 78.0), (1.00, 64.0), (1.75, 44.0), (2.75, 24.0), (4.00, 10.0)],
            )
            note = (
                f"Conservative debt ({fmt_ratio(debt_to_equity)} D/E)"
                if s >= 68
                else (
                    f"Elevated debt ({fmt_ratio(debt_to_equity)} D/E)"
                    if s <= 38
                    else f"Debt/Equity ({fmt_ratio(debt_to_equity)})"
                )
            )
            bs_metrics.append(
                MetricEvaluation(
                    key="debt_to_equity",
                    label="Debt / Equity",
                    pillar="balance_sheet",
                    raw_value=debt_to_equity,
                    formatted_value=fmt_ratio(debt_to_equity),
                    score=round(s, 1),
                    weight=2.0,
                    status=_status_from_score(s),
                    note=note,
                )
            )

    # 5d. Current Ratio & Quick Ratio (skipped for Financials & REITs)
    if not profile.skip_liquidity_ratios:
        bs_max_weight += 2.0
        if current_ratio is not None:
            s = _lerp(
                current_ratio,
                [(0.5, 14.0), (0.9, 34.0), (1.2, 54.0), (1.8, 76.0), (2.8, 88.0)],
            )
            note = (
                f"Healthy liquidity ({fmt_ratio(current_ratio)} current ratio)"
                if s >= 68
                else (
                    f"Tight short-term liquidity ({fmt_ratio(current_ratio)} current ratio)"
                    if s <= 38
                    else f"Current ratio ({fmt_ratio(current_ratio)})"
                )
            )
            bs_metrics.append(
                MetricEvaluation(
                    key="current_ratio",
                    label="Current Ratio",
                    pillar="balance_sheet",
                    raw_value=current_ratio,
                    formatted_value=fmt_ratio(current_ratio),
                    score=round(s, 1),
                    weight=2.0,
                    status=_status_from_score(s),
                    note=note,
                )
            )

        bs_max_weight += 1.0
        if quick_ratio is not None:
            s = _lerp(
                quick_ratio,
                [(0.4, 16.0), (0.8, 38.0), (1.1, 58.0), (1.6, 78.0), (2.4, 88.0)],
            )
            bs_metrics.append(
                MetricEvaluation(
                    key="quick_ratio",
                    label="Quick Ratio",
                    pillar="balance_sheet",
                    raw_value=quick_ratio,
                    formatted_value=fmt_ratio(quick_ratio),
                    score=round(s, 1),
                    weight=1.0,
                    status=_status_from_score(s),
                    note="",
                )
            )

    # =========================================================================
    # AGGREGATE 5 PILLARS + HORIZON SUB-SCORES
    # =========================================================================
    pw = profile.pillar_weights
    pillars: Dict[str, PillarScore] = {
        "valuation": _score_pillar_metrics("valuation", val_metrics, val_max_weight, pw["valuation"]),
        "profitability": _score_pillar_metrics(
            "profitability", prof_metrics, prof_max_weight, pw["profitability"]
        ),
        "cash_flow": _score_pillar_metrics("cash_flow", cf_metrics, cf_max_weight, pw["cash_flow"]),
        "growth": _score_pillar_metrics("growth", grow_metrics, grow_max_weight, pw["growth"]),
        "balance_sheet": _score_pillar_metrics(
            "balance_sheet", bs_metrics, bs_max_weight, pw["balance_sheet"]
        ),
    }

    active_pillars = [p for p in pillars.values() if p.has_data]
    has_data = len(active_pillars) > 0

    def _combine_pillars(weight_map: Dict[str, float]) -> float:
        num = 0.0
        den = 0.0
        for pkey, p in pillars.items():
            if not p.has_data:
                continue
            w = weight_map.get(pkey, 0.0)
            if w > 0:
                num += p.score * w
                den += w
        return (num / den) if den > 0 else 50.0

    raw_overall = _combine_pillars(profile.pillar_weights)
    raw_medium = _combine_pillars(profile.medium_weights)
    raw_long = _combine_pillars(profile.long_weights)

    # Cap unprofitable stocks so missing valuation cannot inflate them into STRONG BUY
    if is_unprofitable:
        cap = 66.0 if is_unprofitable_growth else 56.0
        raw_overall = min(raw_overall, cap)
        raw_medium = min(raw_medium, cap)
        raw_long = min(raw_long, min(cap, 58.0))

    # Severe fundamental distress detection (feeds long-term guardrail in recommendation_engine)
    has_neg_fcf = any(f.code == "negative_fcf" for f in risk_flags)
    has_rev_drop = any(f.code == "revenue_contraction" for f in risk_flags)
    has_neg_op = op_margin is not None and op_margin < 0
    if (has_neg_fcf and has_neg_op and has_rev_drop) or (
        is_unprofitable and has_rev_drop and any(f.code == "high_leverage" for f in risk_flags)
    ):
        risk_flags.append(
            FundamentalRiskFlag(
                code="severe_fundamental_distress",
                severity="high",
                label="Fundamental Distress",
                detail="Concurrent negative cash flow, operating losses, or revenue contraction with leverage",
            )
        )

    # Weighted coverage confidence (0-100)
    total_pillar_w = sum(profile.pillar_weights.values()) or 1.0
    confidence = sum(
        (pillars[k].confidence if pillars[k].has_data else 0.0) * profile.pillar_weights.get(k, 0.0)
        for k in PILLAR_ORDER
    ) / total_pillar_w
    confidence = round(min(100.0, max(0.0, confidence)), 1)

    if has_data and confidence < 40.0:
        risk_flags.append(
            FundamentalRiskFlag(
                code="low_coverage",
                severity="low",
                label="Limited Data Coverage",
                detail=f"Only {round(confidence)}% of fundamental pillar metrics were available",
            )
        )

    if profile.profile_type == "financials":
        data_notes.append("Scored with Financials profile (P/B, ROE, ROA; industrial liquidity skipped)")
    elif profile.profile_type == "reit":
        data_notes.append("Scored with REIT profile (cash flow, yield, leverage; GAAP P/E de-emphasized)")
    elif profile.profile_type == "unprofitable_growth":
        data_notes.append("Scored with Unprofitable Growth profile (EV/Revenue, growth, cash runway; capped)")
    if peer_pe_med is not None:
        data_notes.append(f"Peer median P/E benchmark: {fmt_ratio(peer_pe_med)}")

    strengths, concerns = collect_strengths_and_concerns(pillars, risk_flags)
    summary = build_overall_summary(has_data, strengths, concerns)
    horizons = build_horizon_fundamentals(
        raw_medium,
        raw_long,
        pillars,
        risk_flags,
        has_data=has_data,
        label_fn=_fundamental_label,
    )

    overall_score = round(raw_overall, 1) if has_data else 50.0
    overall_label = _fundamental_label(overall_score) if has_data else "N/A"

    return FundamentalReport(
        symbol=sym,
        sector=sector_raw,
        industry=industry_raw,
        canonical_sector=profile.canonical_sector,
        profile_type=profile.profile_type,
        score=overall_score,
        label=overall_label,
        confidence=confidence,
        has_data=has_data,
        data_coverage_pct=confidence,
        pillars=pillars,
        horizons=horizons,
        risk_flags=risk_flags,
        strengths=strengths,
        concerns=concerns,
        peer_context=peer_medians,
        summary=summary,
        data_notes=data_notes,
    )
