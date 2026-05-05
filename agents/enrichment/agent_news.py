"""News enrichment agent.

Fetches recent news headlines for resolved companies to provide
context around contract awards (M&A activity, earnings, controversies).
Uses RSS feeds and public news APIs — no key required.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import quote

import httpx
from loguru import logger

from agents.base_agent import BaseAgent

# Google News RSS (no API key required)
GNEWS_RSS_TEMPLATE = "https://news.google.com/rss/search?q={query}+federal+contract&hl=en-US&gl=US&ceid=US:en"


def _parse_rss_items(xml_text: str, max_items: int = 5) -> list[dict[str, str]]:
    """Parse news items from RSS XML.

    Args:
        xml_text: Raw RSS XML content.
        max_items: Maximum items to extract.

    Returns:
        List of dicts with 'title', 'link', 'pubDate'.
    """
    items: list[dict[str, str]] = []
    # Simple regex-based parser (no lxml dependency)
    item_pattern = re.compile(r"<item>(.*?)</item>", re.DOTALL)
    title_pattern = re.compile(r"<title>(.*?)</title>", re.DOTALL)
    link_pattern = re.compile(r"<link>(.*?)</link>", re.DOTALL)
    date_pattern = re.compile(r"<pubDate>(.*?)</pubDate>", re.DOTALL)

    for m in item_pattern.finditer(xml_text):
        item_xml = m.group(1)
        title_m = title_pattern.search(item_xml)
        link_m = link_pattern.search(item_xml)
        date_m = date_pattern.search(item_xml)

        if title_m:
            title = re.sub(r"<!\[CDATA\[|\]\]>", "", title_m.group(1)).strip()
            link = link_m.group(1).strip() if link_m else ""
            pub_date = date_m.group(1).strip() if date_m else ""
            items.append({"title": title, "link": link, "pubDate": pub_date})

        if len(items) >= max_items:
            break

    return items


class NewsAgent(BaseAgent):
    """Fetches news headlines for companies with significant contracts.

    Uses Google News RSS — no authentication required.

    Args:
        min_amount_for_news: Minimum award amount (USD) to trigger news lookup.
        max_items_per_company: Max headlines to fetch per company.
    """

    def __init__(
        self,
        min_amount_for_news: float = 5_000_000,
        max_items_per_company: int = 5,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="NewsAgent", **kwargs)
        self.min_amount_for_news = min_amount_for_news
        self.max_items_per_company = max_items_per_company

    async def fetch_news(self, company_name: str) -> list[dict[str, str]]:
        """Fetch news for a company name.

        Args:
            company_name: Company to search news for.

        Returns:
            List of news item dicts.
        """
        query = quote(company_name)
        url = GNEWS_RSS_TEMPLATE.format(query=query)

        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(
                    url,
                    headers={"User-Agent": "codex-contract-research/0.1 (research tool)"},
                )
                if resp.status_code == 200:
                    return _parse_rss_items(resp.text, self.max_items_per_company)
                else:
                    logger.debug(f"NewsAgent: RSS returned {resp.status_code} for {company_name}")
                    return []
        except Exception as exc:
            logger.error(f"NewsAgent: error fetching news for {company_name}: {exc}")
            return []

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Fetch news for high-value contract recipients.

        Args:
            context: Pipeline context with 'entities' and 'awards'.

        Returns:
            Context with 'news' key containing company → headlines mapping.
        """
        entities = context.get("entities", [])
        awards = context.get("awards", [])

        # Calculate total award value per resolved canonical name
        totals: dict[str, float] = {}
        for award in awards:
            canonical = award.get("resolved_canonical") or award.get("Recipient Name", "")
            amount = float(award.get("Award Amount") or 0)
            totals[canonical] = totals.get(canonical, 0) + amount

        # Fetch news for companies above threshold
        news_map: dict[str, list[dict[str, str]]] = {}
        tasks = []
        names = []

        for entity in entities:
            name = entity.get("canonical_name") or entity.get("recipient_name", "")
            total = totals.get(name, 0)
            if total >= self.min_amount_for_news:
                tasks.append(self.fetch_news(name))
                names.append(name)

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for name, result in zip(names, results):
                if isinstance(result, list):
                    news_map[name] = result
                else:
                    news_map[name] = []

        fetched = sum(len(v) for v in news_map.values())
        logger.info(
            f"NewsAgent: fetched {fetched} headlines for {len(news_map)} companies"
        )

        self.metrics.total_api_calls += len(tasks)
        context["news"] = news_map
        return context

    async def health_check(self) -> dict[str, Any]:
        """Check news feed reachability."""
        news = await self.fetch_news("Lockheed Martin")
        return {
            "healthy": len(news) > 0,
            "agent": self.name,
            "test_headlines": len(news),
        }
