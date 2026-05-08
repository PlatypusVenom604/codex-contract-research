"""NAICS/SIC code enrichment agent.

Maps NAICS codes to descriptions and SIC codes for sector analysis.
Uses a bundled reference table — no external API required.
"""
from __future__ import annotations

from typing import Any

from loguru import logger

from agents.base_agent import BaseAgent

# Abbreviated NAICS → description mapping for defense/gov sectors
NAICS_DESCRIPTIONS: dict[str, str] = {
    "336411": "Aircraft Manufacturing",
    "336413": "Other Aircraft Parts and Auxiliary Equipment Manufacturing",
    "336414": "Guided Missile and Space Vehicle Manufacturing",
    "336415": "Guided Missile and Space Vehicle Propulsion Unit and Propulsion Unit Parts Manufacturing",
    "336419": "Other Guided Missile and Space Vehicle Parts and Auxiliary Equipment Manufacturing",
    "336992": "Military Armored Vehicle, Tank, and Tank Component Manufacturing",
    "541330": "Engineering Services",
    "541511": "Custom Computer Programming Services",
    "541512": "Computer Systems Design Services",
    "541519": "Other Computer Related Services",
    "541611": "Administrative Management and General Management Consulting Services",
    "541690": "Other Scientific and Technical Consulting Services",
    "541712": "Research and Development in the Physical, Engineering, and Life Sciences",
    "541713": "Research and Development in Nanotechnology",
    "541714": "Research and Development in Biotechnology",
    "541715": "Research and Development in the Physical, Engineering, and Life Sciences (except Nanotechnology and Biotechnology)",
    "541720": "Research and Development in the Social Sciences and Humanities",
    "561210": "Facilities Support Services",
    "561320": "Temporary Staffing Services",
    "611430": "Professional and Management Development Training",
    "237990": "Other Heavy and Civil Engineering Construction",
    "332994": "Small Arms, Ordnance, and Ordnance Accessories Manufacturing",
    "334511": "Search, Detection, Navigation, Guidance, Aeronautical Systems, and Instruments Manufacturing",
    "334516": "Analytical Laboratory Instrument Manufacturing",
    "335931": "Current-Carrying Wiring Device Manufacturing",
    "336120": "Heavy Duty Truck Manufacturing",
    "517110": "Wired Telecommunications Carriers",
    "517312": "Wireless Telecommunications Carriers",
    "518210": "Data Processing, Hosting, and Related Services",
    "519190": "All Other Information Services",
    "521110": "Monetary Authorities-Central Bank",
    "523110": "Investment Banking and Securities Dealing",
    "523920": "Portfolio Management",
    "524114": "Direct Health and Medical Insurance Carriers",
    "541110": "Offices of Lawyers",
    "541213": "Tax Preparation Services",
    "541214": "Payroll Services",
    "541310": "Architectural Services",
    "541340": "Drafting Services",
    "541350": "Building Inspection Services",
    "541380": "Testing Laboratories",
    "541410": "Interior Design Services",
    "541430": "Graphic Design Services",
    "541490": "Other Specialized Design Services",
    "541613": "Marketing Consulting Services",
    "541614": "Process, Physical Distribution, and Logistics Consulting Services",
    "541618": "Other Management Consulting Services",
    "541620": "Environmental Consulting Services",
    "541711": "Research and Development in Biotechnology (except Nanobiotechnology)",
    "561110": "Office Administrative Services",
    "561990": "All Other Support Services",
    "621111": "Offices of Physicians (except Mental Health Specialists)",
    "622110": "General Medical and Surgical Hospitals",
    "928110": "National Security",
    "928120": "International Affairs",
    "999999": "Unknown/Multiple Industry",
}

