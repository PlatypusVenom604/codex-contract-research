"""Pipeline coordinator — DAG runner with checkpoint/resume.

Executes the full contract research pipeline as a directed acyclic graph:
  ingest → resolve → [financial, enrich] (parallel) → validate → synthesize → export
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import date
from typing import Any

from loguru import logger

from observability.metrics import RunMetrics
from observability.tracing import Tracer
from orchestrator.context import PipelineContext
from orchestrator.state_manager import StateManager
from pipeline.export import ExcelExporter


class PipelineCoordinator:
    """Orchestrates all pipeline agents in a DAG with checkpointing.

    Args:
        config: Config dict (from config/config.yaml).
        dry_run: If True, skip LLM calls, use minimal data.
        run_id: Explicit run_id for resume; auto-generated if None.
        db_path: DuckDB path for state persistence.
    """

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        dry_run: bool = False,
        run_id: str | None = None,
        db_path: str = "db/research.duckdb",
    ) -> None:
        self.config = config or {}
        self.dry_run = dry_run
        self.run_id = run_id or str(uuid.uuid4())[:8]
        self.metrics = RunMetrics(run_id=self.run_id)
        self.tracer = Tracer(trace_id=self.run_id)
        self.state = StateManager(db_path=db_path)

    def _build_initial_context(
        self,
        recipients: list[str] | None = None,
        days_back: int = 30,
        min_amount: float = 100_000,
    ) -> PipelineContext:
        """Build initial typed PipelineContext.

        Args:
            recipients: Contractor names to search for.
            days_back: Days of history to fetch.
            min_amount: Minimum award amount filter.

        Returns:
            Initialized PipelineContext instance.
        """
        return PipelineContext(
            run_id=self.run_id,
            dry_run=self.dry_run,
            recipients=recipients or [],
            days_back=days_back,
            min_award_amount=min_amount,
        )

    async def run_stage(
        self,
        stage_name: str,
        context: dict[str, Any],
        *agent_instances: Any,
        parallel: bool = False,
    ) -> dict[str, Any]:
        """Execute one or more agents for a pipeline stage.

        Args:
            stage_name: Human-readable stage name.
            context: Current pipeline context.
            *agent_instances: Agent objects to run.
            parallel: If True, run all agents concurrently.

        Returns:
            Updated context.
        """
        start = time.monotonic()

        with self.tracer.span(stage_name, n_agents=len(agent_instances)):
            if parallel and len(agent_instances) > 1:
                logger.info(f"[Stage: {stage_name}] running {len(agent_instances)} agents in parallel")
                # Run agents in parallel — each receives a snapshot dict of the
                # current context (avoids race conditions on shared state).
                ctx_snapshot = context.model_dump()
                tasks = [agent.execute(dict(ctx_snapshot)) for agent in agent_instances]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                # Merge results back into context
                merged: dict[str, Any] = {}
                for agent, result in zip(agent_instances, results):
                    if isinstance(result, Exception):
                        logger.error(f"[{stage_name}] agent {agent.name} raised: {result}")
                        merged.setdefault("errors", list(context.errors))
                        merged["errors"].append({"agent": agent.name, "error": str(result)})
                    else:
                        result_dict = result.model_dump() if isinstance(result, PipelineContext) else result
                        # Merge specific keys from each parallel result
                        for key in ["financials", "edgar_data", "finnhub_data", "news",
                                    "sector_summary", "grants", "sanctions_flags"]:
                            if key in result_dict:
                                existing = merged.get(key, getattr(context, key, {}))
                                if isinstance(existing, dict):
                                    merged[key] = {**existing, **result_dict[key]}
                                else:
                                    merged[key] = result_dict[key]
                        for key in ["awards", "entities", "validations", "anomalies"]:
                            if key in result_dict and result_dict[key] != ctx_snapshot.get(key):
                                merged[key] = result_dict[key]
                if merged:
                    context = context.model_copy(update=merged)
            else:
                for agent in agent_instances:
                    context = await agent.execute(context)

        duration = time.monotonic() - start
        self.metrics.stage_durations[stage_name] = duration
        self.state.save_checkpoint(
            run_id=self.run_id,
            stage=stage_name,
            context_summary=context.checkpoint_dict(),
        )
        logger.info(f"[Stage: {stage_name}] completed in {duration:.1f}s")
        return context

    async def run(
        self,
        recipients: list[str] | None = None,
        days_back: int = 30,
        min_amount: float = 100_000,
    ) -> dict[str, Any]:
        """Execute the full pipeline DAG.

        Args:
            recipients: Contractor names to research.
            days_back: Days of history to fetch.
            min_amount: Minimum award amount filter.

        Returns:
            Final pipeline context with all outputs.
        """
        logger.info(
            f"PipelineCoordinator: starting run={self.run_id} "
            f"recipients={recipients} days_back={days_back} dry_run={self.dry_run}"
        )

        context = self._build_initial_context(recipients, days_back, min_amount)

        # ── Stage 1: Ingest ──────────────────────────────────────────────────
        from agents.ingestion.agent_usaspending import USASpendingAgent
        from agents.ingestion.agent_fpds import FPDSAgent

        context = await self.run_stage(
            "ingest",
            context,
            USASpendingAgent(metrics=self.metrics),
            FPDSAgent(metrics=self.metrics),
        )

        if not context.awards:
            logger.warning("No awards found — check filters or API connectivity")

        # ── Stage 2: Entity Resolution ───────────────────────────────────────
        from agents.entity_resolution.agent_resolver import EntityResolverAgent
        from agents.entity_resolution.agent_subsidiary import SubsidiaryAgent
        from agents.entity_resolution.agent_cage_lookup import CAGELookupAgent

        context = await self.run_stage(
            "resolve",
            context,
            EntityResolverAgent(metrics=self.metrics),
            SubsidiaryAgent(metrics=self.metrics),
            CAGELookupAgent(metrics=self.metrics),
        )

        # Persist awards to DB after resolution
        if context.awards:
            self.state.save_awards(context.awards)

        # ── Stage 3: Financial + Enrichment (parallel) ───────────────────────
        from agents.financial.agent_yahoo import YahooFinanceAgent
        from agents.financial.agent_edgar import EDGARAgent
        from agents.financial.agent_private_co import PrivateCoAgent
        from agents.enrichment.agent_news import NewsAgent
        from agents.enrichment.agent_naics_sic import NAICSSICAgent
        from agents.enrichment.agent_sanctions import SanctionsAgent

        # NAICS must run sequentially on awards; financial/news can be parallel
        context = await self.run_stage(
            "enrich_naics",
            context,
            NAICSSICAgent(metrics=self.metrics),
        )

        if not self.dry_run:
            context = await self.run_stage(
                "financial",
                context,
                YahooFinanceAgent(metrics=self.metrics),
                EDGARAgent(metrics=self.metrics),
                PrivateCoAgent(metrics=self.metrics),
                parallel=True,
            )
            context = await self.run_stage(
                "enrich",
                context,
                NewsAgent(metrics=self.metrics),
                SanctionsAgent(metrics=self.metrics),
                parallel=True,
            )
        else:
            logger.info("Dry-run mode: skipping financial/news enrichment")
            context = context.model_copy(update={"financials": {}, "news": {}})

        # ── Stage 4: Validation ──────────────────────────────────────────────
        from agents.validation.agent_validator import ValidatorAgent
        from agents.validation.agent_reconciler import ReconcilerAgent
        from agents.validation.agent_anomaly import AnomalyAgent

        context = await self.run_stage(
            "validate",
            context,
            ValidatorAgent(run_id=self.run_id, metrics=self.metrics),
            ReconcilerAgent(run_id=self.run_id, metrics=self.metrics),
            AnomalyAgent(run_id=self.run_id, metrics=self.metrics),
        )

        # Persist validations
        if context.validations:
            self.state.save_validations(context.validations)

        # ── Stage 5: Synthesis ───────────────────────────────────────────────
        from agents.synthesis.agent_summarizer import SummarizerAgent
        from agents.synthesis.agent_insights import InsightsAgent
        from agents.synthesis.agent_brief import BriefAgent

        context = await self.run_stage(
            "synthesize",
            context,
            SummarizerAgent(metrics=self.metrics),
            InsightsAgent(dry_run=self.dry_run, metrics=self.metrics),
            BriefAgent(metrics=self.metrics),
        )

        # ── Merge financial data into awards & entities before export ─────────
        financials = context.financials
        if financials:
            awards = list(context.awards)
            for award in awards:
                ticker = award.get("resolved_ticker")
                if ticker and ticker in financials:
                    fin = financials[ticker]
                    award["market_cap"] = fin.get("market_cap")
                    award["revenue"] = fin.get("revenue")
                    award["sector_yf"] = fin.get("sector")
                    award["stock_price"] = fin.get("price")
            entities = list(context.entities)
            for entity in entities:
                ticker = entity.get("ticker")
                if ticker and ticker in financials:
                    fin = financials[ticker]
                    entity["market_cap"] = fin.get("market_cap")
                    entity["revenue"] = fin.get("revenue")
                    entity["net_income"] = fin.get("net_income")
                    entity["employees"] = fin.get("employees")
                    entity["sector"] = fin.get("sector")
                    entity["industry"] = fin.get("industry")
                    entity["price"] = fin.get("price")
                    entity["pe_ratio"] = fin.get("pe_ratio")
            context = context.model_copy(update={"awards": awards, "entities": entities})

        # ── Capture metrics before export so Run_Metadata sheet is populated ──
        context = context.model_copy(update={
            "metrics": self.metrics.to_dict(),
            "spans": self.tracer.spans(),
        })

        # ── Stage 6: Export ───────────────────────────────────────────────────
        context = await self.run_stage(
            "export",
            context,
            ExcelExporter(metrics=self.metrics),
        )

        logger.info(
            f"Pipeline complete: run={self.run_id} "
            f"awards={len(context.awards)} "
            f"elapsed={self.metrics.elapsed_seconds:.1f}s "
            f"api_calls={self.metrics.total_api_calls} "
            f"llm_calls={self.metrics.llm_calls} "
            f"cost=${self.metrics.estimated_llm_cost_usd:.4f}"
        )

        # Final metrics snapshot after export
        context = context.model_copy(update={"metrics": self.metrics.to_dict()})
        self.state.close()
        # Return as dict for backward compat with scripts/run_monthly.py
        return context.model_dump()
