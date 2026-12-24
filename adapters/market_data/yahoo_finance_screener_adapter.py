"""Yahoo Finance market screener adapter implementation."""
from __future__ import annotations
from typing import List
from datetime import datetime
import logging
import math
import yfinance as yf
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from core.models.market import MarketListItem, MarketOverview
from .screener_interface import MarketScreenerAdapter


logger = logging.getLogger(__name__)


class YahooFinanceScreenerAdapter(MarketScreenerAdapter):
    """Concrete adapter using yfinance for market screener data."""

    SCREENER_COUNT = 15

    # Fallback liquid universe used when Yahoo Finance screener APIs fail or return empty sections.
    UNIVERSE_SYMBOLS = [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "BRK-B", "AVGO", "TSM",
        "SPY", "QQQ", "AMD", "JPM", "NFLX",
    ]

    TOP_MARKET_CAP_SYMBOLS = [
        "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "BRK-B", "AVGO", "TSM",
    ]

    def __init__(self):
        self.logger = logger
        self.request_timeout = 20  # seconds per request

    @staticmethod
    def _to_float(value: object) -> float | None:
        """Convert int/float/numeric string or Yahoo {'raw': ...} dict to a finite float."""
        if isinstance(value, dict):
            value = value.get("raw")
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            num = float(value)
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                num = float(text)
            except ValueError:
                return None
        else:
            return None
        return num if math.isfinite(num) else None

    def _parse_screener_quote(self, quote: object) -> MarketListItem | None:
        """Normalize one raw Yahoo Finance screener quote into a MarketListItem."""
        if not isinstance(quote, dict):
            return None
        symbol = str(quote.get("symbol") or "").strip().upper()
        if not symbol:
            return None

        price = self._to_float(quote.get("regularMarketPrice"))
        if price is None:
            price = self._to_float(quote.get("price"))
        if price is None or price <= 0:
            return None

        name = ""
        for key in ("shortName", "longName", "displayName", "name"):
            candidate = quote.get(key)
            if isinstance(candidate, str) and candidate.strip():
                name = candidate.strip()
                break
        if not name:
            name = symbol

        currency = str(quote.get("currency") or "USD").strip() or "USD"
        prev_close = self._to_float(quote.get("regularMarketPreviousClose"))

        change_percent = self._to_float(quote.get("regularMarketChangePercent"))
        if change_percent is None:
            if prev_close is not None and prev_close > 0:
                change_percent = ((price - prev_close) / prev_close) * 100.0
            else:
                change_percent = 0.0

        change_absolute = self._to_float(quote.get("regularMarketChange"))
        if change_absolute is None and prev_close is not None and prev_close > 0:
            change_absolute = price - prev_close

        volume = self._to_float(quote.get("regularMarketVolume"))
        if volume is None:
            volume = self._to_float(quote.get("volume"))

        market_cap = self._to_float(quote.get("marketCap"))
        week_52_high = self._to_float(quote.get("fiftyTwoWeekHigh"))
        week_52_low = self._to_float(quote.get("fiftyTwoWeekLow"))

        return MarketListItem(
            symbol=symbol,
            name=name,
            price=price,
            currency=currency,
            change_percent=change_percent,
            change_absolute=change_absolute,
            market_cap=market_cap,
            volume=volume,
            week_52_high=week_52_high,
            week_52_low=week_52_low,
        )

    def _fetch_screener(self, screener_id: str) -> List[MarketListItem]:
        """Fetch and normalize a predefined Yahoo Finance market screener."""
        result = yf.screen(screener_id, count=self.SCREENER_COUNT)
        if not isinstance(result, dict):
            return []
        quotes = result.get("quotes", [])
        if not isinstance(quotes, list):
            return []
        items: List[MarketListItem] = []
        for quote in quotes:
            item = self._parse_screener_quote(quote)
            if item is not None:
                items.append(item)
        return items

    def get_market_overview(self) -> MarketOverview:
        """
        Fetch comprehensive market overview using yfinance screeners.
        Uses parallel execution with timeouts to prevent hanging and falls back
        lazily to the liquid universe for any empty sections.

        Returns:
            MarketOverview with all five sections (fails open on individual failures).
        """
        try:
            with ThreadPoolExecutor(max_workers=4) as executor:
                futures = {
                    'gainers': executor.submit(self._fetch_screener, 'day_gainers'),
                    'losers': executor.submit(self._fetch_screener, 'day_losers'),
                    'most_active': executor.submit(self._fetch_screener, 'most_actives'),
                    'indices': executor.submit(self._get_indices),
                }

                raw_results = {}
                for key, future in futures.items():
                    try:
                        raw_results[key] = future.result(timeout=self.request_timeout)
                    except (FuturesTimeoutError, Exception) as e:
                        self.logger.warning(f"Timeout/error fetching {key}: {e}")
                        raw_results[key] = []

            raw_gainers = raw_results.get('gainers', [])
            raw_losers = raw_results.get('losers', [])
            raw_active = raw_results.get('most_active', [])
            indices = raw_results.get('indices', [])

            gainers = sorted(
                (x for x in raw_gainers if x.change_percent > 0),
                key=lambda x: x.change_percent,
                reverse=True,
            )[:5]
            losers = sorted(
                (x for x in raw_losers if x.change_percent < 0),
                key=lambda x: x.change_percent,
            )[:5]
            most_active = sorted(
                raw_active,
                key=lambda x: x.volume or 0,
                reverse=True,
            )[:5]

            seen_symbols: set[str] = set()
            combined_movers: List[MarketListItem] = []
            for item in (*raw_gainers, *raw_losers, *raw_active):
                if item.symbol not in seen_symbols:
                    seen_symbols.add(item.symbol)
                    combined_movers.append(item)
            movers = sorted(
                combined_movers,
                key=lambda x: abs(x.change_percent),
                reverse=True,
            )[:5]

            if not gainers or not losers or not most_active or not movers:
                try:
                    fallback_universe = self._fetch_snapshots(self.UNIVERSE_SYMBOLS)
                except Exception as e:
                    self.logger.warning(f"Error fetching fallback universe snapshots: {e}")
                    fallback_universe = []

                if not gainers:
                    gainers = sorted(
                        (x for x in fallback_universe if x.change_percent > 0),
                        key=lambda x: x.change_percent,
                        reverse=True,
                    )[:5]
                if not losers:
                    losers = sorted(
                        (x for x in fallback_universe if x.change_percent < 0),
                        key=lambda x: x.change_percent,
                    )[:5]
                if not most_active:
                    most_active = sorted(
                        fallback_universe,
                        key=lambda x: x.volume or 0,
                        reverse=True,
                    )[:5]
                if not movers:
                    movers = sorted(
                        fallback_universe,
                        key=lambda x: abs(x.change_percent),
                        reverse=True,
                    )[:5]

            return MarketOverview(
                movers=movers,
                gainers=gainers,
                losers=losers,
                most_active=most_active,
                indices=indices,
                timestamp=datetime.utcnow(),
            )
        except Exception as e:
            self.logger.error(f"Error fetching market overview: {e}")
            # Return empty overview on catastrophic failure
            return MarketOverview(
                movers=[],
                gainers=[],
                losers=[],
                most_active=[],
                indices=[],
                timestamp=datetime.utcnow(),
            )
    
    def _fetch_snapshots(self, symbols: List[str]) -> List[MarketListItem]:
        """Fetch quote-like snapshot data for a list of symbols.

        First attempt: use `yfinance.Tickers` to batch-fetch lightweight info
        objects where available. This reduces HTTP overhead and is usually
        faster. If batching fails for any reason, fall back to the parallel
        per-symbol fetch implemented below.
        """
        items: List[MarketListItem] = []

        def _build_item_from_ticker(symbol: str, ticker) -> MarketListItem | None:
            try:
                price = None
                prev_close = None
                volume = None
                market_cap = None
                week_52_high = None
                week_52_low = None
                name = symbol

                try:
                    fi = getattr(ticker, 'fast_info', {}) or {}

                    def _first_available(*keys):
                        for key in keys:
                            try:
                                value = fi.get(key)
                            except Exception:
                                value = None
                            if value is not None:
                                return value
                        return None

                    price = _first_available('last_price', 'lastPrice', 'regularMarketPrice')
                    prev_close = _first_available('previous_close', 'previousClose', 'regularMarketPreviousClose')
                    volume = _first_available('last_volume', 'lastVolume', 'volume', 'three_month_average_volume', 'threeMonthAverageVolume')
                    market_cap = _first_available('market_cap', 'marketCap')
                    week_52_high = _first_available('year_high', 'yearHigh', 'fifty_two_week_high', 'fiftyTwoWeekHigh')
                    week_52_low = _first_available('year_low', 'yearLow', 'fifty_two_week_low', 'fiftyTwoWeekLow')
                except Exception:
                    pass

                try:
                    info = getattr(ticker, 'info', {}) or {}
                    name = (
                        info.get('shortName')
                        or info.get('longName')
                        or info.get('displayName')
                        or info.get('name')
                        or name
                    )
                except Exception:
                    pass

                if price is None:
                    try:
                        hist = getattr(ticker, 'history')(period="2d", interval="1d")
                        if hist is not None and not hist.empty:
                            last_close = hist['Close'].iloc[-1]
                            price = float(last_close) if last_close is not None else None
                            if len(hist) > 1:
                                prev = hist['Close'].iloc[-2]
                                prev_close = float(prev) if prev is not None else prev_close
                    except Exception:
                        pass

                if price is None:
                    return None

                change_pct = 0.0
                if prev_close:
                    change_pct = ((float(price) - float(prev_close)) / float(prev_close)) * 100

                return MarketListItem(
                    symbol=symbol,
                    name=name,
                    price=float(price),
                    currency="USD",
                    change_percent=float(change_pct),
                    change_absolute=(float(price) - float(prev_close)) if prev_close else None,
                    volume=float(volume) if volume is not None else None,
                    market_cap=float(market_cap) if market_cap is not None else None,
                    week_52_high=float(week_52_high) if week_52_high is not None else None,
                    week_52_low=float(week_52_low) if week_52_low is not None else None,
                )
            except Exception as e:
                self.logger.warning(f"Error building item for {symbol}: {e}")
                return None

        # Try batching via yfinance.Tickers
        try:
            # yfinance accepts space-separated tickers
            batch = yf.Tickers(' '.join(symbols))
            # `batch.tickers` is a dict-like of ticker objects on most versions
            batch_map = getattr(batch, 'tickers', None)
            for sym in symbols:
                try:
                    ticker_obj = None
                    if batch_map and sym in batch_map:
                        ticker_obj = batch_map[sym]
                    else:
                        # fallback to attribute access (some yfinance builds)
                        ticker_obj = getattr(batch, sym, None)
                    if ticker_obj is None:
                        ticker_obj = yf.Ticker(sym)
                    itm = _build_item_from_ticker(sym, ticker_obj)
                    if itm is not None:
                        items.append(itm)
                except Exception as e:
                    self.logger.warning(f"Batch fetch error for {sym}: {e}")
            # If batching produced any items, return them
            if items:
                return items
        except Exception as e:
            self.logger.info(f"Batching via yfinance.Tickers failed, falling back: {e}")

        # Fallback: parallel per-symbol fetch
        def _fetch_one(symbol: str) -> MarketListItem | None:
            try:
                ticker = yf.Ticker(symbol)

                price = None
                prev_close = None
                volume = None
                market_cap = None
                week_52_high = None
                week_52_low = None
                name = symbol

                try:
                    fi = ticker.fast_info

                    def _first_available(*keys):
                        for key in keys:
                            try:
                                value = fi.get(key)
                            except Exception:
                                value = None
                            if value is not None:
                                return value
                        return None

                    price = _first_available('last_price', 'lastPrice', 'regularMarketPrice')
                    prev_close = _first_available('previous_close', 'previousClose', 'regularMarketPreviousClose')
                    volume = _first_available('last_volume', 'lastVolume', 'volume', 'three_month_average_volume', 'threeMonthAverageVolume')
                    market_cap = _first_available('market_cap', 'marketCap')
                    week_52_high = _first_available('year_high', 'yearHigh', 'fifty_two_week_high', 'fiftyTwoWeekHigh')
                    week_52_low = _first_available('year_low', 'yearLow', 'fifty_two_week_low', 'fiftyTwoWeekLow')
                except Exception:
                    pass

                try:
                    info = ticker.info or {}
                    name = (
                        info.get('shortName')
                        or info.get('longName')
                        or info.get('displayName')
                        or info.get('name')
                        or name
                    )
                except Exception:
                    pass

                if price is None:
                    try:
                        hist = ticker.history(period="2d", interval="1d")
                        if hist is not None and not hist.empty:
                            last_close = hist['Close'].iloc[-1]
                            price = float(last_close) if last_close is not None else None
                            if len(hist) > 1:
                                prev = hist['Close'].iloc[-2]
                                prev_close = float(prev) if prev is not None else prev_close
                    except Exception:
                        pass

                if price is None:
                    return None

                change_pct = 0.0
                if prev_close:
                    change_pct = ((float(price) - float(prev_close)) / float(prev_close)) * 100

                return MarketListItem(
                    symbol=symbol,
                    name=name,
                    price=float(price),
                    currency="USD",
                    change_percent=float(change_pct),
                    change_absolute=(float(price) - float(prev_close)) if prev_close else None,
                    volume=float(volume) if volume is not None else None,
                    market_cap=float(market_cap) if market_cap is not None else None,
                    week_52_high=float(week_52_high) if week_52_high is not None else None,
                    week_52_low=float(week_52_low) if week_52_low is not None else None,
                )
            except Exception as e:
                self.logger.warning(f"Error fetching snapshot for {symbol}: {e}")
                return None

        per_symbol_timeout = min(8, max(2, int(self.request_timeout // 2)))
        with ThreadPoolExecutor(max_workers=min(8, len(symbols) or 1)) as executor:
            futures = {executor.submit(_fetch_one, s): s for s in symbols}
            for fut in futures:
                sym = futures[fut]
                try:
                    res = fut.result(timeout=per_symbol_timeout)
                    if res is not None:
                        items.append(res)
                except (FuturesTimeoutError, Exception) as e:
                    self.logger.warning(f"Timeout/error fetching snapshot for {sym}: {e}")
                    continue

        return items
    
    def _get_indices(self) -> List[MarketListItem]:
        """Fetch major market indices (faster than screeners)."""
        indices_symbols = ['^GSPC', '^IXIC', '^DJI', '^RUT']  # Reduced set for speed
        return self._fetch_snapshots(indices_symbols)

