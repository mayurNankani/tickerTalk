"""Pure MarketPulseReport assembler from fetched raw market data.

Stdlib + ``core.*`` only — zero external I/O or third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.analysis.market_pulse.regime import synthesize_market_regime_posture
from core.analysis.market_pulse.session import ET, _finite, classify_us_market_session
from core.analysis.market_pulse.snapshots import (
    INDEX_DISPLAY_NAMES,
    build_index_quote_snapshot,
    build_sector_breadth_snapshot,
    build_volatility_rates_snapshot,
)
from core.analysis.market_pulse.volume import (
    BENCHMARK_ETF_SYMBOLS,
    build_composite_volume_summary,
    compute_benchmark_volume_snapshot,
)
from core.analysis.technical.indicators import (
    SECTOR_ETF_MAP,
    BarInput,
    clean_candles,
)
from core.models.market_pulse import (
    BenchmarkVolumeSnapshot,
    IndexQuoteSnapshot,
    MarketHeadline,
    MarketPulseReport,
    MarketSessionInfo,
    SectorPerformance,
)


def _extract_quote_from_candles(
    candles: Optional[Sequence[BarInput]],
    live: Optional[Mapping[str, Optional[float]]],
    session: MarketSessionInfo,
    today_et: date,
    *,
    allow_volume: bool = True,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[float]]:
    """Combine live fast_info overlay with daily candles safely (never reading ^ volume)."""
    bars = clean_candles(candles)
    live = live or {}

    price = _finite(live.get("price"))
    prev_close = _finite(live.get("prev_close"))
    day_high = _finite(live.get("day_high"))
    day_low = _finite(live.get("day_low"))
    volume = _finite(live.get("volume")) if allow_volume else None

    if bars:
        latest = bars[-1]
        if price is None:
            price = latest.close
        if day_high is None:
            day_high = latest.high
        if day_low is None:
            day_low = latest.low
        if prev_close is None:
            if session.state == "regular" and latest.day == today_et and len(bars) >= 2:
                prev_close = bars[-2].close
            elif len(bars) >= 2:
                prev_close = bars[-2].close
        if allow_volume and volume is None and latest.volume is not None and latest.volume > 0.0:
            volume = latest.volume

    return price, prev_close, day_high, day_low, volume


def assemble_market_pulse_report(
    *,
    candles_by_symbol: Mapping[str, Sequence[BarInput]],
    live_quotes: Mapping[str, Mapping[str, Optional[float]]] = (),  # type: ignore[assignment]
    movers: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    headlines: Optional[Sequence[Any]] = None,
    now: Optional[datetime] = None,
) -> MarketPulseReport:
    """Assemble a full ``MarketPulseReport`` from fetched raw market data (pure, deterministic)."""
    utc_now = (
        now.astimezone(timezone.utc)
        if (now is not None and now.tzinfo is not None)
        else (now.replace(tzinfo=timezone.utc) if now is not None else datetime.now(timezone.utc))
    )
    et_now = utc_now.astimezone(ET)
    today_et = et_now.date()
    session = classify_us_market_session(utc_now)
    quotes_map = dict(live_quotes) if isinstance(live_quotes, Mapping) else {}
    unavailable_sections: List[str] = []

    # 1. Major US Indices (NEVER read volume for ^ symbols)
    indices: List[IndexQuoteSnapshot] = []
    for sym, display_name in INDEX_DISPLAY_NAMES.items():
        px, prev, hi, lo, _ = _extract_quote_from_candles(
            candles_by_symbol.get(sym),
            quotes_map.get(sym),
            session,
            today_et,
            allow_volume=False,
        )
        snap = build_index_quote_snapshot(
            sym, display_name, price=px, prev_close=prev, day_high=hi, day_low=lo
        )
        if snap is not None:
            indices.append(snap)
    if not indices:
        unavailable_sections.append("indices")

    # 2. Benchmark ETF Volume & Trend (SPY, QQQ, IWM)
    etf_components: List[BenchmarkVolumeSnapshot] = []
    for sym in BENCHMARK_ETF_SYMBOLS:
        cands = candles_by_symbol.get(sym)
        live = quotes_map.get(sym) or {}
        if not cands and _finite(live.get("price")) is None:
            continue
        etf_components.append(
            compute_benchmark_volume_snapshot(
                sym,
                cands,
                session,
                utc_now,
                live_price=_finite(live.get("price")),
                live_prev_close=_finite(live.get("prev_close")),
                live_volume=_finite(live.get("volume")),
            )
        )
    volume_summary = (
        build_composite_volume_summary(etf_components, session) if etf_components else None
    )
    if volume_summary is None or (
        volume_summary.composite_paced_rvol is None
        and volume_summary.composite_raw_rvol is None
        and volume_summary.band == "Unavailable"
    ):
        unavailable_sections.append("volume")

    # Check total feed availability: if BOTH indices and benchmark ETFs failed, unavailable
    if not indices and not etf_components:
        return MarketPulseReport(
            available=False,
            unavailable_reason=(
                "Live US market index and benchmark ETF feeds are temporarily unavailable."
            ),
            session=session,
            posture=None,
            indices=[],
            volume=None,
            volatility_rates=None,
            sector_breadth=None,
            movers={},
            headlines=[],
            unavailable_sections=[
                "indices",
                "volume",
                "volatility_rates",
                "sector_breadth",
                "movers",
                "headlines",
            ],
            as_of_utc=utc_now.isoformat(),
        )

    # 3. Volatility & Rates (^VIX and ^TNX — NEVER read volume for ^ symbols)
    vix_px, vix_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("^VIX"),
        quotes_map.get("^VIX"),
        session,
        today_et,
        allow_volume=False,
    )
    tnx_px, tnx_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("^TNX"),
        quotes_map.get("^TNX"),
        session,
        today_et,
        allow_volume=False,
    )
    volatility_rates = build_volatility_rates_snapshot(
        vix_level=vix_px,
        vix_prev_close=vix_prev,
        tnx_yield_pct=tnx_px,
        tnx_prev_close=tnx_prev,
    )
    if volatility_rates.vix_level is None and volatility_rates.tnx_yield_pct is None:
        unavailable_sections.append("volatility_rates")

    # 4. Sector Breadth (11 SPDR ETFs + RSP vs SPY spread)
    sector_items: List[SectorPerformance] = []
    for sector_name, etf_sym in SECTOR_ETF_MAP.items():
        px, prev, _, _, _ = _extract_quote_from_candles(
            candles_by_symbol.get(etf_sym),
            quotes_map.get(etf_sym),
            session,
            today_et,
            allow_volume=False,
        )
        if px is not None and px > 0.0:
            chg = (
                round(((px - prev) / prev) * 100.0, 2)
                if (prev is not None and prev > 0.0)
                else None
            )
            sector_items.append(
                SectorPerformance(
                    symbol=etf_sym,
                    sector=sector_name,
                    price=round(px, 2),
                    change_pct=chg,
                )
            )

    rsp_px, rsp_prev, _, _, _ = _extract_quote_from_candles(
        candles_by_symbol.get("RSP"),
        quotes_map.get("RSP"),
        session,
        today_et,
        allow_volume=False,
    )
    rsp_chg = (
        round(((rsp_px - rsp_prev) / rsp_prev) * 100.0, 2)
        if (rsp_px is not None and rsp_prev is not None and rsp_prev > 0.0)
        else None
    )
    spy_comp = next((c for c in etf_components if c.symbol == "SPY"), None)
    spy_chg = spy_comp.change_pct if spy_comp else None

    sector_breadth = build_sector_breadth_snapshot(
        sector_items,
        rsp_change_pct=rsp_chg,
        spy_change_pct=spy_chg,
    )
    if sector_breadth.total_count == 0:
        unavailable_sections.append("sector_breadth")

    # 5. 4-Pillar Regime Posture
    posture = synthesize_market_regime_posture(
        spy_candles=candles_by_symbol.get("SPY"),
        vix_candles=candles_by_symbol.get("^VIX"),
        indices=indices,
        volume=volume_summary,
        volatility_rates=volatility_rates,
        sector_breadth=sector_breadth if sector_breadth.total_count > 0 else None,
    )

    # 6. Movers (fail-open)
    clean_movers = dict(movers) if isinstance(movers, dict) else {}
    if not any(clean_movers.get(k) for k in ("gainers", "losers", "most_active")):
        unavailable_sections.append("movers")

    # 7. Market Headlines (fail-open)
    parsed_headlines: List[MarketHeadline] = []
    for item in headlines or ():
        if isinstance(item, MarketHeadline):
            if item.headline and item.url:
                parsed_headlines.append(item)
        elif isinstance(item, Mapping):
            hl = str(item.get("headline") or item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            src = str(item.get("source") or "").strip()
            pub = item.get("published_at") or item.get("datetime")
            pub_str = str(pub).strip() if pub else None
            if hl and url:
                parsed_headlines.append(
                    MarketHeadline(headline=hl, url=url, source=src, published_at=pub_str)
                )
    if not parsed_headlines:
        unavailable_sections.append("headlines")

    return MarketPulseReport(
        available=True,
        unavailable_reason=None,
        session=session,
        posture=posture,
        indices=indices,
        volume=volume_summary,
        volatility_rates=volatility_rates,
        sector_breadth=sector_breadth if sector_breadth.total_count > 0 else None,
        movers=clean_movers,
        headlines=parsed_headlines[:3],
        unavailable_sections=unavailable_sections,
        as_of_utc=utc_now.isoformat(),
    )
