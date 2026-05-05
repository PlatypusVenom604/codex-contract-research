"""CAGE code lookup agent.

Commercial and Government Entity (CAGE) codes are 5-character identifiers
assigned by DLA to contractors. This agent looks up CAGE codes via SAM.gov
and maps them to canonical entity records.
"""
from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

SAM_CAGE_URL = "https://api.sam.gov/entity-information/v3/entities"


class CAGELookupAgent(BaseAgent):
    """Looks up CAGE codes to enrich entity records.

    CAGE codes appear in many FPDS and SAM records and provide
    an authoritative link between contract data and registered entities.

    Args:
        api_key: SAM.gov API key for elevated rate limits.
    """

    def __init__(self, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(name="CAGELookupAgent", **kwargs)
        self.api_key = api_key

    async def lookup_cage(self, cage_code: str) -> dict[str, Any]:
        """Fetch entity info for a CAGE code.

        Args:
            cage_code: 5-character CAGE code.

        Returns:
            Entity data dict or empty dict.
        """
        if not cage_code or len(cage_code) < 4:
            return {}

        params: dict[str, str] = {
            "cageCode": cage_code.upper(),
            "includeSections": "entityRegistration",
        }
        if self.api_key:
            params["api_key"] = self.api_key

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(SAM_CAGE_URL, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    entities = data.get("entityData", [])
                    if entities:
                        reg = entities[0].get("entityRegistration", {})
                        return {
                            "cage_code": cage_code,
                            "uei": reg.get("ueiSAM"),
                            "legal_name": reg.get("legalBusinessName"),
                            "dba_name": reg.get("dbaName"),
                            "registration_status": reg.get("registrationStatus"),
                        }
                elif resp.status_code == 403:
                    logger.debug("CAGE lookup: 403 (no API key for SAM.gov)")
                    return {"cage_code": cage_code, "note": "api_key_required"}
                return {}
        except Exception as exc:
            logger.error(f"CAGE lookup error for {cage_code}: {exc}")
            return {}

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich awards that have CAGE codes.

        Args:
            context: Pipeline context with 'awards'.

        Returns:
            Context with awards updated with CAGE entity data.
        """
        awards = context.get("awards", [])
        enriched = 0

        for award in awards:
            cage = award.get("cage_code") or award.get("CAGE Code")
            if cage:
                entity_data = await self.lookup_cage(cage)
                if entity_data and entity_data.get("legal_name"):
                    award["cage_entity"] = entity_data
                    enriched += 1

        logger.info(f"CAGELookupAgent: enriched {enriched}/{len(awards)} awards with CAGE data")
        context["awards"] = awards
        return context

    async def health_check(self) -> dict[str, Any]:
        return {"healthy": True, "agent": self.name, "note": "SAM.gov API key optional"}
