"""Grants.gov data agent.

Provides supplementary grant award data from Grants.gov for recipients
that also receive federal grants in addition to contracts.
"""
from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

GRANTS_SEARCH_URL = "https://apply07.grants.gov/grantsws/rest/opportunities/search/"


class GrantsGovAgent(BaseAgent):
    """Fetches grant opportunities from Grants.gov.

    Uses the public REST search API — no authentication required.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="GrantsGovAgent", **kwargs)

    async def search_grants(
        self,
        keyword: str,
        rows: int = 25,
    ) -> list[dict[str, Any]]:
        """Search for grant opportunities by keyword.

        Args:
            keyword: Search term (company name, NAICS, etc.).
            rows: Max results to return.

        Returns:
            List of grant opportunity dicts.
        """
        payload = {
            "keyword": keyword,
            "oppStatuses": "forecasted|posted|closed|archived",
            "rows": rows,
            "startRecordNum": 0,
            "sortBy": "openDate|desc",
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(GRANTS_SEARCH_URL, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("oppHits", [])
                else:
                    logger.warning(f"Grants.gov search returned {resp.status_code}")
                    return []
        except Exception as exc:
            logger.error(f"Grants.gov search error: {exc}")
            return []

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Fetch grants for known recipients and add to context.

        Args:
            context: Pipeline context.

        Returns:
            Context with 'grants' key added.
        """
        recipients = context.get("recipients", [])
        all_grants: list[dict[str, Any]] = []

        for name in recipients[:5]:  # Limit to avoid over-querying
            grants = await self.search_grants(keyword=name, rows=10)
            for g in grants:
                g["searched_recipient"] = name
            all_grants.extend(grants)

        logger.info(f"GrantsGovAgent: found {len(all_grants)} grant opportunities")
        context["grants"] = all_grants
        return context

    async def health_check(self) -> dict[str, Any]:
        """Check Grants.gov API reachability."""
        try:
            payload = {"keyword": "defense", "rows": 1, "startRecordNum": 0}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(GRANTS_SEARCH_URL, json=payload)
                return {"healthy": resp.status_code == 200, "agent": self.name}
        except Exception as exc:
            return {"healthy": False, "agent": self.name, "error": str(exc)}