# NAICS 2-digit sector → sector name
NAICS_SECTORS: dict[str, str] = {
    "11": "Agriculture",
    "21": "Mining",
    "22": "Utilities",
    "23": "Construction",
    "31": "Manufacturing",
    "32": "Manufacturing",
    "33": "Manufacturing",
    "42": "Wholesale Trade",
    "44": "Retail Trade",
    "45": "Retail Trade",
    "48": "Transportation",
    "49": "Transportation",
    "51": "Information",
    "52": "Finance and Insurance",
    "53": "Real Estate",
    "54": "Professional Services",
    "55": "Management of Companies",
    "56": "Administrative Services",
    "61": "Educational Services",
    "62": "Health Care",
    "71": "Arts and Entertainment",
    "72": "Accommodation and Food",
    "81": "Other Services",
    "92": "Public Administration",
    "99": "Unknown",
}


class NAICSSICAgent(BaseAgent):
    """Enriches awards with NAICS descriptions and sector classifications.

    Uses a bundled reference table — no external API or authentication required.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(name="NAICSSICAgent", **kwargs)

    def get_naics_description(self, naics_code: str) -> str:
        """Look up NAICS code description.

        Args:
            naics_code: 6-digit NAICS code string.

        Returns:
            Human-readable description or generic sector name.
        """
        if not naics_code:
            return "Unknown"
        code = str(naics_code).strip()
        # Try exact 6-digit match
        if code in NAICS_DESCRIPTIONS:
            return NAICS_DESCRIPTIONS[code]
        # Try 5-digit prefix
        if code[:5] in NAICS_DESCRIPTIONS:
            return NAICS_DESCRIPTIONS[code[:5]]
        # Fall back to sector
        sector = NAICS_SECTORS.get(code[:2], "Unknown Sector")
        return f"{sector} (NAICS {code})"

    def get_sector(self, naics_code: str) -> str:
        """Get top-level sector for a NAICS code.

        Args:
            naics_code: NAICS code string.

        Returns:
            Sector name string.
        """
        if not naics_code:
            return "Unknown"
        return NAICS_SECTORS.get(str(naics_code)[:2], "Unknown")

    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Enrich awards with NAICS descriptions and sector labels.

        Args:
            context: Pipeline context with 'awards'.

        Returns:
            Context with awards updated with 'naics_description' and 'sector'.
        """
        awards = context.get("awards", [])
        enriched = 0

        for award in awards:
            # USASpending returns NAICS as a nested object {"code": "...", "description": "..."}
            # when the flat "NAICS Code" field is None
            naics = award.get("NAICS Code")
            if not naics:
                naics_obj = award.get("NAICS")
                if isinstance(naics_obj, dict):
                    naics = naics_obj.get("code")
                    # Pre-populate description from API if available
                    if naics_obj.get("description") and not award.get("naics_description"):
                        award["naics_description"] = naics_obj["description"].title()
            naics = naics or award.get("naics_code", "")

            if naics:
                naics_str = str(naics).strip()
                award["naics_code_resolved"] = naics_str
                if not award.get("naics_description"):
                    award["naics_description"] = self.get_naics_description(naics_str)
                award["sector"] = self.get_sector(naics_str)
                enriched += 1
            else:
                award["naics_description"] = award.get("naics_description", "Unknown")
                award["sector"] = "Unknown"

        logger.info(f"NAICSSICAgent: enriched {enriched}/{len(awards)} awards with NAICS data")
        context["awards"] = awards

        # Build sector summary
        sector_totals: dict[str, float] = {}
        for award in awards:
            sector = award.get("sector", "Unknown")
            amount = float(award.get("Award Amount") or 0)
            sector_totals[sector] = sector_totals.get(sector, 0) + amount

        context["sector_summary"] = sector_totals
        return context

    async def health_check(self) -> dict[str, Any]:
        desc = self.get_naics_description("336411")
        return {
            "healthy": desc == "Aircraft Manufacturing",
            "agent": self.name,
            "naics_codes_loaded": len(NAICS_DESCRIPTIONS),
        }
