"""Yahoo Finance financial data agent using yfinance."""
from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

try:
    import yfinance as yf
    YFINANCE_AVAILABLE = True
except ImportError:
    YFINANCE_AVAILABLE = False
    logger.warning("yfinance not installed; Yahoo Finance agent disabled")


class YahooFinanceAgent(BaseAgent):
    """Fetches financial data for public companies via yfinance.

    Retrieves market cap, revenue, net income, sector, industry,
    employee count, P/E ratio, and current price.

    Args:
        cache_ttl_hours: How long to cache results (not yet implemented).
    """

    def __init__(self, cache_ttl_hours: int = 4, **kwargs: Any) -> None:
        super().__init__(name="YahooFinanceAgent", **kwargs)
        self.cache_ttl_hours = cache_ttl_hours

    async def fetch_financials(self, ticker: str) -> dict[str, Any]:
        """Fetch financial summary for a ticker symbol.

        Args:
            ticker: Stock ticker (e.g., 'LMT', 'RTX', 'NOC').

        Returns:
            Dict with financial fields; empty dict on failure.
        """
        if not YFINANCE_AVAILABLE:
            return {}

        def _fetch() -> dict[str, Any]:
            try:
                t = yf.Ticker(ticker)
                info = t.info
                if not info or info.get("regularMarketPrice") is None and info.get("currentPrice") is None:
                    logger.warning(f"YahooFinance: no data for {ticker}")
                    return {}

                return {
                    "ticker": ticker,
                    "market_cap": info.get("marketCap"),
                    "revenue": info.get("totalRevenue"),
                    "net_income": info.get("netIncomeToCommon"),
                    "total_assets": info.get("totalAssets"),
                    "sector": info.get("sector"),
                    "industry": info.get("industry"),
                    "employees": info.get("fullTimeEmployees"),
                    "pe_ratio": info.get("trailingPE"),
                    "forward_pe": info.get("forwardPE"),
                    "price": info.get("currentPrice") or info.get("regularMarketPrice"),
                    "beta": info.get("beta"),
                    "52w_high": info.get("fiftyTwoWeekHigh"),
                    "52w_low": info.get("fiftyTwoWeekLow"),
                    "dividend_yield": info.get("dividendYield"),
                    "short_name": info.get("shortName"),
                    "long_name": info.get("longName"),
                    "exchange": info.get("exchange"),
                    "currency": info.get("currency", "USD"),
                }
            except Exception as exc:
                logger.error(f"YahooFinance fetch error for {ticker}: {exc}")
                return {}

        # Run blocking yfinance call in thread pool
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _fetch)

    async def fetch_multiple(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch financials for multiple tickers concurrently.

        Args:
            tickers: List of ticker symbols.

        Returns:
            Dict mapping ticker -> financial data.
        """
        tasks = [self.fetch_financials(t) for t in tickers]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        output: dict[str, dict[str, Any]] = {}
        for ticker, result in zip(tickers, results):
            if isinstance(result, Exception):
                logger.error(f"Error fetching {ticker}: {result}")
                output[ticker] = {}
            elif result:
                output[ticker] = result

        return output

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Fetch financials for all resolved public entities.

        Args:
            context: Pipeline context with 'entities' containing ticker info.

        Returns:
            Context with 'financials' key populated.
        """
        entities = context.get("entities", [])

        # Collect unique tickers from resolved entities (deduplicate)
        tickers = sorted({
            e["ticker"]
            for e in entities
            if e.get("is_public") and e.get("ticker")
        })

        if not tickers:
            logger.info("YahooFinanceAgent: no public tickers to fetch")
            context["financials"] = {}
            return context

        logger.info(f"YahooFinanceAgent: fetching data for {len(tickers)} unique tickers: {tickers}")
        financials = await self.fetch_multiple(tickers)

        self.metrics.total_api_calls += len(tickers)
        self.metrics.records_processed += len(financials)

        context["financials"] = financials
        return context

    async def health_check(self) -> dict[str, Any]:
        """Verify yfinance works with a known ticker."""
        if not YFINANCE_AVAILABLE:
            return {"healthy": False, "agent": self.name, "error": "yfinance not installed"}
        data = await self.fetch_financials("AAPL")
        healthy = bool(data.get("price"))
        return {"healthy": healthy, "agent": self.name, "test_ticker": "AAPL"}
