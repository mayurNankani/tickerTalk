"""
Stock Analysis Service
Business logic for stock analysis operations
"""

from repositories.stock_repository import IStockRepository
from application.use_cases.run_stock_analysis import StockAnalysisUseCase
from adapters.market_data.yahoo_finance_adapter import YahooFinanceAdapter
from adapters.market_data.yahoo_finance_screener_adapter import YahooFinanceScreenerAdapter
from adapters.market_data.yahoo_market_pulse_adapter import YahooMarketPulseAdapter
from adapters.news.finnhub_adapter import FinnhubNewsAdapter
from adapters.sentiment.finbert_adapter import FinbertSentimentAdapter
from adapters.company_lookup.yahoo_company_lookup_adapter import YahooCompanyLookupAdapter
from utils.cache import market_pulse_cache, ohlcv_cache

from .stock.analysis_hydrator import AnalysisHydratorMixin, _HORIZON_LABELS
from .stock.market_data import MarketDataMixin
from .stock.ticker_resolver import TickerResolverMixin

__all__ = [
    "StockAnalysisService",
    "_HORIZON_LABELS",
    "market_pulse_cache",
    "ohlcv_cache",
]


class StockAnalysisService(
    TickerResolverMixin,
    AnalysisHydratorMixin,
    MarketDataMixin,
):
    def __init__(self, repository: IStockRepository):
        self.repository = repository
        # Instantiate adapters for unified use-case (temporary duplication until full migration)
        market = getattr(repository, "market_data", YahooFinanceAdapter())
        news = getattr(repository, "news_adapter", FinnhubNewsAdapter())
        company_lookup = getattr(repository, "company_lookup", YahooCompanyLookupAdapter())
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
