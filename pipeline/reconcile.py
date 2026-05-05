"""Cross-source reconciliation utilities."""
from __future__ import annotations

from typing import Any

from loguru import logger


def reconcile_awards(
    primary_awards: list[dict[str, Any]],
    secondary_awards: list[dict[str, Any]],
    merge_key: str = "Award ID",
) -> list[dict[str, Any]]:
    """Merge awards from two sources, preferring primary data.

    Where award IDs overlap, primary data fields take precedence
    but secondary data can fill in missing fields.

    Args:
        primary_awards: Awards from the primary source (USASpending).
        secondary_awards: Awards from a secondary source (FPDS, etc.).
        merge_key: Field to use as merge key.

    Returns:
        Merged and deduplicated award list.
    """
    # Index secondary by merge key
    secondary_index: dict[str, dict[str, Any]] = {}
    for award in secondary_awards:
        key = award.get(merge_key, "")
        if key:
            secondary_index[key] = award

    merged: list[dict[str, Any]] = []
    matched = 0

    for award in primary_awards:
        key = award.get(merge_key, "")
        secondary = secondary_index.get(key)
        if secondary:
            # Merge: secondary fills gaps only
            merged_award = dict(secondary)
            merged_award.update({k: v for k, v in award.items() if v is not None})
            merged_award["_sources"] = "primary+secondary"
            matched += 1
        else:
            merged_award = dict(award)
            merged_award["_sources"] = "primary"
        merged.append(merged_award)

    # Add secondary-only awards
    primary_keys = {a.get(merge_key, "") for a in primary_awards}
    secondary_only = [
        {**a, "_sources": "secondary"}
        for a in secondary_awards
        if a.get(merge_key, "") not in primary_keys
    ]

    result = merged + secondary_only
    logger.info(
        f"Reconcile: {len(primary_awards)} primary + {len(secondary_awards)} secondary → "
        f"{len(result)} merged ({matched} matched, {len(secondary_only)} secondary-only)"
    )
    return result


def reconcile_financials(
    yahoo_data: dict[str, dict[str, Any]],
    edgar_data: dict[str, dict[str, Any]],
    finnhub_data: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Merge financial data from multiple sources into a single record per ticker.

    Priority for key metrics: yahoo > edgar > finnhub (for price/market data).
    For fundamental data: edgar > yahoo (SEC filings more authoritative).

    Args:
        yahoo_data: Financial data from yfinance.
        edgar_data: Financial data from SEC EDGAR.
        finnhub_data: Optional financial data from Finnhub.

    Returns:
        Merged financial data keyed by ticker.
    """
    all_tickers = set(yahoo_data.keys()) | set(edgar_data.keys())
    if finnhub_data:
        all_tickers |= set(finnhub_data.keys())

    merged: dict[str, dict[str, Any]] = {}

    for ticker in all_tickers:
        yahoo = yahoo_data.get(ticker, {})
        edgar = edgar_data.get(ticker, {})
        finnhub = (finnhub_data or {}).get(ticker, {})

        # Start with Finnhub as base (if available)
        result = dict(finnhub)
        # Layer in EDGAR (more authoritative for fundamentals)
        result.update(edgar)
        # Layer in Yahoo (most complete for market data)
        result.update(yahoo)

        # Prefer EDGAR revenue if available and more recent
        if edgar.get("edgar_revenue") and not yahoo.get("revenue"):
            result["revenue"] = edgar["edgar_revenue"]
        if edgar.get("edgar_net_income") and not yahoo.get("net_income"):
            result["net_income"] = edgar["edgar_net_income"]

        result["ticker"] = ticker
        result["_sources"] = "+".join(
            s for s, d in [("yahoo", yahoo), ("edgar", edgar), ("finnhub", finnhub)] if d
        )
        merged[ticker] = result

    logger.info(f"Reconcile financials: merged {len(merged)} tickers from multiple sources")
    return merged
