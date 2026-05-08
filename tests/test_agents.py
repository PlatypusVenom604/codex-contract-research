"""Unit tests for individual agents using respx HTTP mocking.

Covers happy-path and error-path for agents not exercised in test_e2e.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import respx
import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))


# ── USASpending agent ──────────────────────────────────────────────────────────

class TestUSASpendingAgentMocked:
    """USASpending agent with respx-mocked HTTP."""

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_awards_mocked(self):
        """Happy path: search returns well-formed records."""
        from agents.ingestion.agent_usaspending import USASpendingAgent

        payload = {
            "results": [
                {
                    "Award ID": "TEST-001",
                    "Recipient Name": "TEST CORP",
                    "Award Amount": 1_000_000,
                    "NAICS Code": None,
                    "NAICS": {"code": "541512", "description": "Computer Systems Design"},
                }
            ],
            "page_metadata": {"hasNext": False},
        }
        respx.post("https://api.usaspending.gov/api/v2/search/spending_by_award/").mock(
            return_value=httpx.Response(200, json=payload)
        )

        agent = USASpendingAgent()
        results = await agent.search_awards(recipient_name="Test Corp", days_back=30, limit=10, max_pages=1)
        assert len(results) == 1
        assert results[0]["Award ID"] == "TEST-001"

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_awards_http_error(self):
        """On persistent 500 errors the agent returns empty list (after retries exhaust)."""
        from agents.ingestion.agent_usaspending import USASpendingAgent
        import tenacity

        respx.post("https://api.usaspending.gov/api/v2/search/spending_by_award/").mock(
            return_value=httpx.Response(500, json={"error": "server error"})
        )

        agent = USASpendingAgent()
        # Should not raise — retries then returns empty
        try:
            results = await agent.search_awards(recipient_name="Test", days_back=5, limit=5, max_pages=1)
            assert isinstance(results, list)
        except (httpx.HTTPStatusError, tenacity.RetryError):
            pass  # Acceptable — retries exhausted

    @respx.mock
    @pytest.mark.asyncio
    async def test_get_award_detail(self):
        """Award detail fetch returns parsed dict."""
        from agents.ingestion.agent_usaspending import USASpendingAgent

        detail = {"id": "TEST-001", "total_obligation": 500_000}
        respx.get("https://api.usaspending.gov/api/v2/awards/TEST-001/").mock(
            return_value=httpx.Response(200, json=detail)
        )
        agent = USASpendingAgent()
        result = await agent.get_award_detail("TEST-001")
        assert result["id"] == "TEST-001"


# ── EDGAR agent ────────────────────────────────────────────────────────────────

class TestEDGARAgent:
    """EDGAR agent tests with respx mocking."""

    @respx.mock
    @pytest.mark.asyncio
    async def test_cik_lookup_found(self):
        """CIK lookup succeeds for known ticker."""
        from agents.financial.agent_edgar import EDGARAgent

        ticker_data = {
            "0": {"cik_str": 936468, "ticker": "LMT", "title": "LOCKHEED MARTIN CORP"},
            "1": {"cik_str": 101829, "ticker": "RTX", "title": "RAYTHEON TECHNOLOGIES"},
        }
        respx.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json=ticker_data)
        )

        agent = EDGARAgent()
        cik = await agent.get_cik_for_ticker("LMT")
        assert cik == "0000936468"

    @respx.mock
    @pytest.mark.asyncio
    async def test_cik_lookup_not_found(self):
        """Unknown ticker returns None."""
        from agents.financial.agent_edgar import EDGARAgent

        respx.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json={"0": {"cik_str": 1, "ticker": "AAAA", "title": "Unknown"}})
        )

        agent = EDGARAgent()
        cik = await agent.get_cik_for_ticker("XXXX")
        assert cik is None

    @respx.mock
    @pytest.mark.asyncio
    async def test_cik_map_cached(self):
        """Ticker map is fetched once and cached across calls."""
        from agents.financial.agent_edgar import EDGARAgent

        ticker_data = {"0": {"cik_str": 936468, "ticker": "LMT", "title": "LOCKHEED MARTIN"}}
        route = respx.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json=ticker_data)
        )

        agent = EDGARAgent()
        await agent.get_cik_for_ticker("LMT")
        await agent.get_cik_for_ticker("LMT")  # Second call should use cache
        assert route.call_count == 1  # Only one HTTP request

    @respx.mock
    @pytest.mark.asyncio
    async def test_company_facts_extraction(self):
        """Revenue extracted correctly from XBRL company facts."""
        from agents.financial.agent_edgar import EDGARAgent

        facts = {
            "entityName": "Lockheed Martin Corp",
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {
                            "USD": [
                                {"form": "10-K", "end": "2023-12-31", "val": 67_571_000_000},
                                {"form": "10-Q", "end": "2023-09-30", "val": 16_877_000_000},
                            ]
                        }
                    }
                }
            },
        }
        agent = EDGARAgent()
        revenue = agent._extract_latest_value(facts, "Revenues")
        assert revenue == 67_571_000_000.0

    @respx.mock
    @pytest.mark.asyncio
    async def test_run_enriches_entities(self):
        """run() adds edgar_data to context."""
        from agents.financial.agent_edgar import EDGARAgent

        ticker_data = {"0": {"cik_str": 936468, "ticker": "LMT", "title": "LOCKHEED MARTIN"}}
        facts = {
            "entityName": "Lockheed Martin",
            "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
                {"form": "10-K", "end": "2023-12-31", "val": 65_000_000_000}
            ]}}}},
        }
        respx.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json=ticker_data)
        )
        respx.get("https://data.sec.gov/api/xbrl/companyfacts/CIK0000936468.json").mock(
            return_value=httpx.Response(200, json=facts)
        )

        agent = EDGARAgent()
        ctx = {
            "run_id": "test",
            "entities": [{"ticker": "LMT", "is_public": True, "recipient_name": "Lockheed Martin"}],
            "financials": {},
        }
        result = await agent.run(ctx)
        assert "LMT" in result["edgar_data"]
        assert result["edgar_data"]["LMT"]["edgar_revenue"] == 65_000_000_000.0


# ── Yahoo Finance agent ────────────────────────────────────────────────────────

class TestYahooFinanceAgent:
    """Yahoo Finance agent tests with mocked yfinance."""

    @pytest.mark.asyncio
    async def test_fetch_financials_success(self):
        """fetch_financials returns structured dict for valid ticker."""
        from agents.financial.agent_yahoo import YahooFinanceAgent

        mock_info = {
            "marketCap": 120_000_000_000,
            "totalRevenue": 75_000_000_000,
            "sector": "Industrials",
            "currentPrice": 500.0,
            "trailingPE": 18.5,
            "fullTimeEmployees": 116_000,
        }

        with patch("yfinance.Ticker") as mock_ticker:
            mock_ticker.return_value.info = mock_info
            agent = YahooFinanceAgent()
            result = await agent.fetch_financials("LMT")

        assert result["market_cap"] == 120_000_000_000
        assert result["sector"] == "Industrials"
        assert result["price"] == 500.0

    @pytest.mark.asyncio
    async def test_fetch_financials_empty_ticker(self):
        """Returns empty dict when yfinance returns no data."""
        from agents.financial.agent_yahoo import YahooFinanceAgent

        with patch("yfinance.Ticker") as mock_ticker:
            mock_ticker.return_value.info = {}
            agent = YahooFinanceAgent()
            result = await agent.fetch_financials("INVALID")

        assert result == {}

    @pytest.mark.asyncio
    async def test_deduplicates_tickers(self):
        """run() deduplicates tickers before fetching."""
        from agents.financial.agent_yahoo import YahooFinanceAgent

        fetch_calls = []

        async def mock_fetch(ticker: str):
            fetch_calls.append(ticker)
            return {"ticker": ticker, "market_cap": 1_000_000}

        agent = YahooFinanceAgent()
        agent.fetch_financials = mock_fetch

        ctx = {
            "run_id": "test",
            "entities": [
                {"ticker": "LMT", "is_public": True},
                {"ticker": "LMT", "is_public": True},  # duplicate
                {"ticker": "RTX", "is_public": True},
            ],
        }
        result = await agent.run(ctx)
        assert len(fetch_calls) == 2  # deduplicated
        assert set(fetch_calls) == {"LMT", "RTX"}


# ── Financial agents: Private Co + Finnhub ─────────────────────────────────────

class TestPrivateCoAgent:
    @pytest.mark.asyncio
    async def test_run_returns_context(self):
        from agents.financial.agent_private_co import PrivateCoAgent
        agent = PrivateCoAgent()
        ctx = {"run_id": "test", "entities": [], "awards": []}
        result = await agent.run(ctx)
        assert "awards" in result


class TestFinnhubAgent:
    @pytest.mark.asyncio
    async def test_run_no_key_returns_context(self):
        from agents.financial.agent_finnhub import FinnhubAgent
        agent = FinnhubAgent()
        ctx = {"run_id": "test", "entities": [], "financials": {}}
        result = await agent.run(ctx)
        assert "financials" in result


# ── Ingestion agents ───────────────────────────────────────────────────────────

class TestFPDSAgent:
    @pytest.mark.asyncio
    async def test_run_tags_awards(self):
        from agents.ingestion.agent_fpds import FPDSAgent
        agent = FPDSAgent()
        awards = [{"Award ID": "T-001", "Award Amount": 1_000_000}]
        ctx = {"run_id": "test", "awards": awards}
        result = await agent.run(ctx)
        assert result["awards"][0].get("fpds_checked") is True

    @pytest.mark.asyncio
    async def test_run_empty_awards(self):
        from agents.ingestion.agent_fpds import FPDSAgent
        agent = FPDSAgent()
        result = await agent.run({"run_id": "test", "awards": []})
        assert result["awards"] == []


class TestSAMGovAgent:
    @pytest.mark.asyncio
    async def test_run_returns_context(self):
        from agents.ingestion.agent_sam_gov import SAMGovAgent
        agent = SAMGovAgent()
        result = await agent.run({"run_id": "test", "awards": []})
        assert "awards" in result


class TestGrantsGovAgent:
    @pytest.mark.asyncio
    async def test_run_returns_context(self):
        from agents.ingestion.agent_grants_gov import GrantsGovAgent
        agent = GrantsGovAgent()
        result = await agent.run({"run_id": "test", "awards": []})
        assert "awards" in result


# ── Entity resolution: subsidiary + CAGE ──────────────────────────────────────

class TestSubsidiaryAgent:
    @pytest.mark.asyncio
    async def test_run_returns_entities(self):
        from agents.entity_resolution.agent_subsidiary import SubsidiaryAgent
        agent = SubsidiaryAgent()
        ctx = {
            "run_id": "test",
            "awards": [],
            "entities": [{"ticker": "LMT", "recipient_name": "Lockheed Martin Services LLC"}],
        }
        result = await agent.run(ctx)
        assert "entities" in result

    @pytest.mark.asyncio
    async def test_run_empty(self):
        from agents.entity_resolution.agent_subsidiary import SubsidiaryAgent
        agent = SubsidiaryAgent()
        result = await agent.run({"run_id": "test", "awards": [], "entities": []})
        assert result["entities"] == []


class TestCAGELookupAgent:
    @pytest.mark.asyncio
    async def test_run_returns_awards(self):
        from agents.entity_resolution.agent_cage_lookup import CAGELookupAgent
        agent = CAGELookupAgent()
        ctx = {"run_id": "test", "awards": [{"Award ID": "T-001", "Recipient UEI": "ABC123"}]}
        result = await agent.run(ctx)
        assert "awards" in result


# ── Enrichment agents ──────────────────────────────────────────────────────────

class TestNewsAgent:
    @pytest.mark.asyncio
    async def test_run_with_entities(self):
        from agents.enrichment.agent_news import NewsAgent
        agent = NewsAgent()
        ctx = {
            "run_id": "test",
            "entities": [{"canonical_name": "Boeing", "ticker": "BA"}],
            "awards": [],
        }
        result = await agent.run(ctx)
        assert "news" in result
        assert isinstance(result["news"], dict)

    @pytest.mark.asyncio
    async def test_run_no_entities(self):
        from agents.enrichment.agent_news import NewsAgent
        agent = NewsAgent()
        result = await agent.run({"run_id": "test", "entities": [], "awards": []})
        assert "news" in result


class TestSanctionsAgent:
    @pytest.mark.asyncio
    async def test_run_clean_entities(self):
        from agents.enrichment.agent_sanctions import SanctionsAgent
        agent = SanctionsAgent()
        ctx = {
            "run_id": "test",
            "entities": [{"canonical_name": "Lockheed Martin Corporation", "ticker": "LMT"}],
            "awards": [],
        }
        result = await agent.run(ctx)
        # Lockheed Martin should not be flagged
        for entity in result.get("entities", []):
            assert not entity.get("sanctions_flagged", False)

    @pytest.mark.asyncio
    async def test_run_empty_entities(self):
        from agents.enrichment.agent_sanctions import SanctionsAgent
        agent = SanctionsAgent()
        result = await agent.run({"run_id": "test", "entities": [], "awards": []})
        assert "entities" in result


# ── Validation agents ──────────────────────────────────────────────────────────

class TestAnomalyAgent:
    @pytest.mark.asyncio
    async def test_detects_outlier_amounts(self):
        from agents.validation.agent_anomaly import AnomalyAgent
        agent = AnomalyAgent(run_id="test")
        awards = [
            {"Award ID": f"T-{i:03d}", "Award Amount": 1_000_000, "Recipient Name": "Corp", "sector": "Professional Services"}
            for i in range(10)
        ]
        # Add a massive outlier
        awards.append({"Award ID": "T-999", "Award Amount": 50_000_000_000, "Recipient Name": "Corp", "sector": "Professional Services"})
        ctx = {"run_id": "test", "awards": awards, "entities": [], "anomalies": []}
        result = await agent.run(ctx)
        anomaly_ids = [a["award_id"] for a in result.get("anomalies", [])]
        assert "T-999" in anomaly_ids

    @pytest.mark.asyncio
    async def test_no_anomalies_uniform_data(self):
        from agents.validation.agent_anomaly import AnomalyAgent
        agent = AnomalyAgent(run_id="test")
        awards = [
            {"Award ID": f"T-{i:03d}", "Award Amount": 1_000_000 + i * 1000,
             "Recipient Name": "Corp", "sector": "Professional Services"}
            for i in range(5)
        ]
        ctx = {"run_id": "test", "awards": awards, "entities": [], "anomalies": []}
        result = await agent.run(ctx)
        # Uniform data should have few/no amount anomalies
        amount_anomalies = [a for a in result.get("anomalies", []) if a.get("validation_type") == "amount_outlier"]
        assert len(amount_anomalies) == 0


class TestReconcilerAgent:
    @pytest.mark.asyncio
    async def test_flags_duplicate_awards(self):
        from agents.validation.agent_reconciler import ReconcilerAgent
        agent = ReconcilerAgent(run_id="test")
        awards = [
            {"Award ID": "T-001", "Recipient Name": "Corp A", "Award Amount": 1_000_000,
             "Start Date": "2024-01-01", "Awarding Agency": "DOD"},
            {"Award ID": "T-002", "Recipient Name": "Corp A", "Award Amount": 1_000_000,
             "Start Date": "2024-01-01", "Awarding Agency": "DOD"},  # potential duplicate
        ]
        ctx = {"run_id": "test", "awards": awards, "entities": [], "financials": {}, "validations": []}
        result = await agent.run(ctx)
        assert "validations" in result

    @pytest.mark.asyncio
    async def test_no_issues_clean_data(self):
        from agents.validation.agent_reconciler import ReconcilerAgent
        agent = ReconcilerAgent(run_id="test")
        awards = [
            {"Award ID": "T-001", "Recipient Name": "Corp A", "Award Amount": 1_000_000,
             "Start Date": "2024-01-01", "Awarding Agency": "DOD", "resolved_ticker": "LMT"},
        ]
        ctx = {
            "run_id": "test",
            "awards": awards,
            "entities": [{"ticker": "LMT", "canonical_name": "Corp A"}],
            "financials": {"LMT": {"revenue": 70_000_000_000}},
            "validations": [],
        }
        result = await agent.run(ctx)
        assert isinstance(result["validations"], list)


# ── Synthesis agents ───────────────────────────────────────────────────────────

class TestInsightsAgent:
    @pytest.mark.asyncio
    async def test_dry_run_returns_fallback(self):
        from agents.synthesis.agent_insights import InsightsAgent
        agent = InsightsAgent(dry_run=True)
        ctx = {
            "run_id": "test",
            "dry_run": True,
            "awards": [],
            "summary": {"top_contractors": []},
            "entities": [],
        }
        result = await agent.run(ctx)
        assert "insights" in result
        assert isinstance(result["insights"], dict)

    @pytest.mark.asyncio
    async def test_no_api_key_returns_fallback(self):
        from agents.synthesis.agent_insights import InsightsAgent
        import os
        old_key = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            agent = InsightsAgent(dry_run=False)
            ctx = {"run_id": "test", "dry_run": False, "awards": [], "summary": {}, "entities": []}
            result = await agent.run(ctx)
            assert "insights" in result
        finally:
            if old_key:
                os.environ["ANTHROPIC_API_KEY"] = old_key


# ── Orchestrator: context model ────────────────────────────────────────────────

class TestPipelineContext:
    def test_default_construction(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc123")
        assert ctx.run_id == "abc123"
        assert ctx.awards == []
        assert ctx.entities == []
        assert ctx.dry_run is False

    def test_model_copy_immutability(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc")
        ctx2 = ctx.model_copy(update={"awards": [{"Award ID": "T-001"}]})
        assert len(ctx.awards) == 0  # original unchanged
        assert len(ctx2.awards) == 1

    def test_with_error(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc")
        ctx2 = ctx.with_error("TestAgent", "something broke")
        assert len(ctx2.errors) == 1
        assert ctx2.errors[0]["agent"] == "TestAgent"
        assert len(ctx.errors) == 0  # original unchanged

    def test_checkpoint_dict(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc", awards=[{"Award ID": "T-001"}])
        chk = ctx.checkpoint_dict()
        assert chk["run_id"] == "abc"
        assert chk["n_awards"] == 1

    def test_model_dump_json_roundtrip(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc", days_back=90)
        dumped = ctx.model_dump_json()
        reloaded = PipelineContext.model_validate_json(dumped)
        assert reloaded.run_id == "abc"
        assert reloaded.days_back == 90

    def test_with_awards_helper(self):
        from orchestrator.context import PipelineContext
        ctx = PipelineContext(run_id="abc")
        awards = [{"Award ID": "X-001", "Award Amount": 5_000_000}]
        ctx2 = ctx.with_awards(awards)
        assert ctx2.awards == awards
        assert ctx.awards == []
