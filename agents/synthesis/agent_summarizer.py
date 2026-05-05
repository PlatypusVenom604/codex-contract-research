"""Data summarizer agent.

Computes aggregate statistics and summary tables from enriched award data.
Produces the structured data that feeds brief generation.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent


class SummarizerAgent(BaseAgent):
    """Computes aggregate statistics from enriched contract data.

    Produces:
    - Top contractors by total award value
    - Agency spending breakdowns
    - Sector/NAICS distributions
    - Time-series award counts
    - Data quality summary
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="SummarizerAgent", **kwargs)

    def _top_contractors(
        self,
        awards: list[dict[str, Any]],
        n: int = 10,
    ) -> list[dict[str, Any]]:
        """Compute top contractors by total award value.

        Args:
            awards: Award records.
            n: Number of top contractors to return.

        Returns:
            List of dicts with name, total_value, award_count.
        """
        totals: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"total_value": 0.0, "award_count": 0, "ticker": None}
        )

        for award in awards:
            name = (
                award.get("resolved_canonical")
                or award.get("Recipient Name")
                or award.get("recipient_name", "Unknown")
            )
            ticker = award.get("resolved_ticker")
            amount = float(award.get("Award Amount") or 0)
            totals[name]["total_value"] += amount
            totals[name]["award_count"] += 1
            if ticker:
                totals[name]["ticker"] = ticker

        ranked = sorted(
            [{"name": k, **v} for k, v in totals.items()],
            key=lambda x: x["total_value"],
            reverse=True,
        )
        return ranked[:n]

    def _agency_breakdown(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Compute award totals by awarding agency.

        Args:
            awards: Award records.

        Returns:
            List of dicts sorted by total_value descending.
        """
        totals: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"total_value": 0.0, "award_count": 0}
        )

        for award in awards:
            agency = award.get("Awarding Agency") or award.get("awarding_agency", "Unknown")
            amount = float(award.get("Award Amount") or 0)
            totals[agency]["total_value"] += amount
            totals[agency]["award_count"] += 1

        return sorted(
            [{"agency": k, **v} for k, v in totals.items()],
            key=lambda x: x["total_value"],
            reverse=True,
        )

    def _sector_breakdown(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Compute award totals by sector (from NAICS enrichment).

        Args:
            awards: Award records with 'sector' field.

        Returns:
            List of dicts sorted by total_value.
        """
        totals: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"total_value": 0.0, "award_count": 0}
        )

        for award in awards:
            sector = award.get("sector", "Unknown")
            amount = float(award.get("Award Amount") or 0)
            totals[sector]["total_value"] += amount
            totals[sector]["award_count"] += 1

        return sorted(
            [{"sector": k, **v} for k, v in totals.items()],
            key=lambda x: x["total_value"],
            reverse=True,
        )

    def _data_quality_summary(
        self, awards: list[dict[str, Any]], validations: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Compute data quality metrics.

        Args:
            awards: Award records.
            validations: Validation issues.

        Returns:
            Dict with quality metrics.
        """
        n_awards = len(awards)
        n_errors = sum(1 for v in validations if v.get("severity") == "ERROR")
        n_warnings = sum(1 for v in validations if v.get("severity") == "WARNING")
        n_anomalies = sum(1 for v in validations if v.get("status") == "ANOMALY")
        n_with_ticker = sum(1 for a in awards if a.get("resolved_ticker"))
        n_with_uei = sum(1 for a in awards if a.get("Recipient UEI") or a.get("recipient_uei"))

        total_value = sum(float(a.get("Award Amount") or 0) for a in awards)
        avg_value = total_value / n_awards if n_awards else 0

        return {
            "total_awards": n_awards,
            "total_value_usd": total_value,
            "avg_award_value_usd": avg_value,
            "errors": n_errors,
            "warnings": n_warnings,
            "anomalies": n_anomalies,
            "resolution_rate": round(n_with_ticker / n_awards, 3) if n_awards else 0,
            "uei_coverage_rate": round(n_with_uei / n_awards, 3) if n_awards else 0,
            "error_rate": round(n_errors / n_awards, 3) if n_awards else 0,
        }

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Compute all summaries and add to context.

        Args:
            context: Pipeline context.

        Returns:
            Context with 'summary' key populated.
        """
        awards = context.get("awards", [])
        validations = context.get("validations", [])
        financials = context.get("financials", {})

        top_contractors = self._top_contractors(awards)
        agency_breakdown = self._agency_breakdown(awards)
        sector_breakdown = self._sector_breakdown(awards)
        data_quality = self._data_quality_summary(awards, validations)

        # Enrich top contractors with financial data
        for contractor in top_contractors:
            ticker = contractor.get("ticker")
            if ticker and ticker in financials:
                fin = financials[ticker]
                contractor["market_cap"] = fin.get("market_cap")
                contractor["revenue"] = fin.get("revenue")
                contractor["sector"] = fin.get("sector")

        summary = {
            "top_contractors": top_contractors,
            "agency_breakdown": agency_breakdown,
            "sector_breakdown": sector_breakdown,
            "data_quality": data_quality,
        }

        logger.info(
            f"SummarizerAgent: computed summaries for {len(awards)} awards, "
            f"top contractor: {top_contractors[0]['name'] if top_contractors else 'N/A'}"
        )

        self.metrics.records_processed += len(awards)
        context["summary"] = summary
        return context

    async def health_check(self) -> dict[str, Any]:
        return {"healthy": True, "agent": self.name}
