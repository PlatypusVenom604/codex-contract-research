"""SAM.gov entity data agent.

SAM.gov (System for Award Management) provides authoritative entity registration
data including UEI, CAGE codes, business types, and exclusion status.
Public search is available but rate-limited; API key unlocks higher throughput.
"""
from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

SAM_BASE = "https://api.sam.gov/entity-information/v3/entities"


class SAMGovAgent(BaseAgent):
    """Fetches entity registration data from SAM.gov.

    Without an API key, only public (non-sensitive) fields are returned.
    Set SAM_GOV_API_KEY in your environment for full access.

    Args:
        api_key: Optional SAM.gov API key for elevated access.
    """

    def __init__(self, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(name="SAMGovAgent", **kwargs)
        self.api_key = api_key

    async def lookup_uei(self, uei: str) -> dict[str, Any]:
        """Look up an entity by UEI.

        Args:
            uei: Unique Entity Identifier (12-character alphanumeric).

        Returns:
            Entity data dict or empty dict if not found.
        """
        params: dict[str, str] = {"ueiSAM": uei, "includeSections": "entityRegistration,coreData"}
        if self.api_key:
            params["api_key"] = self.api_key

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(SAM_BASE, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    entities = data.get("entityData", [])
                    return entities[0] if entities else {}
                elif resp.status_code == 403:
                    logger.warning("SAM.gov: 403 Forbidden — API key required for full access")
                    return {}
                else:
                    logger.warning(f"SAM.gov lookup returned {resp.status_code} for UEI {uei}")
                    return {}
        except Exception as exc:
            logger.error(f"SAM.gov lookup error for {uei}: {exc}")
            return {}

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich awards with SAM.gov entity data.

        Args:
            context: Pipeline context with 'awards'.

        Returns:
            Context with SAM.gov data merged into awards.
        """
        awards = context.get("awards", [])
        enriched = 0

        for award in awards:
            uei = award.get("Recipient UEI") or award.get("recipient_uei")
            if not uei:
                continue
            sam_data = await self.lookup_uei(uei)
            if sam_data:
                award["sam_entity"] = sam_data
                enriched += 1

        logger.info(f"SAMGovAgent: enriched {enriched}/{len(awards)} awards with SAM data")
        context["awards"] = awards
        return context

    async def health_check(self) -> dict[str, Any]:
        """Check SAM.gov API reachability."""
        try:
            params = {"ueiSAM": "FAKEUEI000001"}
            if self.api_key:
                params["api_key"] = self.api_key
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(SAM_BASE, params=params)
                # 400/404 means API is up but entity not found — that's fine
                reachable = resp.status_code in {200, 400, 404, 403}
                return {"healthy": reachable, "agent": self.name, "status_code": resp.status_code}
        except Exception as exc:
            return {"healthy": False, "agent": self.name, "error": str(exc)}
