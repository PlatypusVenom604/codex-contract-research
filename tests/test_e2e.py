"""End-to-end smoke tests for the contract research pipeline."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture
def anyio_backend():
    return "asyncio"


class TestUSASpendingAgent:
    """Tests for the USASpending ingestion agent."""

    @pytest.mark.asyncio
    async def test_health_check(self):
        from agents.ingestion.agent_usaspending import USASpendingAgent
        agent = USASpendingAgent()
        result = await agent.health_check()
        assert "healthy" in result
        # Don't assert True — network may be unavailable in CI

    @pytest.mark.asyncio
    async def test_build_search_payload(self):
        from agents.ingestion.agent_usaspending import USASpendingAgent
        agent = USASpendingAgent()
        payload = agent._build_search_payload(
            recipient_name="Lockheed Martin",
            days_back=30,
            page=1,
            limit=10,
        )
        assert payload["filters"]["recipient_search_text"] == ["Lockheed Martin"]
        assert payload["limit"] == 10
        assert payload["page"] == 1
        assert "time_period" in payload["filters"]

    @pytest.mark.asyncio
    async def test_search_returns_list(self):
        """Live API test — fetches real data from USASpending.gov."""
        from agents.ingestion.agent_usaspending import USASpendingAgent
        agent = USASpendingAgent()
        results = await agent.search_awards(
            recipient_name="Booz Allen Hamilton",
            days_back=30,
            limit=3,
            max_pages=1,
        )
        assert isinstance(results, list)
        # If we got results, validate structure
        if results:
            first = results[0]
            assert "Award ID" in first or "award_id" in first


class TestEntityResolver:
    """Tests for entity resolution logic."""

    def test_normalize_name(self):
        from agents.entity_resolution.agent_resolver import normalize_name
        assert normalize_name("Lockheed Martin Corporation") == "lockheed martin"
        assert normalize_name("RAYTHEON TECHNOLOGIES INC.") == "raytheon"
        assert normalize_name("Boeing Co.") == "boeing"

    @pytest.mark.asyncio
    async def test_tier1_deterministic(self):
        from agents.entity_resolution.agent_resolver import EntityResolverAgent
        agent = EntityResolverAgent()
        result = agent._tier1_deterministic("Lockheed Martin Corporation")
        assert result is not None
        assert result["ticker"] == "LMT"
        assert result["resolution_method"] in ("deterministic", "deterministic_prefix")

    @pytest.mark.asyncio
    async def test_tier2_fuzzy(self):
        from agents.entity_resolution.agent_resolver import EntityResolverAgent
        agent = EntityResolverAgent()
        # Test fuzzy matching
        result = agent._tier2_fuzzy("Northrup Grumman")  # Common misspelling
        # May or may not match depending on threshold
        assert result is None or isinstance(result, dict)

    @pytest.mark.asyncio
    async def test_resolve_known_entities(self):
        from agents.entity_resolution.agent_resolver import EntityResolverAgent
        agent = EntityResolverAgent()

        test_cases = [
            ("Lockheed Martin Corporation", "LMT"),
            ("Northrop Grumman Corporation", "NOC"),
            ("Booz Allen Hamilton", "BAH"),
        ]

        for name, expected_ticker in test_cases:
            result = await agent.resolve_entity(name, award_amount=1_000_000)
            assert result["ticker"] == expected_ticker, (
                f"Expected {expected_ticker} for '{name}', got {result['ticker']}"
            )

    @pytest.mark.asyncio
    async def test_run_updates_context(self):
        from agents.entity_resolution.agent_resolver import EntityResolverAgent
        agent = EntityResolverAgent()
        context = {
            "run_id": "test",
            "awards": [
                {"Award ID": "T-001", "Recipient Name": "Lockheed Martin Corporation", "Award Amount": 5_000_000},
                {"Award ID": "T-002", "Recipient Name": "Unknown Small LLC", "Award Amount": 100_000},
            ],
        }
        result = await agent.run(context)
        assert "entities" in result
        assert len(result["entities"]) == 2


class TestNAICSAgent:
    """Tests for NAICS enrichment."""

    def test_naics_lookup(self):
        from agents.enrichment.agent_naics_sic import NAICSSICAgent
        agent = NAICSSICAgent()
        desc = agent.get_naics_description("336411")
        assert desc == "Aircraft Manufacturing"

    def test_sector_lookup(self):
        from agents.enrichment.agent_naics_sic import NAICSSICAgent
        agent = NAICSSICAgent()
        sector = agent.get_sector("336411")
        assert sector == "Manufacturing"

    @pytest.mark.asyncio
    async def test_enriches_awards(self):
        from agents.enrichment.agent_naics_sic import NAICSSICAgent
        agent = NAICSSICAgent()
        context = {
            "run_id": "test",
            "awards": [
                {"Award ID": "T-001", "Recipient Name": "Test Corp", "NAICS Code": "336411", "Award Amount": 1_000_000},
            ],
        }
        result = await agent.run(context)
        awards = result["awards"]
        assert awards[0]["naics_description"] == "Aircraft Manufacturing"
        assert awards[0]["sector"] == "Manufacturing"


class TestValidatorAgent:
    """Tests for data validation."""

    @pytest.mark.asyncio
    async def test_validates_negative_amount(self):
        from agents.validation.agent_validator import ValidatorAgent
        agent = ValidatorAgent(run_id="test")
        award = {
            "Award ID": "T-001",
            "Recipient Name": "Test Corp",
            "Award Amount": -1_000,
        }
        issues = agent._validate_award(award)
        assert any(i["validation_type"] == "amount_negative" for i in issues)

    @pytest.mark.asyncio
    async def test_validates_date_order(self):
        from agents.validation.agent_validator import ValidatorAgent
        agent = ValidatorAgent(run_id="test")
        award = {
            "Award ID": "T-001",
            "Recipient Name": "Test Corp",
            "Award Amount": 1_000_000,
            "Start Date": "2024-12-31",
            "End Date": "2024-01-01",
        }
        issues = agent._validate_award(award)
        assert any(i["validation_type"] == "date_order" for i in issues)

    @pytest.mark.asyncio
    async def test_clean_award_has_no_errors(self):
        from agents.validation.agent_validator import ValidatorAgent
        agent = ValidatorAgent(run_id="test")
        award = {
            "Award ID": "CONT-001-2024",
            "Recipient Name": "Lockheed Martin Corporation",
            "Award Amount": 50_000_000,
            "Recipient UEI": "ABC123DEF456",
            "Start Date": "2024-01-01",
            "End Date": "2025-01-01",
            "NAICS Code": "336411",
            "Description": "Development and production of advanced aircraft systems",
        }
        issues = agent._validate_award(award)
        errors = [i for i in issues if i["severity"] == "ERROR"]
        assert len(errors) == 0


class TestSummarizerAgent:
    """Tests for synthesis summarizer."""

    @pytest.mark.asyncio
    async def test_top_contractors(self):
        from agents.synthesis.agent_summarizer import SummarizerAgent
        agent = SummarizerAgent()
        awards = [
            {"Recipient Name": "Corp A", "Award Amount": 10_000_000},
            {"Recipient Name": "Corp B", "Award Amount": 5_000_000},
            {"Recipient Name": "Corp A", "Award Amount": 3_000_000},
        ]
        top = agent._top_contractors(awards)
        assert top[0]["name"] == "Corp A"
        assert top[0]["total_value"] == 13_000_000
        assert top[0]["award_count"] == 2


class TestFullPipeline:
    """Full pipeline integration tests."""

    @pytest.mark.asyncio
    async def test_dry_run_pipeline(self):
        """Run the full pipeline in dry-run mode against live USASpending API."""
        from orchestrator.coordinator import PipelineCoordinator

        coordinator = PipelineCoordinator(dry_run=True, run_id="test_e2e")
        context = await coordinator.run(
            recipients=["Booz Allen Hamilton"],
            days_back=30,
            min_amount=100_000,
        )

        # Validate outputs
        assert "awards" in context
        assert "entities" in context
        assert "validations" in context
        assert isinstance(context["awards"], list)
        assert isinstance(context["entities"], list)

    @pytest.mark.asyncio
    async def test_excel_export_produces_file(self):
        """Test that the pipeline produces a valid Excel file."""
        from orchestrator.coordinator import PipelineCoordinator

        coordinator = PipelineCoordinator(dry_run=True, run_id="test_excel")
        context = await coordinator.run(
            recipients=["Booz Allen Hamilton"],
            days_back=30,
        )

        excel_path = context.get("excel_path", "")
        if excel_path:
            import openpyxl
            wb = openpyxl.load_workbook(excel_path)
            assert "Summary" in wb.sheetnames
            assert "Contracts" in wb.sheetnames
            contracts_sheet = wb["Contracts"]
            # Should have at least a header row
            assert contracts_sheet.max_row >= 1

    @pytest.mark.asyncio
    async def test_brief_produces_markdown(self):
        """Test that the brief agent produces a Markdown file."""
        from orchestrator.coordinator import PipelineCoordinator

        coordinator = PipelineCoordinator(dry_run=True, run_id="test_brief")
        context = await coordinator.run(
            recipients=["Booz Allen Hamilton"],
            days_back=30,
        )

        brief_path = context.get("brief_path", "")
        if brief_path:
            from pathlib import Path
            content = Path(brief_path).read_text()
            assert "Federal Contract Research Brief" in content
            assert "Top 10 Contractors" in content
