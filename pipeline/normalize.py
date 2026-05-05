"""Data normalization utilities for award records."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any


def normalize_award_amount(value: Any) -> float:
    """Parse and normalize an award amount to float.

    Args:
        value: Raw amount value (string, int, float, or None).

    Returns:
        Float value, or 0.0 if unparseable.
    """
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    # Remove currency symbols and commas
    cleaned = re.sub(r"[\$,\s]", "", str(value))
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def normalize_date(value: Any) -> str | None:
    """Parse and normalize a date to ISO 8601 format.

    Args:
        value: Raw date value (string, date, or None).

    Returns:
        ISO date string (YYYY-MM-DD) or None.
    """
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    # ISO format
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    # MM/DD/YYYY
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if m:
        month, day, year = m.groups()
        return f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    return text[:10] if len(text) >= 10 else None


def normalize_company_name(name: str) -> str:
    """Normalize a company name for consistent display.

    Strips leading/trailing whitespace, normalizes Unicode,
    and title-cases if ALL_CAPS.

    Args:
        name: Raw company name.

    Returns:
        Normalized display name.
    """
    if not name:
        return ""
    # Unicode normalization
    text = unicodedata.normalize("NFKC", name).strip()
    # If all uppercase, title case it
    if text.isupper() and len(text) > 3:
        text = text.title()
    return text


def normalize_uei(uei: Any) -> str | None:
    """Normalize a UEI identifier.

    Args:
        uei: Raw UEI value.

    Returns:
        Uppercase 12-character UEI or None if invalid.
    """
    if not uei:
        return None
    cleaned = re.sub(r"\s", "", str(uei)).upper()
    if len(cleaned) == 12 and cleaned.isalnum():
        return cleaned
    return None


def normalize_naics(naics: Any) -> str | None:
    """Normalize a NAICS code.

    Args:
        naics: Raw NAICS value.

    Returns:
        4-6 digit NAICS string or None.
    """
    if not naics:
        return None
    cleaned = re.sub(r"\D", "", str(naics))
    if 4 <= len(cleaned) <= 6:
        return cleaned
    return None


def normalize_award(award: dict[str, Any]) -> dict[str, Any]:
    """Apply all normalization transforms to an award record.

    Args:
        award: Raw award dict from API.

    Returns:
        Normalized award dict.
    """
    result = dict(award)

    # Amount
    result["Award Amount"] = normalize_award_amount(award.get("Award Amount"))

    # Dates
    result["Start Date"] = normalize_date(award.get("Start Date"))
    result["End Date"] = normalize_date(award.get("End Date"))

    # Names
    name = award.get("Recipient Name") or award.get("recipient_name", "")
    result["Recipient Name"] = normalize_company_name(name)

    # UEI
    uei = award.get("Recipient UEI") or award.get("recipient_uei")
    normalized_uei = normalize_uei(uei)
    if normalized_uei:
        result["Recipient UEI"] = normalized_uei

    # NAICS
    naics = award.get("NAICS Code") or award.get("naics_code")
    normalized_naics = normalize_naics(naics)
    if normalized_naics:
        result["NAICS Code"] = normalized_naics

    return result


def normalize_awards(awards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize a list of award records.

    Args:
        awards: List of raw award dicts.

    Returns:
        List of normalized award dicts.
    """
    return [normalize_award(a) for a in awards]
