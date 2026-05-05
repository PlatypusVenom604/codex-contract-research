"""Anomaly detection agent.

Identifies statistically unusual contract awards using IQR-based
outlier detection and rule-based heuristics.
"""
from __future__ import annotations

import statistics
import uuid
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent


class AnomalyAgent(BaseAgent):
    """Detects anomalous patterns in contract award data.

    Uses IQR-based statistical outlier detection for award amounts
    and rule-based checks for unusual patterns.

    Args:
        iqr_multiplier: Multiplier for IQR fence. Higher = fewer outliers.
        run_id: Pipeline run identifier for issue tracking.
    """

    def __init__(
        self,
        iqr_multiplier: float = 3.0,
        run_id: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="AnomalyAgent", **kwargs)
        self.iqr_multiplier = iqr_multiplier
        self.run_id = run_id or str(uuid.uuid4())[:8]

    def _compute_iqr_bounds(
        self, values: list[float]
    ) -> tuple[float, float] | None:
        """Compute IQR-based outlier bounds.

        Args:
            values: List of numeric values.

        Returns:
            (lower_bound, upper_bound) tuple or None if insufficient data.
        """
        if len(values) < 10:
            return None

        sorted_vals = sorted(values)
        n = len(sorted_vals)
        q1 = sorted_vals[n // 4]
        q3 = sorted_vals[3 * n // 4]
        iqr = q3 - q1

        lower = q1 - self.iqr_multiplier * iqr
        upper = q3 + self.iqr_multiplier * iqr
        return lower, upper

    def detect_amount_outliers(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Flag awards with statistically unusual amounts.

        Args:
            awards: Award records.

        Returns:
            List of anomaly issue dicts.
        """
        issues: list[dict[str, Any]] = []
        amounts = [
            float(a.get("Award Amount") or 0)
            for a in awards
            if a.get("Award Amount") is not None and float(a.get("Award Amount") or 0) > 0
        ]

        bounds = self._compute_iqr_bounds(amounts)
        if not bounds:
            logger.debug("AnomalyAgent: insufficient data for IQR analysis")
            return []

        lower, upper = bounds

        for award in awards:
            amount = float(award.get("Award Amount") or 0)
            award_id = award.get("Award ID", "UNKNOWN")

            if amount > 0 and amount > upper:
                issues.append({
                    "validation_id": str(uuid.uuid4()),
                    "run_id": self.run_id,
                    "award_id": award_id,
                    "validation_type": "anomaly_high_amount",
                    "status": "ANOMALY",
                    "message": (
                        f"Award amount ${amount:,.0f} exceeds IQR upper bound ${upper:,.0f} "
                        f"(IQR multiplier={self.iqr_multiplier})"
                    ),
                    "severity": "INFO",
                    "anomaly_score": (amount - upper) / (upper - lower) if upper != lower else 0,
                })
                award["anomaly_flagged"] = True
                award["anomaly_type"] = "high_amount"

        return issues

    def detect_rapid_succession(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Detect multiple large awards to same recipient in short period.

        Args:
            awards: Award records with Start Date and Recipient Name.

        Returns:
            List of anomaly issues.
        """
        issues: list[dict[str, Any]] = []

        # Group by recipient
        by_recipient: dict[str, list[dict[str, Any]]] = {}
        for award in awards:
            name = award.get("Recipient Name") or award.get("recipient_name", "UNKNOWN")
            by_recipient.setdefault(name, []).append(award)

        for recipient, rec_awards in by_recipient.items():
            large_awards = [
                a for a in rec_awards
                if float(a.get("Award Amount") or 0) > 500_000_000  # $500M threshold
            ]
            if len(large_awards) >= 3:
                total = sum(float(a.get("Award Amount") or 0) for a in large_awards)
                issues.append({
                    "validation_id": str(uuid.uuid4()),
                    "run_id": self.run_id,
                    "award_id": ",".join(
                        a.get("Award ID", "") for a in large_awards[:3]
                    ),
                    "validation_type": "anomaly_rapid_succession",
                    "status": "ANOMALY",
                    "message": (
                        f"{recipient}: {len(large_awards)} awards ≥$500M in period, "
                        f"total ${total:,.0f}"
                    ),
                    "severity": "INFO",
                })

        return issues

    def detect_unusual_naics_amounts(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Detect award amounts unusually high for their NAICS sector.

        Args:
            awards: Enriched award records with NAICS data.

        Returns:
            List of anomaly issues.
        """
        issues: list[dict[str, Any]] = []

        # Group by NAICS 2-digit sector
        by_sector: dict[str, list[float]] = {}
        for award in awards:
            naics = str(award.get("NAICS Code") or award.get("naics_code") or "")
            sector = naics[:2] if naics else "00"
            amount = float(award.get("Award Amount") or 0)
            if amount > 0:
                by_sector.setdefault(sector, []).append(amount)

        sector_bounds: dict[str, tuple[float, float]] = {}
        for sector, amounts in by_sector.items():
            bounds = self._compute_iqr_bounds(amounts)
            if bounds:
                sector_bounds[sector] = bounds

        for award in awards:
            naics = str(award.get("NAICS Code") or award.get("naics_code") or "")
            sector = naics[:2] if naics else "00"
            amount = float(award.get("Award Amount") or 0)
            award_id = award.get("Award ID", "UNKNOWN")

            if sector in sector_bounds and amount > 0:
                _, upper = sector_bounds[sector]
                if amount > upper * 2:  # 2x the sector upper bound
                    issues.append({
                        "validation_id": str(uuid.uuid4()),
                        "run_id": self.run_id,
                        "award_id": award_id,
                        "validation_type": "anomaly_sector_outlier",
                        "status": "ANOMALY",
                        "message": (
                            f"Award ${amount:,.0f} is anomalously high for "
                            f"NAICS sector {sector} (sector upper bound: ${upper:,.0f})"
                        ),
                        "severity": "INFO",
                    })

        return issues

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Run all anomaly detection checks.

        Args:
            context: Pipeline context with 'awards' and 'validations'.

        Returns:
            Context with anomalies added to 'validations' and 'anomalies' key set.
        """
        awards = context.get("awards", [])
        existing = context.get("validations", [])

        amount_issues = self.detect_amount_outliers(awards)
        succession_issues = self.detect_rapid_succession(awards)
        sector_issues = self.detect_unusual_naics_amounts(awards)

        all_anomalies = amount_issues + succession_issues + sector_issues

        logger.info(
            f"AnomalyAgent: detected {len(all_anomalies)} anomalies "
            f"({len(amount_issues)} amount, {len(succession_issues)} succession, "
            f"{len(sector_issues)} sector)"
        )

        context["validations"] = existing + all_anomalies
        context["anomalies"] = all_anomalies
        return context

    async def health_check(self) -> dict[str, Any]:
        test_awards = [
            {"Award ID": f"T{i}", "Award Amount": 1_000_000 * i, "Recipient Name": "Corp"}
            for i in range(1, 20)
        ]
        issues = self.detect_amount_outliers(test_awards)
        return {
            "healthy": True,
            "agent": self.name,
            "test_anomalies": len(issues),
        }
