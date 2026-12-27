"""Yahoo Finance batched market-pulse adapter.

Fetches major US indices, volatility/rates, liquid benchmark ETFs, and all 11
SPDR sector ETFs using batched ``yf.download`` plus a bounded parallel
``fast_info`` overlay for core symbols.

Data integrity rules:
- NEVER read volume for ``^``-prefixed index/volatility/rate symbols.
- NEVER substitute 3-month average volume for missing live volume.
- Strictly validate ``0 < ^TNX < 20`` so malformed yield ticks are discarded.
- Fail open per symbol/batch with strict per-task timeouts (<= 2.5s for fast_info).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime
import logging
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import yfinance as yf

from core.analysis.technical.indicators import SECTOR_ETF_MAP
from core.models.price import Candle

logger = logging.getLogger(__name__)

INDEX_SYMBOLS: Tuple[str, ...] = ("^GSPC", "^IXIC", "^DJI", "^RUT")
VOL_RATE_SYMBOLS: Tuple[str, ...] = ("^VIX", "^TNX")
BENCHMARK_ETF_SYMBOLS: Tuple[str, ...] = ("SPY", "QQQ", "IWM", "RSP")
SECTOR_ETF_SYMBOLS: Tuple[str, ...] = tuple(SECTOR_ETF_MAP.values())

# Symbols needing 1y daily bars (SMA200, SMA50 slope, 20d completed volume, ATR14, regime)
LONG_HISTORY_SYMBOLS: Tuple[str, ...] = ("SPY", "QQQ", "IWM", "^VIX")

# Symbols needing only recent 5d daily bars (level, prev close, day range, 1d % change)
SHORT_HISTORY_SYMBOLS: Tuple[str, ...] = (
    "^GSPC",
    "^IXIC",
    "^DJI",
    "^RUT",
    "^TNX",
    "RSP",
    *SECTOR_ETF_SYMBOLS,
)

# Core symbols overlaid with fast_info for fresher intraday price/volume/range
CORE_FAST_INFO_SYMBOLS: Tuple[str, ...] = (
    "^GSPC",
    "^IXIC",
    "^DJI",
    "^RUT",
    "^VIX",
    "^TNX",
    "SPY",
    "QQQ",
    "IWM",
    "RSP",
)


class YahooMarketPulseAdapter:
    """Batched Yahoo Finance data fetcher for the US Market Pulse pipeline."""

    def __init__(
        self,
        *,
        batch_timeout: float = 3.2,
        fast_info_timeout: float = 2.2,
    ) -> None:
        self.batch_timeout = batch_timeout
        self.fast_info_timeout = min(2.5, max(0.5, fast_info_timeout))
        self.logger = logger

    @staticmethod
    def _to_finite_float(value: Any) -> Optional[float]:
        if value is None or isinstance(value, bool):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None

    @classmethod
    def _validate_tnx(cls, value: Any) -> Optional[float]:
        num = cls._to_finite_float(value)
        if num is None or not (0.0 < num < 20.0):
            return None
        return num

    def _extract_symbol_candles(self, df: Any, symbol: str) -> List[Candle]:
        """Extract clean Candle list for ``symbol`` from a batched or single yfinance DataFrame."""
        if df is None or getattr(df, "empty", True):
            return []

        sym_df = None
        columns = getattr(df, "columns", None)
        if columns is not None and hasattr(columns, "nlevels") and columns.nlevels > 1:
            level0 = columns.get_level_values(0)
            if symbol in level0:
                sym_df = df[symbol]
            else:
                level1 = columns.get_level_values(1)
                if symbol in level1:
                    sym_df = df.xs(symbol, axis=1, level=1)
        else:
            sym_df = df

        if sym_df is None or getattr(sym_df, "empty", True):
            return []

        is_caret = symbol.startswith("^")
        is_tnx = symbol == "^TNX"
        candles: List[Candle] = []

        for idx, row in sym_df.iterrows():
            close = self._to_finite_float(row.get("Close"))
            if close is None or close <= 0.0:
                continue
            if is_tnx and not (0.0 < close < 20.0):
                continue

            open_val = self._to_finite_float(row.get("Open"))
            high_val = self._to_finite_float(row.get("High"))
            low_val = self._to_finite_float(row.get("Low"))
            if is_tnx:
                open_val = open_val if (open_val is not None and 0.0 < open_val < 20.0) else close
                high_val = high_val if (high_val is not None and 0.0 < high_val < 20.0) else close
                low_val = low_val if (low_val is not None and 0.0 < low_val < 20.0) else close

            # NEVER read volume for ^ indices/volatility/rates
            vol_val: Optional[float] = None
            if not is_caret:
                raw_vol = self._to_finite_float(row.get("Volume"))
                if raw_vol is not None and raw_vol > 0.0:
                    vol_val = raw_vol

            ts = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else datetime.fromtimestamp(float(idx))
            candles.append(
                Candle(
                    timestamp=ts,
                    open=open_val,
                    high=high_val,
                    low=low_val,
                    close=close,
                    volume=vol_val,
                )
            )
        return candles

    def _download_batch(self, symbols: Sequence[str], period: str) -> Dict[str, List[Candle]]:
        """Run one batched ``yf.download`` call and unpack candles per symbol."""
        if not symbols:
            return {}
        try:
            df = yf.download(
                tickers=" ".join(symbols),
                period=period,
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
            )
        except Exception as exc:
            self.logger.warning("Batched yf.download failed for period=%s: %s", period, exc)
            return {}

        if df is None or getattr(df, "empty", True):
            return {}

        out: Dict[str, List[Candle]] = {}
        for sym in symbols:
            try:
                cands = self._extract_symbol_candles(df, sym)
                if cands:
                    out[sym] = cands
            except Exception as exc:
                self.logger.debug("Failed unpacking candles for %s: %s", sym, exc)
        return out

    def _fetch_fast_info_one(self, symbol: str) -> Optional[Dict[str, Optional[float]]]:
        """Fetch live fast_info overlay for a single core symbol."""
        is_caret = symbol.startswith("^")
        is_tnx = symbol == "^TNX"
        try:
            ticker = yf.Ticker(symbol)
            fi = ticker.fast_info
            if fi is None:
                return None

            def _pick(*keys: str) -> Optional[float]:
                for key in keys:
                    val = None
                    try:
                        val = getattr(fi, key)
                    except Exception:
                        val = None
                    if val is None:
                        try:
                            val = fi.get(key) if hasattr(fi, "get") else fi[key]
                        except Exception:
                            val = None
                    num = self._to_finite_float(val)
                    if num is not None:
                        return num
                return None

            price = _pick("last_price", "lastPrice", "regularMarketPrice")
            prev_close = _pick("previous_close", "previousClose", "regularMarketPreviousClose")
            day_high = _pick("day_high", "dayHigh", "regularMarketDayHigh")
            day_low = _pick("day_low", "dayLow", "regularMarketDayLow")

            if is_tnx:
                price = self._validate_tnx(price)
                prev_close = self._validate_tnx(prev_close)
                day_high = self._validate_tnx(day_high)
                day_low = self._validate_tnx(day_low)

            # NEVER read volume for ^ symbols; NEVER substitute 3M avg volume
            volume: Optional[float] = None
            if not is_caret:
                raw_vol = _pick("last_volume", "lastVolume", "volume")
                if raw_vol is not None and raw_vol > 0.0:
                    volume = raw_vol

            if price is None and prev_close is None and volume is None:
                return None
            return {
                "price": price,
                "prev_close": prev_close,
                "day_high": day_high,
                "day_low": day_low,
                "volume": volume,
            }
        except Exception as exc:
            self.logger.debug("fast_info overlay failed for %s: %s", symbol, exc)
            return None

    def fetch_market_pulse_data(self) -> Dict[str, Any]:
        """Fetch batched daily histories and parallel fast_info overlays with strict timeouts."""
        candles_by_symbol: Dict[str, List[Candle]] = {}
        live_quotes: Dict[str, Dict[str, Optional[float]]] = {}
        errors: List[str] = []

        pool = ThreadPoolExecutor(max_workers=12)
        batch_deadline = time.monotonic() + self.batch_timeout
        fi_deadline = time.monotonic() + self.fast_info_timeout
        try:
            long_fut = pool.submit(self._download_batch, LONG_HISTORY_SYMBOLS, "1y")
            short_fut = pool.submit(self._download_batch, SHORT_HISTORY_SYMBOLS, "5d")
            fi_futs = {
                sym: pool.submit(self._fetch_fast_info_one, sym)
                for sym in CORE_FAST_INFO_SYMBOLS
            }

            for label, fut in (("long_history", long_fut), ("short_history", short_fut)):
                try:
                    rem = max(0.05, batch_deadline - time.monotonic())
                    batch_data = fut.result(timeout=rem)
                    if isinstance(batch_data, dict):
                        candles_by_symbol.update(batch_data)
                except (FuturesTimeoutError, Exception) as exc:
                    errors.append(f"{label}: {exc}")
                    self.logger.warning("Market pulse %s batch failed/timed out: %s", label, exc)

            for sym, fut in fi_futs.items():
                try:
                    rem = max(0.01, fi_deadline - time.monotonic())
                    overlay = fut.result(timeout=rem)
                    if isinstance(overlay, dict):
                        live_quotes[sym] = overlay
                except (FuturesTimeoutError, Exception) as exc:
                    self.logger.debug("Market pulse fast_info timeout/error for %s: %s", sym, exc)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        return {
            "candles_by_symbol": candles_by_symbol,
            "live_quotes": live_quotes,
            "errors": errors,
        }
