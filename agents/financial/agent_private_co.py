"""Private company financial data agent.

For entities that cannot be resolved to public tickers, this agent
provides fallback financial data from curated datasets and heuristics.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

# Known private defense/government contractors with approximate financials
PRIVATE_CO_DATA: dict[str, dict[str, Any]] = {
    "leidos": {
        "canonical_name": "Leidos Holdings Inc",
        "ticker": "LDOS",
        "is_public": True,
        "market_cap": 16_000_000_000,
        "revenue": 15_000_000_000,
    },
    "saic": {
        "canonical_name": "Science Applications International Corporation",
        "ticker": "SAIC",
        "is_public": True,
        "market_cap": 7_000_000_000,
        "revenue": 7_400_000_000,
    },
    "caci international": {
        "canonical_name": "CACI International Inc",
        "ticker": "CACI",
        "is_public": True,
        "market_cap": 8_000_000_000,
        "revenue": 6_700_000_000,
    },
    "booz allen hamilton": {
        "canonical_name": "Booz Allen Hamilton Holding Corporation",
        "ticker": "BAH",
        "is_public": True,
        "market_cap": 14_000_000_000,
        "revenue": 10_700_000_000,
    },
    "mitre": {
        "canonical_name": "The MITRE Corporation",
        "ticker": None,
        "is_public": False,
        "revenue": 2_200_000_000,
        "note": "Federally Funded Research and Development Center (FFRDC)",
    },
    "aerospace corporation": {
        "canonical_name": "The Aerospace Corporation",
        "ticker": None,
        "is_public": False,
        "revenue": 1_200_000_000,
        "note": "FFRDC operated for USAF/USSF",
    },
    "institute for defense analyses": {
        "canonical_name": "Institute for Defense Analyses",
        "ticker": None,
        "is_public": False,
        "note": "FFRDC for DoD",
    },
}


class PrivateCoAgent(BaseAgent):
    """Provides financial data fallback for private/non-public companies.

    Checks a curated dataset of known private defense contractors and
    FFRDCs that don't appear in public market data.
    """

    def __init__(self, custom_data_path: str | None = None, **kwargs: Any) -> None:
        super().__init__(name="PrivateCoAgent", **kwargs)
        self._data = dict(PRIVATE_CO_DATA)

        # Load custom data if provided
        if custom_data_path:
            try:
                custom = json.loads(Path(custom_data_path).read_text())
                self._data.update({k.lower(): v for k, v in custom.items()})
            except Exception as exc:
                logger.warning(f"PrivateCoAgent: failed to load custom data: {exc}")

    def lookup(self, company_name: str) -> dict[str, Any] | None:
        """Look up a company by normalized name.

        Args:
            company_name: Company name to look up.

        Returns:
            Company data dict or None if not found.
        """
        normalized = company_name.lower().strip()
        # Exact match
        if normalized in self._data:
            return self._data[normalized]
        # Partial match
        for key, val in self._data.items():
            if key in normalized or normalized in key:
                return val
        return None

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich unresolved entities with private company data.

        Args:
            context: Pipeline context with 'entities'.

        Returns:
            Context with entities enriched.
        """
        entities = context.get("entities", [])
        enriched = 0

        for entity in entities:
            if entity.get("is_public") is True and entity.get("ticker"):
                continue  # Already resolved

            name = entity.get("canonical_name") or entity.get("recipient_name", "")
            data = self.lookup(name)
            if data:
                entity.update({
                    "private_co_data": data,
                    "is_public": data.get("is_public", False),
                    "ticker": data.get("ticker"),
                    "canonical_name": data.get("canonical_name", name),
                })
                enriched += 1

        logger.info(f"PrivateCoAgent: enriched {enriched} entities from private company dataset")
        context["entities"] = entities
        return context

    async def health_check(self) -> dict[str, Any]:
        return {
            "healthy": True,
            "agent": self.name,
            "known_companies": len(self._data),
        }
