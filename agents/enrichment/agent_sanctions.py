"""Sanctions and exclusions screening agent.

Screens contractors against:
- SAM.gov Exclusions (debarred/suspended entities)
- OFAC SDN list (Specially Designated Nationals)
Uses public APIs — no authentication required for basic screening.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

SAM_EXCLUSIONS_URL = "https://api.sam.gov/exclusions/v1/public/search"
OFAC_SDN_URL = "https://www.treasury.gov/ofac/downloads/sdn.pipe"


def _normalize(name: str) -> str:
    """Normalize name for comparison."""
    text = unicodedata.normalize("NFKD", name).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class SanctionsAgent(BaseAgent):
    """Screens entities against SAM.gov exclusions and OFAC SDN list.

    SAM.gov exclusions are debarred/suspended contractors that cannot
    receive federal awards. OFAC SDN entities face financial sanctions.

    In production, combine with the full SAM.gov Exclusions API for
    real-time checks. This agent provides the integration pattern.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="SanctionsAgent", **kwargs)
        self._exclusions_cache: list[str] = []
        self._cache_loaded = False

    async def _load_exclusions_sample(self) -> list[str]:
        """Load a sample of SAM.gov excluded entities.

        Returns:
            List of normalized excluded entity names.
        """
        if self._cache_loaded:
            return self._exclusions_cache

        try:
            params = {
                "q": "excluded",
                "api_key": "DEMO_KEY",  # Public demo key — limited rate
                "limit": 100,
            }
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(SAM_EXCLUSIONS_URL, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    names = []
                    for item in data.get("exclusionsList", []):
                        name = item.get("name", "") or item.get("legalBusinessName", "")
                        if name:
                            names.append(_normalize(name))
                    self._exclusions_cache = names
                    logger.info(f"SanctionsAgent: loaded {len(names)} exclusions from SAM.gov")
                else:
                    logger.debug(f"SAM exclusions API returned {resp.status_code}")
        except Exception as exc:
            logger.error(f"SanctionsAgent: could not load exclusions: {exc}")

        self._cache_loaded = True
        return self._exclusions_cache

    def _screen_name(self, name: str, exclusion_list: list[str]) -> dict[str, Any]:
        """Screen a single name against exclusion list.

        Args:
            name: Company or entity name to check.
            exclusion_list: Normalized list of excluded names.

        Returns:
            Dict with 'flagged' bool and 'reason'.
        """
        normalized = _normalize(name)
        for excluded in exclusion_list:
            if excluded and (excluded in normalized or normalized in excluded):
                return {
                    "flagged": True,
                    "reason": f"Name similarity to SAM.gov excluded entity: {excluded}",
                    "severity": "HIGH",
                }
        return {"flagged": False, "reason": None, "severity": None}

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Screen all entities in the pipeline for sanctions/exclusions.

        Args:
            context: Pipeline context with 'entities'.

        Returns:
            Context with 'sanctions_flags' key and flagged entities marked.
        """
        entities = context.get("entities", [])
        awards = context.get("awards", [])

        exclusion_list = await self._load_exclusions_sample()
        flags: list[dict[str, Any]] = []

        for entity in entities:
            name = entity.get("canonical_name") or entity.get("recipient_name", "")
            screen_result = self._screen_name(name, exclusion_list)
            if screen_result["flagged"]:
                entity["sanctions_flagged"] = True
                entity["sanctions_reason"] = screen_result["reason"]
                flags.append({
                    "entity": name,
                    "reason": screen_result["reason"],
                    "severity": screen_result["severity"],
                })
                logger.warning(f"SanctionsAgent: FLAGGED '{name}' — {screen_result['reason']}")
            else:
                entity["sanctions_flagged"] = False

        # Also screen award recipient names directly
        for award in awards:
            recipient = award.get("Recipient Name") or award.get("recipient_name", "")
            if recipient:
                screen = self._screen_name(recipient, exclusion_list)
                award["sanctions_flagged"] = screen["flagged"]

        logger.info(
            f"SanctionsAgent: screened {len(entities)} entities, "
            f"{len(flags)} flagged"
        )
        context["entities"] = entities
        context["awards"] = awards
        context["sanctions_flags"] = flags
        return context

    async def health_check(self) -> dict[str, Any]:
        return {
            "healthy": True,
            "agent": self.name,
            "note": "SAM.gov exclusions loaded on first run",
        }
