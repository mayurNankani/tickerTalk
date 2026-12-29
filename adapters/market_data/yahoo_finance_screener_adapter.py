"""Yahoo Finance market screener adapter implementation."""
from __future__ import annotations
from typing import List
from datetime import datetime
import logging
import math
import time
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

    INDEX_NAMES = {
        "^GSPC": "S&P 500",
        "^IXIC": "NASDAQ Composite",
        "^DJI": "Dow Jones",
        "^RUT": "Russell 2000",
    }

    def __init__(self):
        self.logger = logger
        self.request_timeout = 10  # seconds per request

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
        result = None
        for attempt in range(2):
            try:
                result = yf.screen(screener_id, count=self.SCREENER_COUNT)
                break
            except Exception as exc:
                err_text = str(exc).lower()
                is_transient_tls = any(token in err_text for token in ("curl:", "tls", "ssl", "openssl"))
                if attempt == 0 and is_transient_tls:
                    self.logger.info(
                        "Transient TLS error fetching %s; retrying once: %s", screener_id, exc
                    )
                    time.sleep(0.2)
                    continue
                raise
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
            # Run sequentially on yfinance's shared curl_cffi session; concurrent threads
            # sharing one curl_cffi/BoringSSL handle cause curl (35)/(56) TLS stalls on macOS.
            raw_results: dict[str, List[MarketListItem]] = {}
            for key, fn in (
                ('gainers', lambda: self._fetch_screener('day_gainers')),
                ('losers', lambda: self._fetch_screener('day_losers')),
                ('most_active', lambda: self._fetch_screener('most_actives')),
                ('indices', self._get_indices),
            ):
                try:
                    raw_results[key] = fn()
                except Exception as e:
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
                name = self.INDEX_NAMES.get(symbol, symbol)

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
                    volume = self._to_float(_first_available('last_volume', 'lastVolume', 'volume'))
                    market_cap = _first_available('market_cap', 'marketCap')
                    week_52_high = _first_available('year_high', 'yearHigh', 'fifty_two_week_high', 'fiftyTwoWeekHigh')
                    week_52_low = _first_available('year_low', 'yearLow', 'fifty_two_week_low', 'fiftyTwoWeekLow')
                except Exception:
                    pass

                if symbol not in self.INDEX_NAMES:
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
                    volume = self._to_float(_first_available('last_volume', 'lastVolume', 'volume'))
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
        """Fetch major market indices via lightweight 5d chart history (avoids slow FastInfo/shares lookups)."""
        indices_symbols = ['^GSPC', '^IXIC', '^DJI', '^RUT']
        items: List[MarketListItem] = []

        def _fetch_index(symbol: str) -> MarketListItem | None:
            try:
                hist = yf.Ticker(symbol).history(period="5d", interval="1d")
                if hist is None or hist.empty or 'Close' not in hist:
                    return None
                closes = hist['Close'].dropna()
                if closes.empty:
                    return None
                price = float(closes.iloc[-1])
                if not math.isfinite(price) or price <= 0:
                    return None
                prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else None
                if prev_close is not None and (not math.isfinite(prev_close) or prev_close <= 0):
                    prev_close = None
                change_abs = (price - prev_close) if prev_close is not None else None
                change_pct = ((price - prev_close) / prev_close) * 100.0 if prev_close is not None else 0.0
                volume = None
                if 'Volume' in hist:
                    vols = hist['Volume'].dropna()
                    if not vols.empty:
                        v = float(vols.iloc[-1])
                        if math.isfinite(v) and v >= 0:
                            volume = v
                return MarketListItem(
                    symbol=symbol,
                    name=self.INDEX_NAMES.get(symbol, symbol),
                    price=price,
                    currency="USD",
                    change_percent=change_pct,
                    change_absolute=change_abs,
                    volume=volume,
                )
            except Exception as exc:
                self.logger.warning("Error fetching index %s: %s", symbol, exc)
                return None

        for sym in indices_symbols:
            item = _fetch_index(sym)
            if item is not None:
                items.append(item)

        return items

