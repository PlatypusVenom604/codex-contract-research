"""Typed pipeline context model replacing the untyped dict.

All agents receive and return a `PipelineContext` instance.  Per-stage
sub-models document which stage owns each field, preventing agents from
accidentally reading stale or unset state from earlier stages.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


# ── Per-stage sub-models ──────────────────────────────────────────────────────

class IngestState(BaseModel):
    """Output of the ingest stage."""

    awards: list[dict[str, Any]] = Field(default_factory=list)


class ResolveState(BaseModel):
    """Output of the entity resolution stage."""

    entities: list[dict[str, Any]] = Field(default_factory=list)


class FinancialState(BaseModel):
    """Output of the financial enrichment stage."""

    financials: dict[str, dict[str, Any]] = Field(default_factory=dict)
    edgar_data: dict[str, dict[str, Any]] = Field(default_factory=dict)
    finnhub_data: dict[str, dict[str, Any]] = Field(default_factory=dict)


class EnrichState(BaseModel):
    """Output of the enrichment stage."""

    news: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    sector_summary: dict[str, float] = Field(default_factory=dict)
    grants: list[dict[str, Any]] = Field(default_factory=list)
    sanctions_flags: list[dict[str, Any]] = Field(default_factory=list)


class ValidateState(BaseModel):
    """Output of the validation stage."""

    validations: list[dict[str, Any]] = Field(default_factory=list)
    anomalies: list[dict[str, Any]] = Field(default_factory=list)


class SynthesisState(BaseModel):
    """Output of the synthesis stage."""

    summary: dict[str, Any] = Field(default_factory=dict)
    insights: dict[str, Any] = Field(default_factory=dict)
    brief_path: str = ""
    brief_content: str = ""


class ExportState(BaseModel):
    """Output of the export stage."""

    excel_path: str = ""


# ── Top-level context ─────────────────────────────────────────────────────────

class PipelineContext(
    IngestState,
    ResolveState,
    FinancialState,
    EnrichState,
    ValidateState,
    SynthesisState,
    ExportState,
):
    """Full pipeline context passed between all agents and stages.

    Composed from per-stage sub-models so it's clear which stage owns
    each field.  Agents call ``model_copy(update={...})`` rather than
    mutating in place, preserving immutability.

    Args:
        run_id: Unique identifier for this pipeline run.
        dry_run: When True, skip LLM calls and external enrichment.
        recipients: Contractor names to search for.
        days_back: Days of history to fetch from today.
        min_award_amount: Minimum award amount filter in USD.
        date: ISO date string for this run (defaults to today).
        errors: Accumulated agent errors (name + message).
        metrics: Serialised RunMetrics dict, populated before export.
        spans: List of tracer spans from the run.
    """

    run_id: str = ""
    dry_run: bool = False
    recipients: list[str] = Field(default_factory=list)
    days_back: int = 30
    min_award_amount: float = 100_000.0
    date: str = Field(default_factory=lambda: date.today().isoformat())
    errors: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    spans: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}

    def with_awards(self, awards: list[dict[str, Any]]) -> "PipelineContext":
        """Return a copy with updated awards list."""
        return self.model_copy(update={"awards": awards})

    def with_entities(self, entities: list[dict[str, Any]]) -> "PipelineContext":
        """Return a copy with updated entities list."""
        return self.model_copy(update={"entities": entities})

    def with_error(self, agent: str, error: str) -> "PipelineContext":
        """Return a copy with an appended error entry."""
        return self.model_copy(
            update={"errors": self.errors + [{"agent": agent, "error": error}]}
        )

    def checkpoint_dict(self) -> dict[str, Any]:
        """Lightweight checkpoint summary (not the full model dump)."""
        return {
            "run_id": self.run_id,
            "n_awards": len(self.awards),
            "n_entities": len(self.entities),
            "n_validations": len(self.validations),
            "n_errors": len(self.errors),
        }
