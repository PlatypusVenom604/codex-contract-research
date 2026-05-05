"""Finnhub financial data agent (optional — requires API key)."""
from __future__ import annotations

import os
from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

FINNHUB_BASE = "https://finnhub.io/api/v1"


class FinnhubAgent(BaseAgent):
    """Fetches real-time financial data from Finnhub.

    Finnhub provides earnings estimates, insider transactions,
    SEC filings metadata, and company profiles.

    Requires FINNHUB_API_KEY environment variable.

    Args:
        api_key: Finnhub API key. Falls back to FINNHUB_API_KEY env var.
    """

    def __init__(self, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(name="FinnhubAgent", **kwargs)
        self.api_key = api_key or os.getenv("FINNHUB_API_KEY", "")

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=FINNHUB_BASE,
            timeout=15.0,
            headers={"X-Finnhub-Token": self.api_key},
        )

    async def get_company_profile(self, ticker: str) -> dict[str, Any]:
        """Fetch company profile from Finnhub.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Company profile dict or empty dict.
        """
        if not self.api_key:
            logger.debug("FinnhubAgent: no API key configured")
            return {}

        try:
            async with self._make_client() as client:
                resp = await client.get("/stock/profile2", params={"symbol": ticker})
                if resp.status_code == 200:
                    return resp.json()
                elif resp.status_code == 401:
                    logger.warning("FinnhubAgent: invalid or missing API key")
                    return {}
                else:
                    logger.warning(f"Finnhub returned {resp.status_code} for {ticker}")
                    return {}
        except Exception as exc:
            logger.error(f"Finnhub profile error for {ticker}: {exc}")
            return {}

    async def get_basic_financials(self, ticker: str) -> dict[str, Any]:
        """Fetch basic financial metrics from Finnhub.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Metrics dict or empty dict.
        """
        if not self.api_key:
            return {}

        try:
            async with self._make_client() as client:
                resp = await client.get(
                    "/stock/metric",
                    params={"symbol": ticker, "metric": "all"},
                )
                if resp.status_code == 200:
                    return resp.json().get("metric", {})
                return {}
        except Exception as exc:
            logger.error(f"Finnhub metrics error for {ticker}: {exc}")
            return {}

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich financials with Finnhub data.

        Args:
            context: Pipeline context.

        Returns:
            Context with 'finnhub_data' key populated.
        """
        if not self.api_key:
            logger.info("FinnhubAgent: skipped (no API key)")
            context["finnhub_data"] = {}
            return context

        entities = context.get("entities", [])
        tickers = [e["ticker"] for e in entities if e.get("is_public") and e.get("ticker")]

        finnhub_data: dict[str, Any] = {}
        for ticker in tickers:
            profile = await self.get_company_profile(ticker)
            metrics = await self.get_basic_financials(ticker)
            if profile or metrics:
                finnhub_data[ticker] = {**profile, "finnhub_metrics": metrics}

        logger.info(f"FinnhubAgent: fetched data for {len(finnhub_data)} tickers")
        context["finnhub_data"] = finnhub_data
        return context

    async def health_check(self) -> dict[str, Any]:
        """Check Finnhub API availability."""
        if not self.api_key:
            return {"healthy": True, "agent": self.name, "note": "no API key — skipped"}
        try:
            async with self._make_client() as client:
                resp = await client.get("/stock/profile2", params={"symbol": "AAPL"})
                return {"healthy": resp.status_code == 200, "agent": self.name}
        except Exception as exc:
            return {"healthy": False, "agent": self.name, "error": str(exc)}
