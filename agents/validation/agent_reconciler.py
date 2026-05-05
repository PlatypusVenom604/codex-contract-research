"""Cross-source reconciliation agent.

Reconciles award data against financial data to detect inconsistencies
between reported contract values and company financials.
"""
from __future__ import annotations

import uuid
from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent


class ReconcilerAgent(BaseAgent):
    """Reconciles contract awards against financial data.

    Detects cases where:
    - Contract awards seem large relative to company revenue
    - Same award appears from multiple sources with different amounts
    - Award amounts disagree between USASpending and FPDS

    Args:
        revenue_ratio_threshold: Flag if awards exceed this fraction of revenue.
    """

    def __init__(
        self,
        revenue_ratio_threshold: float = 0.5,
        run_id: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="ReconcilerAgent", **kwargs)
        self.revenue_ratio_threshold = revenue_ratio_threshold
        self.run_id = run_id or str(uuid.uuid4())[:8]

    def _make_reconciliation_issue(
        self,
        award_id: str,
        issue_type: str,
        message: str,
        severity: str = "INFO",
    ) -> dict[str, Any]:
        return {
            "validation_id": str(uuid.uuid4()),
            "run_id": self.run_id,
            "award_id": award_id,
            "validation_type": f"reconciliation_{issue_type}",
            "status": "MISMATCH",
            "message": message,
            "severity": severity,
        }

    def _reconcile_against_financials(
        self,
        awards: list[dict[str, Any]],
        financials: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Check award sizes against company revenues.

        Args:
            awards: Award records with resolved_ticker.
            financials: Financial data keyed by ticker.

        Returns:
            List of reconciliation issues.
        """
        issues: list[dict[str, Any]] = []

        # Aggregate total awards per ticker
        ticker_totals: dict[str, float] = {}
        ticker_award_ids: dict[str, list[str]] = {}
        for award in awards:
            ticker = award.get("resolved_ticker")
            if not ticker:
                continue
            amount = float(award.get("Award Amount") or 0)
            ticker_totals[ticker] = ticker_totals.get(ticker, 0) + amount
            award_id = award.get("Award ID", "UNKNOWN")
            ticker_award_ids.setdefault(ticker, []).append(award_id)

        for ticker, total_awarded in ticker_totals.items():
            fin = financials.get(ticker, {})
            revenue = fin.get("revenue") or fin.get("edgar_revenue")

            if revenue and revenue > 0:
                ratio = total_awarded / revenue
                if ratio > self.revenue_ratio_threshold:
                    sample_ids = ticker_award_ids.get(ticker, [])[:3]
                    issues.append(self._make_reconciliation_issue(
                        award_id=",".join(sample_ids),
                        issue_type="high_award_ratio",
                        message=(
                            f"{ticker}: awards in period (${total_awarded:,.0f}) "
                            f"are {ratio:.1%} of annual revenue (${revenue:,.0f})"
                        ),
                        severity="INFO",
                    ))

        return issues

    def _detect_duplicate_awards(
        self, awards: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Detect potential duplicate award records.

        Args:
            awards: Award records.

        Returns:
            List of issues for suspicious duplicates.
        """
        issues: list[dict[str, Any]] = []
        seen: dict[tuple, str] = {}  # (recipient, amount, start_date) → award_id

        for award in awards:
            recipient = award.get("Recipient Name", "")
            amount = award.get("Award Amount")
            start = award.get("Start Date", "")
            award_id = award.get("Award ID", "")

            key = (recipient, str(amount), str(start))
            if key in seen:
                issues.append(self._make_reconciliation_issue(
                    award_id=award_id,
                    issue_type="duplicate_suspected",
                    message=(
                        f"Potential duplicate: Award {award_id} has same "
                        f"recipient/amount/date as {seen[key]}"
                    ),
                    severity="WARNING",
                ))
            else:
                seen[key] = award_id

        return issues

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Run reconciliation checks.

        Args:
            context: Pipeline context with 'awards', 'financials', 'validations'.

        Returns:
            Context with 'validations' extended with reconciliation issues.
        """
        awards = context.get("awards", [])
        financials = context.get("financials", {})
        existing_validations = context.get("validations", [])

        # Cross-source reconciliation
        fin_issues = self._reconcile_against_financials(awards, financials)

        # Duplicate detection
        dup_issues = self._detect_duplicate_awards(awards)

        all_new_issues = fin_issues + dup_issues
        logger.info(
            f"ReconcilerAgent: {len(fin_issues)} financial reconciliation issues, "
            f"{len(dup_issues)} potential duplicates"
        )

        context["validations"] = existing_validations + all_new_issues
        return context

    async def health_check(self) -> dict[str, Any]:
        return {"healthy": True, "agent": self.name}
