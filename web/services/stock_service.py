"""
Stock Analysis Service
Business logic for stock analysis operations
"""

import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import timedelta
from typing import Dict, Any, Optional, List
from repositories.stock_repository import IStockRepository
from application.use_cases.run_stock_analysis import StockAnalysisUseCase
from core.analysis.market_pulse import assemble_market_pulse_report
from core.analysis.technical import analyze_technical, resolve_sector_etf, to_brief_dict
from core.models.market_pulse import MarketPulseReport
from core.models.price import PriceHistory as DomainPriceHistory
from src.agent_improved import build_horizon_summaries
from adapters.market_data.yahoo_finance_adapter import YahooFinanceAdapter
from adapters.market_data.yahoo_finance_screener_adapter import YahooFinanceScreenerAdapter
from adapters.market_data.yahoo_market_pulse_adapter import YahooMarketPulseAdapter
from adapters.news.finnhub_adapter import FinnhubNewsAdapter
from adapters.sentiment.finbert_adapter import FinbertSentimentAdapter
from adapters.company_lookup.yahoo_company_lookup_adapter import YahooCompanyLookupAdapter
from models import StockAnalysis, CompanyMatch
from services.formatting_service import FormattingService
from core.models.market import MarketOverview
from utils.cache import market_pulse_cache, ohlcv_cache


# Recommendation engine rating -> horizon badge label
_HORIZON_LABELS = {'buy': 'BUY', 'hold': 'HOLD', 'sell': 'SELL'}


