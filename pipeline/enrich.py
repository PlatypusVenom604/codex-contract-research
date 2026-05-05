"""Data enrichment pipeline utilities."""
from __future__ import annotations

from typing import Any

from loguru import logger


def enrich_awards_with_entities(
    awards: list[dict[str, Any]],
    entities: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach entity resolution data to award records.

    Args:
        awards: Award records.
        entities: Resolved entity records with ticker/canonical info.

    Returns:
        Awards with entity fields merged in.
    """
    entity_map = {e["recipient_name"]: e for e in entities}

    for award in awards:
        name = award.get("Recipient Name") or award.get("recipient_name", "")
        entity = entity_map.get(name)
        if entity:
            award.setdefault("resolved_ticker", entity.get("ticker"))
            award.setdefault("resolved_canonical", entity.get("canonical_name"))
            award.setdefault("resolution_confidence", entity.get("confidence"))
            award.setdefault("is_public", entity.get("is_public"))
            award.setdefault("resolution_method", entity.get("resolution_method"))

    return awards


def enrich_awards_with_financials(
    awards: list[dict[str, Any]],
    financials: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach financial data to award records based on resolved ticker.

    Args:
        awards: Award records with 'resolved_ticker'.
        financials: Financial data keyed by ticker.

    Returns:
        Awards with financial fields merged in.
    """
    enriched = 0
    for award in awards:
        ticker = award.get("resolved_ticker")
        if ticker and ticker in financials:
            fin = financials[ticker]
            award["contractor_market_cap"] = fin.get("market_cap")
            award["contractor_revenue"] = fin.get("revenue") or fin.get("edgar_revenue")
            award["contractor_sector"] = fin.get("sector")
            award["contractor_industry"] = fin.get("industry")
            enriched += 1

    logger.debug(f"Enriched {enriched}/{len(awards)} awards with financial data")
    return awards


def compute_award_concentration(awards: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute Herfindahl-Hirschman Index for award concentration.

    HHI measures market concentration. Higher = more concentrated.
    HHI > 2500: highly concentrated
    HHI 1500-2500: moderately concentrated
    HHI < 1500: unconcentrated

    Args:
        awards: Award records.

    Returns:
        Dict with 'hhi', 'interpretation', and top contractor shares.
    """
    total = sum(float(a.get("Award Amount") or 0) for a in awards)
    if total == 0:
        return {"hhi": 0, "interpretation": "no data"}

    # Aggregate by canonical name
    by_contractor: dict[str, float] = {}
    for award in awards:
        name = award.get("resolved_canonical") or award.get("Recipient Name", "Unknown")
        amount = float(award.get("Award Amount") or 0)
        by_contractor[name] = by_contractor.get(name, 0) + amount

    # Compute HHI
    shares = [(v / total) * 100 for v in by_contractor.values()]
    hhi = sum(s ** 2 for s in shares)

    if hhi > 2500:
        interpretation = "Highly Concentrated"
    elif hhi > 1500:
        interpretation = "Moderately Concentrated"
    else:
        interpretation = "Unconcentrated"

    top_shares = sorted(
        [{"name": k, "share_pct": (v / total) * 100, "value": v}
         for k, v in by_contractor.items()],
        key=lambda x: x["value"],
        reverse=True,
    )[:10]

    return {
        "hhi": round(hhi, 1),
        "interpretation": interpretation,
        "total_value": total,
        "n_contractors": len(by_contractor),
        "top_shares": top_shares,
    }
