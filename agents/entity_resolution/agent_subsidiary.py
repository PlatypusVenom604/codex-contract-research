"""Subsidiary resolution agent.

Maps subsidiary/division names to their ultimate parent entity.
Uses a curated subsidiary map and parent entity lookup.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

# Known subsidiary → parent mappings
SUBSIDIARY_MAP: dict[str, dict[str, Any]] = {
    # Raytheon / RTX subsidiaries
    "pratt & whitney": {"parent": "RTX Corporation", "ticker": "RTX"},
    "collins aerospace": {"parent": "RTX Corporation", "ticker": "RTX"},
    "raytheon intelligence & space": {"parent": "RTX Corporation", "ticker": "RTX"},
    "raytheon missiles & defense": {"parent": "RTX Corporation", "ticker": "RTX"},
    "raytheon company": {"parent": "RTX Corporation", "ticker": "RTX"},
    # Lockheed Martin subsidiaries
    "sikorsky": {"parent": "Lockheed Martin Corporation", "ticker": "LMT"},
    "sikorsky aircraft": {"parent": "Lockheed Martin Corporation", "ticker": "LMT"},
    "lockheed martin aeronautics": {"parent": "Lockheed Martin Corporation", "ticker": "LMT"},
    "lockheed martin rotary": {"parent": "Lockheed Martin Corporation", "ticker": "LMT"},
    # General Dynamics subsidiaries
    "gulfstream": {"parent": "General Dynamics Corporation", "ticker": "GD"},
    "general dynamics information technology": {"parent": "General Dynamics Corporation", "ticker": "GD"},
    "general dynamics land systems": {"parent": "General Dynamics Corporation", "ticker": "GD"},
    "general dynamics electric boat": {"parent": "General Dynamics Corporation", "ticker": "GD"},
    "gdit": {"parent": "General Dynamics Corporation", "ticker": "GD"},
    # Northrop Grumman subsidiaries
    "orbital atk": {"parent": "Northrop Grumman Corporation", "ticker": "NOC"},
    "northrop grumman innovation systems": {"parent": "Northrop Grumman Corporation", "ticker": "NOC"},
    # L3Harris subsidiaries
    "harris corporation": {"parent": "L3Harris Technologies Inc", "ticker": "LHX"},
    "l3 technologies": {"parent": "L3Harris Technologies Inc", "ticker": "LHX"},
    # Boeing subsidiaries
    "boeing defense": {"parent": "The Boeing Company", "ticker": "BA"},
    "boeing integrated defense systems": {"parent": "The Boeing Company", "ticker": "BA"},
    "insitu": {"parent": "The Boeing Company", "ticker": "BA"},
    # Leidos subsidiaries
    "dynCorp international": {"parent": "Leidos Holdings Inc", "ticker": "LDOS"},
    "leidos innovations": {"parent": "Leidos Holdings Inc", "ticker": "LDOS"},
    # SAIC subsidiaries
    "science applications": {"parent": "Science Applications International Corporation", "ticker": "SAIC"},
    # Amazon subsidiaries
    "amazon web services": {"parent": "Amazon.com Inc", "ticker": "AMZN"},
    "aws govcloud": {"parent": "Amazon.com Inc", "ticker": "AMZN"},
    # Microsoft subsidiaries
    "microsoft federal": {"parent": "Microsoft Corporation", "ticker": "MSFT"},
    # IBM subsidiaries
    "ibm federal": {"parent": "International Business Machines Corporation", "ticker": "IBM"},
}


def _normalize(name: str) -> str:
    """Basic normalization for subsidiary lookup."""
    return name.lower().strip()


class SubsidiaryAgent(BaseAgent):
    """Maps subsidiary names to parent companies.

    Checks entities against a curated subsidiary map and updates
    the resolved ticker/canonical name to the parent.

    Args:
        subsidiary_map_path: Optional path to JSON file with extra mappings.
    """

    def __init__(
        self,
        subsidiary_map_path: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="SubsidiaryAgent", **kwargs)
        self._map = {_normalize(k): v for k, v in SUBSIDIARY_MAP.items()}

        if subsidiary_map_path and Path(subsidiary_map_path).exists():
            try:
                extra = json.loads(Path(subsidiary_map_path).read_text())
                self._map.update({_normalize(k): v for k, v in extra.items()})
            except Exception as exc:
                logger.warning(f"SubsidiaryAgent: failed to load {subsidiary_map_path}: {exc}")

        bundled = Path(__file__).parent.parent.parent / "mappings" / "subsidiary_map.json"
        if bundled.exists():
            try:
                extra = json.loads(bundled.read_text())
                self._map.update({_normalize(k): v for k, v in extra.items()})
            except Exception:
                pass

    def resolve_subsidiary(self, name: str) -> dict[str, Any] | None:
        """Check if a name is a known subsidiary.

        Args:
            name: Company or entity name.

        Returns:
            Parent company info dict or None.
        """
        normalized = _normalize(name)
        # Exact match
        if normalized in self._map:
            return self._map[normalized]
        # Partial match
        for key, val in self._map.items():
            if key in normalized:
                return val
        return None

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Update entity resolutions for known subsidiaries.

        Args:
            context: Pipeline context with 'entities'.

        Returns:
            Context with subsidiary entities remapped to parents.
        """
        entities = context.get("entities", [])
        remapped = 0

        for entity in entities:
            name = entity.get("recipient_name") or entity.get("canonical_name", "")
            parent_data = self.resolve_subsidiary(name)
            if parent_data and not entity.get("ticker"):
                entity["ticker"] = parent_data.get("ticker")
                entity["parent_company"] = parent_data.get("parent")
                entity["canonical_name"] = parent_data.get("parent", entity.get("canonical_name"))
                entity["is_public"] = parent_data.get("ticker") is not None
                entity["subsidiary_resolved"] = True
                remapped += 1

        logger.info(f"SubsidiaryAgent: remapped {remapped} subsidiaries to parent companies")
        context["entities"] = entities
        return context

    async def health_check(self) -> dict[str, Any]:
        test = self.resolve_subsidiary("Sikorsky Aircraft Corporation")
        return {
            "healthy": test is not None,
            "agent": self.name,
            "map_size": len(self._map),
        }
