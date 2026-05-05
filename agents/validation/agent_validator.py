"""Data validation agent.

Validates award records for completeness, consistency, and data quality.
Generates structured validation issues with severity levels.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent


class ValidatorAgent(BaseAgent):
    """Validates award data quality and completeness.

    Checks:
    - Required fields present
    - Award amounts are non-negative
    - Date ranges are logical
    - UEI format compliance
    - NAICS code format
    - Description quality
    """

    REQUIRED_FIELDS = ["Award ID", "Recipient Name", "Award Amount"]
    UEI_PATTERN = re.compile(r"^[A-Z0-9]{12}$")
    NAICS_PATTERN = re.compile(r"^\d{4,6}$")

    def __init__(self, run_id: str | None = None, **kwargs: Any) -> None:
        super().__init__(name="ValidatorAgent", **kwargs)
        self.run_id = run_id or str(uuid.uuid4())[:8]

    def _validate_award(self, award: dict[str, Any]) -> list[dict[str, Any]]:
        """Run all validation checks on a single award.

        Args:
            award: Award record dict.

        Returns:
            List of validation issue dicts.
        """
        issues: list[dict[str, Any]] = []
        award_id = award.get("Award ID", "UNKNOWN")

        def add_issue(vtype: str, message: str, severity: str = "WARNING") -> None:
            issues.append({
                "validation_id": str(uuid.uuid4()),
                "run_id": self.run_id,
                "award_id": award_id,
                "validation_type": vtype,
                "status": "FAIL",
                "message": message,
                "severity": severity,
            })

        # Required fields
        for field in self.REQUIRED_FIELDS:
            if not award.get(field):
                add_issue(
                    "required_field",
                    f"Missing required field: {field}",
                    "ERROR" if field == "Award ID" else "WARNING",
                )

        # Award amount validation
        amount = award.get("Award Amount")
        if amount is not None:
            try:
                amt_float = float(amount)
                if amt_float < 0:
                    add_issue("amount_negative", f"Award amount is negative: {amt_float}", "ERROR")
                elif amt_float == 0:
                    add_issue("amount_zero", "Award amount is zero", "INFO")
                elif amt_float > 100_000_000_000:  # $100B sanity check
                    add_issue("amount_suspicious", f"Award amount unusually large: ${amt_float:,.0f}", "WARNING")
            except (ValueError, TypeError):
                add_issue("amount_invalid", f"Award amount not numeric: {amount}", "ERROR")

        # Date validation
        start_date = award.get("Start Date")
        end_date = award.get("End Date")

        if start_date and end_date:
            try:
                if isinstance(start_date, str):
                    start_dt = date.fromisoformat(start_date[:10])
                else:
                    start_dt = start_date
                if isinstance(end_date, str):
                    end_dt = date.fromisoformat(end_date[:10])
                else:
                    end_dt = end_date

                if end_dt < start_dt:
                    add_issue(
                        "date_order",
                        f"End date {end_dt} is before start date {start_dt}",
                        "ERROR",
                    )

                # Check for unreasonably long contracts (>20 years)
                if (end_dt - start_dt).days > 365 * 20:
                    add_issue(
                        "date_span_long",
                        f"Contract span exceeds 20 years: {start_dt} to {end_dt}",
                        "WARNING",
                    )

                # Future start dates > 5 years out
                if isinstance(start_dt, date) and start_dt > date.today().replace(year=date.today().year + 5):
                    add_issue(
                        "date_future",
                        f"Start date is far in the future: {start_dt}",
                        "WARNING",
                    )
            except (ValueError, TypeError) as exc:
                add_issue("date_invalid", f"Could not parse dates: {exc}", "WARNING")

        # UEI format check
        uei = award.get("Recipient UEI") or award.get("recipient_uei")
        if uei and not self.UEI_PATTERN.match(str(uei).upper().strip()):
            add_issue("uei_format", f"Invalid UEI format: {uei}", "WARNING")

        # NAICS code check
        naics = award.get("NAICS Code") or award.get("naics_code")
        if naics and not self.NAICS_PATTERN.match(str(naics).strip()):
            add_issue("naics_format", f"Unusual NAICS code format: {naics}", "INFO")

        # Description quality
        desc = award.get("Description") or award.get("description", "")
        if not desc:
            add_issue("missing_description", "No contract description", "INFO")
        elif len(str(desc).strip()) < 10:
            add_issue("short_description", f"Very short description: '{desc}'", "INFO")

        # Resolution confidence
        confidence = award.get("resolution_confidence")
        if confidence is not None and float(confidence) < 0.5:
            add_issue(
                "low_resolution_confidence",
                f"Entity resolution confidence low: {confidence:.2f}",
                "INFO",
            )

        return issues

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Validate all awards in context.

        Args:
            context: Pipeline context with 'awards'.

        Returns:
            Context with 'validations' key containing all issues.
        """
        awards = context.get("awards", [])
        all_issues: list[dict[str, Any]] = []

        for award in awards:
            issues = self._validate_award(award)
            all_issues.extend(issues)
            # Attach issue count to award record
            award["validation_issues"] = len(issues)
            award["validation_errors"] = sum(1 for i in issues if i["severity"] == "ERROR")

        error_count = sum(1 for i in all_issues if i["severity"] == "ERROR")
        warning_count = sum(1 for i in all_issues if i["severity"] == "WARNING")

        logger.info(
            f"ValidatorAgent: {len(all_issues)} issues across {len(awards)} awards "
            f"({error_count} errors, {warning_count} warnings)"
        )

        self.metrics.records_processed += len(awards)
        context["validations"] = all_issues
        context["awards"] = awards
        return context

    async def health_check(self) -> dict[str, Any]:
        test_award = {
            "Award ID": "TEST-001",
            "Recipient Name": "Test Corp",
            "Award Amount": -1,
        }
        issues = self._validate_award(test_award)
        return {
            "healthy": any(i["validation_type"] == "amount_negative" for i in issues),
            "agent": self.name,
        }
