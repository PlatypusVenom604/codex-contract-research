"""SEC EDGAR financial data agent.

Fetches 10-K and 10-Q filings from the SEC EDGAR full-text search and
company facts APIs. No authentication required, but SEC mandates a
descriptive User-Agent — set SEC_USER_AGENT in your environment.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

EDGAR_BASE = "https://data.sec.gov"
EDGAR_WWW = "https://www.sec.gov"  # company_tickers.json lives here, not data.sec.gov
EDGAR_SEARCH = "https://efts.sec.gov/LATEST/search-index"
EDGAR_COMPANY_FACTS = "https://data.sec.gov/api/xbrl/companyfacts"

_FALLBACK_UA = "codex-contract-research contact@example.com"


def _sec_headers() -> dict[str, str]:
    """Return SEC-compliant headers using SEC_USER_AGENT env var.

    The SEC requires a descriptive User-Agent containing a name and email.
    Requests without one are silently rate-limited or blocked.

    Returns:
        Headers dict with User-Agent and Accept fields.

    Raises:
        RuntimeError: If SEC_USER_AGENT is not set (warning only — falls back).
    """
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua:
        logger.warning(
            "SEC_USER_AGENT env var not set. SEC may rate-limit requests. "
            "Set it to: 'Your Name <email@domain.com> codex-contract-research'"
        )
        ua = _FALLBACK_UA
    return {"User-Agent": ua, "Accept": "application/json"}


class EDGARAgent(BaseAgent):
    """Fetches financial data from SEC EDGAR.

    Uses the public XBRL company facts API to get standardized
    financial data (revenues, net income, assets) for public companies.

    Requires SEC_USER_AGENT env var — see config/secrets.env.example.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="EDGARAgent", **kwargs)
        self._ticker_map: dict[str, str] | None = None  # cached CIK map

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=30.0,
            headers=_sec_headers(),
        )

    async def _load_ticker_map(self) -> dict[str, str]:
        """Fetch and cache the SEC company_tickers.json mapping (one fetch per run).

        Returns:
            Dict mapping uppercase ticker → zero-padded CIK string.
        """
        if self._ticker_map is not None:
            return self._ticker_map

        try:
            async with self._make_client() as client:
                resp = await client.get(f"{EDGAR_WWW}/files/company_tickers.json")
                if resp.status_code != 200:
                    logger.warning(f"EDGAR tickers.json returned {resp.status_code}")
                    self._ticker_map = {}
                    return self._ticker_map
                data = resp.json()
                self._ticker_map = {
                    entry["ticker"].upper(): str(entry["cik_str"]).zfill(10)
                    for entry in data.values()
                    if entry.get("ticker")
                }
                logger.info(f"EDGAR: loaded {len(self._ticker_map)} ticker→CIK mappings")
        except Exception as exc:
            logger.error(f"EDGAR ticker map fetch error: {exc}")
            self._ticker_map = {}
        return self._ticker_map

    async def get_cik_for_ticker(self, ticker: str) -> str | None:
        """Look up SEC CIK number for a ticker symbol.

        Args:
            ticker: Stock ticker.

        Returns:
            Zero-padded 10-digit CIK string, or None if not found.
        """
        ticker_map = await self._load_ticker_map()
        return ticker_map.get(ticker.upper())

    async def get_company_facts(self, cik: str) -> dict[str, Any]:
        """Fetch XBRL company facts for a CIK.

        Args:
            cik: Zero-padded 10-digit CIK.

        Returns:
            Raw company facts dict from EDGAR.
        """
        try:
            async with self._make_client() as client:
                resp = await client.get(f"{EDGAR_COMPANY_FACTS}/CIK{cik}.json")
                if resp.status_code == 200:
                    return resp.json()
                else:
                    logger.warning(f"EDGAR company facts returned {resp.status_code} for CIK {cik}")
                    return {}
        except Exception as exc:
            logger.error(f"EDGAR company facts error for CIK {cik}: {exc}")
            return {}

    def _extract_latest_value(
        self, facts: dict[str, Any], concept: str, unit: str = "USD"
    ) -> float | None:
        """Extract the most recent annual value for an XBRL concept.

        Args:
            facts: Raw company facts from EDGAR.
            concept: XBRL concept name (e.g., 'Revenues').
            unit: Unit type ('USD', 'shares', etc.).

        Returns:
            Most recent annual value, or None.
        """
        try:
            us_gaap = facts.get("facts", {}).get("us-gaap", {})
            concept_data = us_gaap.get(concept, {})
            units = concept_data.get("units", {}).get(unit, [])

            # Filter for annual filings (10-K form)
            annual = [
                u for u in units
                if u.get("form") in {"10-K", "10-K/A"} and u.get("val") is not None
            ]
            if not annual:
                return None

            # Sort by end date descending and return latest
            annual.sort(key=lambda x: x.get("end", ""), reverse=True)
            return float(annual[0]["val"])
        except (KeyError, IndexError, TypeError):
            return None

    async def fetch_edgar_financials(self, ticker: str) -> dict[str, Any]:
        """Fetch key financial metrics from EDGAR for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            Dict with revenue, net_income, total_assets from 10-K filings.
        """
        cik = await self.get_cik_for_ticker(ticker)
        if not cik:
            logger.info(f"EDGAR: no CIK found for {ticker}")
            return {}

        facts = await self.get_company_facts(cik)
        if not facts:
            return {}

        # Try multiple XBRL concepts for revenue
        revenue = (
            self._extract_latest_value(facts, "RevenueFromContractWithCustomerExcludingAssessedTax")
            or self._extract_latest_value(facts, "Revenues")
            or self._extract_latest_value(facts, "SalesRevenueNet")
            or self._extract_latest_value(facts, "SalesRevenueGoodsNet")
        )

        net_income = (
            self._extract_latest_value(facts, "NetIncomeLoss")
            or self._extract_latest_value(facts, "ProfitLoss")
        )

        total_assets = self._extract_latest_value(facts, "Assets")

        result = {
            "ticker": ticker,
            "cik": cik,
            "edgar_revenue": revenue,
            "edgar_net_income": net_income,
            "edgar_total_assets": total_assets,
            "entity_name": facts.get("entityName"),
        }

        logger.info(
            f"EDGAR {ticker} (CIK {cik}): revenue={revenue:,.0f}" if revenue else
            f"EDGAR {ticker} (CIK {cik}): no revenue data"
        )
        return result

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich financials with EDGAR data.

        Args:
            context: Pipeline context with 'entities' and 'financials'.

        Returns:
            Context with 'edgar_data' populated and financials updated.
        """
        entities = context.get("entities", [])
        financials = context.get("financials", {})

        tickers = [
            e["ticker"]
            for e in entities
            if e.get("is_public") and e.get("ticker")
        ]

        edgar_results: dict[str, dict[str, Any]] = {}
        for ticker in tickers:
            data = await self.fetch_edgar_financials(ticker)
            if data:
                edgar_results[ticker] = data
                # Merge into existing financial data
                if ticker in financials:
                    financials[ticker].update({
                        "edgar_revenue": data.get("edgar_revenue"),
                        "edgar_net_income": data.get("edgar_net_income"),
                        "edgar_total_assets": data.get("edgar_total_assets"),
                        "cik": data.get("cik"),
                    })

        self.metrics.total_api_calls += len(tickers) * 2  # CIK lookup + facts
        self.metrics.records_processed += len(edgar_results)

        context["edgar_data"] = edgar_results
        context["financials"] = financials
        return context

    async def health_check(self) -> dict[str, Any]:
        """Check EDGAR API availability."""
        try:
            async with self._make_client() as client:
                resp = await client.get(f"{EDGAR_BASE}/files/company_tickers.json")
                return {
                    "healthy": resp.status_code == 200,
                    "agent": self.name,
                    "status_code": resp.status_code,
                }
        except Exception as exc:
            return {"healthy": False, "agent": self.name, "error": str(exc)}
