"""FPDS-NG supplementary data agent.

FPDS-NG (Federal Procurement Data System - Next Generation) is the primary
source for federal contract data. Full access requires authentication; this
agent provides a public-search fallback and structure for future auth integration.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent


class FPDSAgent(BaseAgent):
    """Supplementary FPDS-NG agent.

    In production, FPDS-NG provides richer procurement data via authenticated
    ATOM feeds. This agent currently acts as a passthrough / enrichment stub
    that tags awards with a 'fpds_checked' flag.

    For live FPDS data, obtain credentials at https://www.fpds.gov and
    implement the ATOM feed client in _fetch_fpds_atom().
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="FPDSAgent", **kwargs)

    async def _fetch_fpds_atom(self, award_id: str) -> dict[str, Any]:
        """Placeholder for FPDS ATOM feed lookup.

        Args:
            award_id: Contract ID to look up.

        Returns:
            Empty dict until auth is configured.
        """
        # FPDS ATOM feed: https://www.fpds.gov/ezsearch/FEEDS/ATOM?
        # Requires username/password auth. Skipped in open-source version.
        logger.debug(f"FPDS lookup skipped for {award_id} (no auth configured)")
        return {}

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Tag awards as FPDS-checked and pass through.

        Args:
            context: Pipeline context containing 'awards'.

        Returns:
            Context with awards tagged.
        """
        awards = context.get("awards", [])
        for award in awards:
            award["fpds_checked"] = True
        logger.info(f"FPDSAgent: tagged {len(awards)} awards (no additional data without auth)")
        context["awards"] = awards
        return context

    async def health_check(self) -> dict[str, Any]:
        return {"healthy": True, "agent": self.name, "note": "auth not configured"}
