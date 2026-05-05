"""Deduplication utilities for award records."""
from __future__ import annotations

from typing import Any

from loguru import logger


def deduplicate_awards(
    awards: list[dict[str, Any]],
    key_fields: list[str] | None = None,
    prefer_higher_amount: bool = True,
) -> list[dict[str, Any]]:
    """Remove duplicate award records.

    Deduplication uses Award ID as the primary key. If the same
    Award ID appears multiple times (e.g., from multiple sources),
    the version with the higher award amount is kept.

    Args:
        awards: List of award dicts.
        key_fields: Fields to use as deduplication key. Defaults to ['Award ID'].
        prefer_higher_amount: If True, keep record with higher award amount.

    Returns:
        Deduplicated list of awards.
    """
    if key_fields is None:
        key_fields = ["Award ID"]

    seen: dict[str, dict[str, Any]] = {}
    duplicates = 0

    for award in awards:
        key = tuple(str(award.get(f, "")) for f in key_fields)
        key_str = "|".join(key)

        if key_str in seen:
            duplicates += 1
            if prefer_higher_amount:
                existing_amount = float(seen[key_str].get("Award Amount") or 0)
                new_amount = float(award.get("Award Amount") or 0)
                if new_amount > existing_amount:
                    seen[key_str] = award
        else:
            seen[key_str] = award

    result = list(seen.values())
    if duplicates > 0:
        logger.info(f"Dedupe: removed {duplicates} duplicate awards ({len(awards)} → {len(result)})")

    return result


def deduplicate_by_uei_and_date(
    awards: list[dict[str, Any]],
    amount_tolerance: float = 0.01,
) -> list[dict[str, Any]]:
    """Secondary deduplication by (UEI, start_date, amount).

    Catches cases where the same physical contract appears with
    different internal IDs (e.g., modifications treated as new awards).

    Args:
        awards: Award records (should already be primary-deduped).
        amount_tolerance: Fraction tolerance for amount comparison.

    Returns:
        Further deduplicated award list.
    """
    seen: dict[str, dict[str, Any]] = {}
    skipped = 0

    for award in awards:
        uei = award.get("Recipient UEI") or award.get("recipient_uei", "")
        start = award.get("Start Date") or ""
        amount = float(award.get("Award Amount") or 0)
        agency = award.get("Awarding Agency", "")

        if not uei:
            # Can't dedupe without UEI — keep it
            key = f"nouei_{award.get('Award ID', id(award))}"
        else:
            # Round amount to nearest 1k for fuzzy matching
            rounded_amount = round(amount / 1000) * 1000
            key = f"{uei}|{start}|{rounded_amount}|{agency}"

        if key in seen:
            skipped += 1
        else:
            seen[key] = award

    if skipped > 0:
        logger.info(f"Dedupe (UEI+date): removed {skipped} near-duplicate awards")

    return list(seen.values())