class StockAnalysisService:
    def get_ownership_breakdown(self, ticker: str):
        """Get ownership breakdown for a ticker."""
        return self.repository.get_ownership_breakdown(ticker)

    def get_insider_transactions(self, ticker: str):
        """Get insider transactions for a ticker."""
        return self.repository.get_insider_transactions(ticker)

    def get_peer_comparison(self, ticker: str):
        """Get peer comparison for a ticker."""
        return self.repository.get_peer_comparison(ticker)

    def get_dividend_history(self, ticker: str):
        """Get dividend history for a ticker."""
        return self.repository.get_dividend_history(ticker)

    def __init__(self, repository: IStockRepository):
        self.repository = repository
        # Instantiate adapters for unified use-case (temporary duplication until full migration)
        market = getattr(repository, 'market_data', YahooFinanceAdapter())
        news = getattr(repository, 'news_adapter', FinnhubNewsAdapter())
        company_lookup = getattr(repository, 'company_lookup', YahooCompanyLookupAdapter())
        sentiment = FinbertSentimentAdapter()
        self.screener = YahooFinanceScreenerAdapter()  # Market screener adapter
        self.market_pulse_adapter = YahooMarketPulseAdapter()
        self.use_case = StockAnalysisUseCase(
            market_data=market,
            news_adapter=news,
            sentiment_adapter=sentiment,
            company_lookup=company_lookup,
            repository=self.repository,
        )
    
    def find_ticker(self, query: str) -> Optional[CompanyMatch]:
        """
        Find ticker from query - tries ticker validation first, then company search
        
        Args:
            query: User's search query (could be ticker or company name)
            
        Returns:
            CompanyMatch if found, None otherwise
        """
        print(f"[DEBUG] find_ticker called with: '{query}'")
        
        # Try to extract and validate ticker tokens
        ticker_match = self._try_ticker_tokens(query)
        if ticker_match:
            print(f"[DEBUG] Ticker match found: {ticker_match}")
            return ticker_match
        
        # Fall back to company search
        print(f"[DEBUG] No ticker match, falling back to company search")
        company_match = self._search_company(query)
        print(f"[DEBUG] Company search result: {company_match}")
        return company_match
    
    def _try_ticker_tokens(self, query: str) -> Optional[CompanyMatch]:
        """Try to find valid ticker in query string"""
        try:
            def _is_valid_quote(raw_quote: Dict[str, Any]) -> bool:
                """Determine if a wrapped quote response is genuinely valid."""
                if not isinstance(raw_quote, dict):
                    return False
                data = raw_quote.get('data')  # yahoo_agent.handle wraps result in {'status':'ok','data':{}}
                if not isinstance(data, dict):
                    return False
                # Reject if explicit error field inside data
                if data.get('error'):
                    return False
                # Require a non-null price (regularMarketPrice/currentPrice mapping)
                price = data.get('price')
                if price is None:
                    return False
                # Basic symbol sanity (1-5 uppercase letters/numbers or caret index)
                symbol = data.get('symbol') or ''
                if symbol.startswith('^'):
                    return True
                if 1 <= len(symbol) <= 5 and symbol.upper() == symbol:
                    return True
                return False

            # First check if the entire query looks like a ticker
            original_query = query.strip()
            normalized_query = original_query.upper()
            
            # Only try as direct ticker if:
            # 1. Starts with ^ (index), OR
            # 2. Is 1-5 chars AND original query is already uppercase (likely typed as ticker)
            # 3. Is 1-5 chars AND contains numbers/dots/hyphens (e.g., BRK.B, M1)
            is_ticker_like = (
                normalized_query.startswith('^') or 
                (len(normalized_query) <= 5 and original_query.isupper()) or
                (len(normalized_query) <= 5 and any(c in original_query for c in '.0123456789-'))
            )
            
            if is_ticker_like:
                # Try validating as a ticker
                quote_result = self.repository.get_quote(normalized_query)
                if _is_valid_quote(quote_result):
                    data = quote_result['data']
                    longname = data.get('name') or data.get('shortName') or data.get('longName') or data.get('symbol') or normalized_query
                    return CompanyMatch(
                        symbol=data.get('symbol', normalized_query),
                        long_name=longname,
                        short_name=data.get('shortName')
                    )
            
            # Common English words that happen to be valid tickers — never treat these as tickers
            # when they appear inside a sentence (multi-word query).
            _ENGLISH_STOPWORDS = {
                'A', 'I', 'IS', 'IT', 'IN', 'ON', 'AT', 'TO', 'DO', 'GO',
                'BE', 'BY', 'MY', 'AN', 'OR', 'OF', 'AS', 'SO', 'IF', 'NO',
                'UP', 'US', 'WE', 'HE', 'ME', 'AM', 'PM', 'VS', 'RE',
                'THE', 'FOR', 'AND', 'NOT', 'ARE', 'ALL', 'CAN', 'HAS',
                'ITS', 'WAS', 'HAD', 'DID', 'GET', 'GOT', 'BUY', 'NOW',
                'NEW', 'TOP', 'LOW', 'HOW', 'WHY', 'WHO', 'THIS', 'THAT',
                'GOOD', 'BEST', 'SELL', 'HOLD', 'TIME', 'WILL', 'BEEN',
            }

            # Extract candidate tokens (caret-prefixed or alphanumeric)
            candidates = re.findall(r"\b[\^A-Za-z0-9\.\-]{1,6}\b", query)
            
            for token in candidates:
                token = token.strip()
                if not token:
                    continue
                
                # Normalize to uppercase for validation
                if token.startswith('^'):
                    cand = token
                else:
                    if token.isalpha() or token.isalnum():
                        cand = token.upper()
                    else:
                        continue

                # Skip common English words — they are valid tickers but almost never intended
                if cand in _ENGLISH_STOPWORDS:
                    continue
                
                # Validate ticker
                quote_result = self.repository.get_quote(cand)
                if _is_valid_quote(quote_result):
                    data = quote_result['data']
                    longname = data.get('name') or data.get('shortName') or data.get('longName') or data.get('symbol') or cand
                    return CompanyMatch(
                        symbol=data.get('symbol', cand),
                        long_name=longname,
                        short_name=data.get('shortName')
                    )
        except Exception as e:
            print(f"Error in ticker validation: {e}")
        
        return None
    
    def _search_company(self, query: str) -> Optional[CompanyMatch]:
        """Search for company by name"""
        print(f"[DEBUG] Searching company for query: {query}")
        match = self.repository.search_company(query)
        print(f"[DEBUG] Company search returned: {match}")
        if not match:
            return None
        
        return CompanyMatch(
            symbol=match['symbol'],
            long_name=match.get('long_name'),
            short_name=match.get('short_name')
        )
    
    @staticmethod
    def _extract_company_description(
        profile: Optional[Dict[str, Any]] = None,
        quote: Optional[Dict[str, Any]] = None,
        recommendations: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Build a concise one-line company description from already-fetched profile/quote data."""
        sources: List[Dict[str, Any]] = []
        if isinstance(profile, dict):
            sources.append(profile)
        if isinstance(quote, dict):
            qdata = quote.get('data')
            if isinstance(qdata, dict):
                sources.append(qdata)
            sources.append(quote)
        if isinstance(recommendations, dict):
            rec_profile = recommendations.get('company_profile')
            if isinstance(rec_profile, dict):
                sources.append(rec_profile)
            fund = recommendations.get('fundamental')
            if isinstance(fund, dict):
                sources.append(fund)

        business_summary = None
        industry = None
        sector = None
        for src in sources:
            if not business_summary:
                business_summary = (
                    src.get('business_summary')
                    or src.get('longBusinessSummary')
                    or src.get('description')
                )
            if not industry:
                industry = src.get('industry')
            if not sector:
                sector = src.get('sector')

        display_desc, _ = FormattingService.build_company_description(
            business_summary=business_summary,
            industry=industry,
            sector=sector,
        )
        return display_desc

    def get_analysis(self, ticker: str, company_name: str) -> StockAnalysis:
        """Get complete stock analysis (now leveraging unified use-case)."""
        unified = self.use_case.run(ticker)
        # Fallback if error
        if unified.get('error'):
            quote = self.repository.get_quote(ticker)
            recommendations = self.repository.get_recommendations(ticker)
            news = self.repository.get_news(ticker)
            price_history = self._get_default_chart_price_history(ticker)
            company_description = self._extract_company_description(
                quote=quote,
                recommendations=recommendations,
            )
            return StockAnalysis(
                ticker=ticker,
                company_name=company_name,
                quote=quote,
                recommendations=recommendations,
                news=news,
                price_history=price_history,
                company_description=company_description,
            )
        # Preserve original shape but embed unified recommendation report under recommendations['unified']
        quote = unified.get('quote') or self.repository.get_quote(ticker)
        profile = unified.get('company_profile') or {}
        if not isinstance(profile, dict):
            profile = {}
        legacy = unified.get('legacy_components', {})
        rec_report = unified.get('recommendation_report')
        # ------------------------------------------------------------------
        # Restore legacy horizon keys (short_term, medium_term, long_term)
        # for formatting layer which still expects them. If the legacy
        # agent output already provided them, reuse directly. Otherwise,
        # derive them from unified_report horizons + legacy component
        # summaries to avoid "N/A" display regression.
        # ------------------------------------------------------------------
        short_term = legacy.get('short_term')
        medium_term = legacy.get('medium_term')
        long_term = legacy.get('long_term')

        try:
            if not (short_term and medium_term and long_term) and isinstance(rec_report, dict):
                horizons = rec_report.get('horizons', {})
                fundamental = legacy.get('fundamental', {})
                technical = legacy.get('technical', {})
                sentiment = legacy.get('sentiment', {})

                # Confidence weighting mirroring original agent logic
                f_conf = fundamental.get('confidence', 0) or 0
                t_conf = technical.get('confidence', 0) or 0
                s_conf = sentiment.get('confidence', 0) or 0

                # Build summaries with prefixed segments so formatting_service can split them
                summaries = build_horizon_summaries(fundamental, technical, sentiment)
                horizon_tech_summaries = (
                    technical.get('horizon_summaries')
                    if isinstance(technical, dict) and isinstance(technical.get('horizon_summaries'), dict)
                    else {}
                )

                def _apply_horizon_tech(summary_text: str, key: str, label: str) -> str:
                    if label == 'N/A':
                        return summary_text
                    h_tech = horizon_tech_summaries.get(key)
                    if not h_tech:
                        return summary_text
                    segments = [seg.strip() for seg in (summary_text or '').split('|') if seg.strip()]
                    replaced = False
                    out_segments: List[str] = []
                    for seg in segments:
                        if re.match(r'^technical\s*:', seg, flags=re.IGNORECASE):
                            out_segments.append(f"Technical: {h_tech}")
                            replaced = True
                        else:
                            out_segments.append(seg)
                    if not replaced:
                        out_segments.append(f"Technical: {h_tech}")
                    return ' | '.join(out_segments)

                def _term(key: str, confidence: float) -> Dict[str, Any]:
                    h = horizons[key]
                    label = _HORIZON_LABELS.get((h.get('rating') or '').lower(), 'N/A')
                    return {
                        'label': label,
                        'summary': _apply_horizon_tech(summaries[key], key, label),
                        'score': h.get('score'),
                        'confidence': 0 if label == 'N/A' else round(confidence, 1),
                    }

                if horizons.get('short'):
                    short_term = _term('short', t_conf * 0.8 + s_conf * 0.2)
                if horizons.get('medium'):
                    medium_term = _term('medium', f_conf * 0.55 + t_conf * 0.35 + s_conf * 0.10)
                if horizons.get('long'):
                    long_term = _term('long', f_conf * 0.8 + t_conf * 0.2)
        except Exception as e:
            print(f"[WARN] Failed to derive legacy horizons from unified report: {e}")

        technical_comp = legacy.get('technical')
        technical_report = unified.get('technical_report')
        technical_brief = unified.get('technical_brief')
        if isinstance(technical_comp, dict):
            if technical_report is None:
                technical_report = technical_comp.get('technical_report')
            if technical_brief is None:
                technical_brief = technical_comp.get('technical_brief')
            if technical_report is not None and 'technical_report' not in technical_comp:
                technical_comp['technical_report'] = technical_report
            if technical_brief is not None and 'technical_brief' not in technical_comp:
                technical_comp['technical_brief'] = technical_brief

        # Assemble recommendations dict: keep legacy pieces + new report
        recommendations = {
            'fundamental': legacy.get('fundamental'),
            'technical': technical_comp,
            'sentiment': legacy.get('sentiment'),
            'unified_report': rec_report,
            'technical_report': technical_report,
            'technical_brief': technical_brief,
            # Restored horizon keys for UI consumption
            'short_term': short_term,
            'medium_term': medium_term,
            'long_term': long_term,
            'company_profile': profile,
        }
        news = self.repository.get_news(ticker)
        price_history = self._get_default_chart_price_history(ticker)
        # Fetch additional data for enhanced card sections
        ownership = unified.get('ownership') or self.repository.get_ownership_breakdown(ticker)
        insiders = unified.get('insiders') or self.repository.get_insider_transactions(ticker)
        dividends = unified.get('dividends') or self.repository.get_dividend_history(ticker)
        peers = unified.get('peers') or self.repository.get_peer_comparison(ticker)
        company_description = self._extract_company_description(
            profile=profile,
            quote=quote,
            recommendations=recommendations,
        )

        return StockAnalysis(
            ticker=ticker,
            company_name=company_name,
            quote=quote,
            recommendations=recommendations,
            news=news,
            price_history=price_history,
            ownership=ownership,
            insiders=insiders,
            dividends=dividends,
            peers=peers,
            company_description=company_description,
            technical_report=technical_report,
        )

    def _get_default_chart_price_history(self, ticker: str) -> Dict[str, Any]:
        """Fetch default 1D chart history (with volumes), falling back to 1M if 1D is unavailable."""
        try:
            intraday = self.repository.get_price_history(ticker, period='1d')
        except Exception:
            intraday = None
        if isinstance(intraday, dict) and intraday.get('dates') and intraday.get('prices'):
            return {**intraday, 'period': '1d'}

        fallback = self._slice_cached_1mo_price_history(ticker)
        if not (isinstance(fallback, dict) and fallback.get('dates') and fallback.get('prices')):
            try:
                fallback = self.repository.get_price_history(ticker, period='1mo')
            except Exception:
                fallback = {}
        if isinstance(fallback, dict) and fallback.get('dates') and fallback.get('prices'):
            return {**fallback, 'period': '1mo'}
        return {'dates': [], 'prices': [], 'volumes': [], 'period': '1d'}

    @staticmethod
    def _slice_cached_1mo_price_history(ticker: str) -> Optional[Dict[str, Any]]:
        """Slice ~1mo daily chart points (with volumes) from cached 2y OHLCV candles if present."""
        symbol = (ticker or '').strip().upper()
        if not symbol:
            return None
        cached = ohlcv_cache.get(f"ohlcv:{symbol}:2y")
        if not isinstance(cached, DomainPriceHistory) or not cached.candles:
            return None
        valid_bars = []
        for candle in cached.candles:
            try:
                close = float(candle.close)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(close):
                continue
            raw_vol = getattr(candle, 'volume', None)
            vol_val = None
            if raw_vol is not None:
                try:
                    numeric_vol = float(raw_vol)
                    if math.isfinite(numeric_vol) and numeric_vol >= 0:
                        vol_val = int(round(numeric_vol))
                except (TypeError, ValueError):
                    vol_val = None
            valid_bars.append((candle.timestamp, round(close, 2), vol_val))
        if len(valid_bars) < 2:
            return None
        valid_bars.sort(key=lambda item: item[0].date())
        cutoff = valid_bars[-1][0].date() - timedelta(days=31)
        window = [(ts, price, vol) for ts, price, vol in valid_bars if ts.date() >= cutoff]
        if len(window) < 2:
            window = valid_bars[-22:]
        return {
            'period': '1mo',
            'dates': [ts.strftime('%Y-%m-%d') for ts, _, _ in window],
            'prices': [price for _, price, _ in window],
            'volumes': [vol for _, _, vol in window],
        }

    def get_technical_setup(
        self, ticker: str, *, sector: Optional[str] = None
    ) -> Dict[str, Any]:
        """Fast, cached daily technical setup without FinBERT or fundamental fetches."""
        symbol = (ticker or '').strip().upper()
        if not symbol:
            return {
                'ticker': '',
                'error': 'Ticker is required',
                'technical_report': None,
                'technical_brief': None,
            }

        def _fetch_target() -> List[Any]:
            if hasattr(self.repository, 'get_daily_candles'):
                hist = self.repository.get_daily_candles(symbol, period='2y')
            else:
                market = getattr(self.repository, 'market_data', None)
                hist = market.get_price_history(symbol, period='2y') if market else None
            candles = getattr(hist, 'candles', None)
            return list(candles) if isinstance(candles, (list, tuple)) else []

        def _fetch_bench(bench_sym: str) -> List[Any]:
            if hasattr(self.repository, 'get_benchmark_candles'):
                hist = self.repository.get_benchmark_candles(bench_sym, period='2y')
            else:
                market = getattr(self.repository, 'market_data', None)
                hist = market.get_price_history(bench_sym, period='2y') if market else None
            candles = getattr(hist, 'candles', None)
            return list(candles) if isinstance(candles, (list, tuple)) else []

        try:
            target_candles = _fetch_target()
            sector_etf = resolve_sector_etf(sector)
            spy_candles: List[Any] = []
            sector_candles: List[Any] = []
            vix_candles: List[Any] = []

            if len(target_candles) >= 50:
                futures: Dict[str, Any] = {}
                with ThreadPoolExecutor(max_workers=3) as pool:
                    if symbol != 'SPY':
                        futures['spy'] = pool.submit(_fetch_bench, 'SPY')
                    if sector_etf and sector_etf != symbol:
                        futures['sector'] = pool.submit(_fetch_bench, sector_etf)
                    if symbol != '^VIX':
                        futures['vix'] = pool.submit(_fetch_bench, '^VIX')
                    for key, fut in futures.items():
                        try:
                            val = fut.result(timeout=4.0)
                        except (FuturesTimeoutError, Exception):
                            val = []
                        if key == 'spy':
                            spy_candles = val
                        elif key == 'sector':
                            sector_candles = val
                        elif key == 'vix':
                            vix_candles = val

            report = analyze_technical(
                target_candles,
                symbol=symbol,
                spy_candles=spy_candles or None,
                sector_candles=sector_candles or None,
                vix_candles=vix_candles or None,
                sector=sector,
                sector_etf=sector_etf,
            )
            return {
                'ticker': symbol,
                'technical_report': report.to_dict(),
                'technical_brief': to_brief_dict(report),
            }
        except Exception as exc:
            return {
                'ticker': symbol,
                'error': str(exc),
                'technical_report': None,
                'technical_brief': None,
            }
    
    def get_earnings(self, ticker: str) -> Dict[str, Any]:
        """Get earnings data for ticker"""
        return self.repository.get_earnings(ticker)
    
    def get_stock_info(self, ticker: str) -> Dict[str, Any]:
        """Get comprehensive stock info"""
        info = self.repository.get_stock_info(ticker)
        if isinstance(info, dict):
            try:
                ownership = self.get_ownership_breakdown(ticker)
                if ownership:
                    info['ownership'] = ownership
            except Exception as e:
                print(f"[WARN] Failed to fetch ownership for info snapshot: {e}")
        return info
    
    def get_market_overview(self) -> MarketOverview:
        """
        Fetch market-wide overview (top movers, gainers, losers, most active, indices).
        
        Returns:
            MarketOverview with all sections (fails open with empty lists on errors)
        """
        try:
            overview = self.screener.get_market_overview()
            
            # If the screener fails silently and returns empty lists, trigger the fallback
            if not overview.indices and not overview.most_active:
                raise ValueError("Screener returned empty market overview")
                
            return overview
        except Exception as e:
            print(f"[WARN] Error fetching market overview: {e}")

            # Fallback: manually fetch major indices and popular stocks
            # using the more stable repository.get_quote() method
            fallback_indices = []
            fallback_active = []
            
            try:
                for symbol in ['^GSPC', '^DJI', '^IXIC']:
                    quote = self.repository.get_quote(symbol)
                    if isinstance(quote, dict) and quote.get('status') == 'ok' and quote.get('data'):
                        fallback_indices.append(quote['data'])
                        
                for symbol in ['AAPL', 'NVDA', 'TSLA', 'MSFT', 'AMZN']:
                    quote = self.repository.get_quote(symbol)
                    if isinstance(quote, dict) and quote.get('status') == 'ok' and quote.get('data'):
                        fallback_active.append(quote['data'])
            except Exception as fallback_e:
                print(f"[WARN] Fallback market fetch failed: {fallback_e}")

            # Fail open with empty lists — never fabricate static placeholder quotes
            return MarketOverview(
                movers=[],
                gainers=[],
                losers=[],
                most_active=fallback_active,
                indices=fallback_indices,
            )

    @staticmethod
    def _serialize_movers_overview(overview: Optional[MarketOverview]) -> Dict[str, List[Dict[str, Any]]]:
        """Convert MarketOverview top movers into lightweight JSON-friendly dicts."""
        if overview is None:
            return {}

        def _pack(items: Any) -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for item in (items or [])[:3]:
                if isinstance(item, dict):
                    sym = (item.get("symbol") or "").strip().upper()
                    price = item.get("price")
                    chg = item.get("change_percent")
                    vol = item.get("volume")
                    name = item.get("name") or sym
                else:
                    sym = (getattr(item, "symbol", "") or "").strip().upper()
                    price = getattr(item, "price", None)
                    chg = getattr(item, "change_percent", None)
                    vol = getattr(item, "volume", None)
                    name = getattr(item, "name", None) or sym
                if not sym:
                    continue
                out.append({
                    "symbol": sym,
                    "name": name,
                    "price": round(float(price), 2) if isinstance(price, (int, float)) and math.isfinite(price) else None,
                    "change_pct": round(float(chg), 2) if isinstance(chg, (int, float)) and math.isfinite(chg) else None,
                    "volume": round(float(vol), 0) if isinstance(vol, (int, float)) and math.isfinite(vol) else None,
                })
            return out

        return {
            "gainers": _pack(getattr(overview, "gainers", [])),
            "losers": _pack(getattr(overview, "losers", [])),
            "most_active": _pack(getattr(overview, "most_active", [])),
        }

    def get_market_pulse(self, force_refresh: bool = False) -> MarketPulseReport:
        """Fetch and synthesize a cached US broad-market pulse report.

        Warm cache hits return in < 5ms. Cold fetches execute market data,
        movers, and general headlines in parallel with strict timeouts (< 4s)
        and fail open per section. Unavailable results are never cached.
        """
        cache_key = "market_pulse:us"
        if not force_refresh:
            cached = market_pulse_cache.get(cache_key)
            if isinstance(cached, MarketPulseReport) and cached.available:
                return cached

        raw_pulse: Dict[str, Any] = {"candles_by_symbol": {}, "live_quotes": {}}
        movers_dict: Dict[str, List[Dict[str, Any]]] = {}
        headlines_list: List[Dict[str, str]] = []

        def _fetch_pulse() -> Dict[str, Any]:
            adapter = getattr(self, "market_pulse_adapter", None)
            if adapter is None:
                return {"candles_by_symbol": {}, "live_quotes": {}}
            return adapter.fetch_market_pulse_data()

        def _fetch_movers() -> Dict[str, List[Dict[str, Any]]]:
            screener = getattr(self, "screener", None)
            if screener is None or not hasattr(screener, "get_market_overview"):
                return {}
            overview = screener.get_market_overview()
            return self._serialize_movers_overview(overview)

        def _fetch_headlines() -> List[Dict[str, str]]:
            if hasattr(self.repository, "get_market_news"):
                return self.repository.get_market_news(limit=3) or []
            return []

        pool = ThreadPoolExecutor(max_workers=3)
        deadline = time.monotonic() + 3.8
        try:
            fut_pulse = pool.submit(_fetch_pulse)
            fut_movers = pool.submit(_fetch_movers)
            fut_news = pool.submit(_fetch_headlines)

            try:
                rem = max(0.05, min(3.5, deadline - time.monotonic()))
                res = fut_pulse.result(timeout=rem)
                if isinstance(res, dict):
                    raw_pulse = res
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse core fetch failed/timed out: {exc}")

            try:
                rem = max(0.05, min(2.0, deadline - time.monotonic()))
                res_movers = fut_movers.result(timeout=rem)
                if isinstance(res_movers, dict):
                    movers_dict = res_movers
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse movers fetch failed/timed out: {exc}")

            try:
                rem = max(0.05, min(2.0, deadline - time.monotonic()))
                res_news = fut_news.result(timeout=rem)
                if isinstance(res_news, list):
                    headlines_list = res_news
            except (FuturesTimeoutError, Exception) as exc:
                print(f"[WARN] Market pulse headlines fetch failed/timed out: {exc}")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        report = assemble_market_pulse_report(
            candles_by_symbol=raw_pulse.get("candles_by_symbol") or {},
            live_quotes=raw_pulse.get("live_quotes") or {},
            movers=movers_dict,
            headlines=headlines_list,
        )

        if report.available:
            ttl = 90 if (report.session and report.session.is_open) else 120
            market_pulse_cache.set(cache_key, report, ttl=ttl)

        return report
