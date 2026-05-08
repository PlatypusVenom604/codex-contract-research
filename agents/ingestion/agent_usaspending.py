"""USASpending.gov ingestion agent — primary federal contract data source."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import date, timedelta
from typing import Any

import httpx
from loguru import logger
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from agents.base_agent import BaseAgent

BASE_URL = "https://api.usaspending.gov/api/v2"
AWARD_FIELDS = [
    "Award ID",
    "Recipient Name",
    "Recipient UEI",
    "Award Amount",
    "Description",
    "Awarding Agency",
    "Awarding Sub Agency",
    "Start Date",
    "End Date",
    "NAICS Code",
    "NAICS",
    "PSC Code",
    "recipient_id",
]


def _is_retryable(exc: BaseException) -> bool:
    """Return True for transient HTTP errors worth retrying."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 500, 502, 503, 504}
    if isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout)):
        return True
    return False


class USASpendingAgent(BaseAgent):
    """Fetches contract awards from USASpending.gov.

    Uses POST /search/spending_by_award/ for bulk search and
    GET /awards/{id}/ for detail enrichment.  No API key required.

    Args:
        max_concurrent: Max simultaneous HTTP requests.
        delay_ms: Minimum ms between requests (rate limiting).
    """

    def __init__(
        self,
        max_concurrent: int = 5,
        delay_ms: int = 200,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="USASpendingAgent", **kwargs)
        self.max_concurrent = max_concurrent
        self.delay_ms = delay_ms
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._last_request_time: float = 0.0

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=httpx.Timeout(30.0),
            headers={"Content-Type": "application/json", "User-Agent": "codex-contract-research/0.1"},
            follow_redirects=True,
        )

    async def _throttle(self) -> None:
        """Enforce minimum delay between requests."""
        elapsed = time.monotonic() - self._last_request_time
        wait = (self.delay_ms / 1000.0) - elapsed
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_request_time = time.monotonic()

    async def _post(
        self, client: httpx.AsyncClient, path: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """POST with retry logic.

        Args:
            client: Shared AsyncClient.
            path: URL path (relative to base_url).
            payload: JSON body.

        Returns:
            Parsed JSON response.
        """
        async with self._semaphore:
            await self._throttle()
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(5),
                wait=wait_exponential(multiplier=1, min=1, max=16),
                retry=retry_if_exception(_is_retryable),
                reraise=True,
            ):
                with attempt:
                    resp = await client.post(path, json=payload)
                    resp.raise_for_status()
                    return resp.json()
        return {}

    async def _get(
        self, client: httpx.AsyncClient, path: str
    ) -> dict[str, Any]:
        """GET with retry logic."""
        async with self._semaphore:
            await self._throttle()
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(5),
                wait=wait_exponential(multiplier=1, min=1, max=16),
                retry=retry_if_exception(_is_retryable),
                reraise=True,
            ):
                with attempt:
                    resp = await client.get(path)
                    resp.raise_for_status()
                    return resp.json()
        return {}

    def _build_search_payload(
        self,
        recipient_name: str | None,
        days_back: int,
        page: int,
        limit: int,
        agencies: list[str] | None = None,
        min_amount: float = 0,
    ) -> dict[str, Any]:
        """Construct the spending_by_award POST body."""
        end_date = date.today()
        start_date = end_date - timedelta(days=days_back)

        filters: dict[str, Any] = {
            "award_type_codes": ["A", "B", "C", "D"],
            "time_period": [
                {
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                }
            ],
        }

        if recipient_name:
            filters["recipient_search_text"] = [recipient_name]

        if min_amount > 0:
            filters["award_amounts"] = [{"lower_bound": min_amount}]

        return {
            "filters": filters,
            "fields": AWARD_FIELDS,
            "page": page,
            "limit": limit,
            "sort": "Award Amount",
            "order": "desc",
        }

    async def search_awards(
        self,
        recipient_name: str | None = None,
        days_back: int = 30,
        limit: int = 100,
        max_pages: int = 5,
        agencies: list[str] | None = None,
        min_amount: float = 0,
    ) -> list[dict[str, Any]]:
        """Search for contract awards.

        Args:
            recipient_name: Contractor to search for (partial match supported).
            days_back: How many days back from today to search.
            limit: Results per page (max 100).
            max_pages: Maximum pages to fetch.
            agencies: Agency filter list (currently passed as context).
            min_amount: Minimum award amount filter.

        Returns:
            List of award record dicts.
        """
        all_results: list[dict[str, Any]] = []
        limit = min(limit, 100)

        async with self._make_client() as client:
            for page in range(1, max_pages + 1):
                payload = self._build_search_payload(
                    recipient_name=recipient_name,
                    days_back=days_back,
                    page=page,
                    limit=limit,
                    agencies=agencies,
                    min_amount=min_amount,
                )
                try:
                    data = await self._post(client, "/search/spending_by_award/", payload)
                except httpx.HTTPStatusError as exc:
                    logger.error(f"USASpending search HTTP error: {exc.response.status_code}")
                    break

                results = data.get("results", [])
                all_results.extend(results)
                logger.info(
                    f"USASpending page {page}: {len(results)} awards "
                    f"(total so far: {len(all_results)})"
                )

                # Stop if we got fewer results than the page limit
                has_next = data.get("page_metadata", {}).get("hasNext", False)
                if not has_next or len(results) < limit:
                    break

        logger.info(
            f"USASpending search complete: {len(all_results)} awards for '{recipient_name}'"
        )
        return all_results

    async def get_award_detail(
        self, award_id: str, client: httpx.AsyncClient | None = None
    ) -> dict[str, Any]:
        """Fetch full detail for a single award.

        Args:
            award_id: USASpending internal award ID.
            client: Optional shared client; creates one if not provided.

        Returns:
            Award detail dict.
        """
        path = f"/awards/{award_id}/"
        if client:
            return await self._get(client, path)
        async with self._make_client() as c:
            return await self._get(c, path)

    async def get_recipient_profile(
        self, recipient_id: str, client: httpx.AsyncClient | None = None
    ) -> dict[str, Any]:
        """Fetch recipient profile.

        Args:
            recipient_id: USASpending recipient identifier.
            client: Optional shared client.

        Returns:
            Recipient profile dict.
        """
        path = f"/recipient/{recipient_id}/"
        if client:
            return await self._get(client, path)
        async with self._make_client() as c:
            return await self._get(c, path)

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Execute ingestion as part of the pipeline DAG.

        Args:
            context: Pipeline context with 'recipients', 'days_back', etc.

        Returns:
            Context with 'awards' key populated.
        """
        recipients: list[str] = context.get("recipients", [])
        days_back: int = context.get("days_back", 30)
        min_amount: float = context.get("min_award_amount", 100_000)

        all_awards: list[dict[str, Any]] = []
        for name in recipients:
            awards = await self.search_awards(
                recipient_name=name,
                days_back=days_back,
                min_amount=min_amount,
                limit=100,
                max_pages=3,
            )
            all_awards.extend(awards)

        # Also run a broad search if no specific recipients
        if not recipients:
            awards = await self.search_awards(
                days_back=days_back,
                min_amount=min_amount,
                limit=100,
            )
            all_awards.extend(awards)

        self.metrics.total_api_calls += len(recipients) or 1
        self.metrics.records_processed += len(all_awards)

        if not all_awards and min_amount > 0:
            logger.warning(
                f"USASpendingAgent: 0 awards returned. "
                f"min_amount=${min_amount:,.0f} may be too restrictive — try lowering it."
            )

        context["awards"] = all_awards
        return context

    async def health_check(self) -> dict[str, Any]:
        """Verify USASpending API is reachable."""
        try:
            async with self._make_client() as client:
                resp = await client.get("/references/toptier_agencies/")
                resp.raise_for_status()
                return {"healthy": True, "agent": self.name, "status_code": resp.status_code}
        except Exception as exc:
            return {"healthy": False, "agent": self.name, "error": str(exc)}
