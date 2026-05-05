"""Per-run metrics tracking for the contract research pipeline."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RunMetrics:
    """Accumulated metrics for a single pipeline run.

    Attributes:
        run_id: Unique run identifier.
        total_api_calls: Total HTTP requests made.
        cache_hits: Requests served from cache.
        llm_calls: Number of LLM completions.
        llm_tokens_used: Total tokens consumed by LLM.
        records_processed: Total records through the pipeline.
        errors: Count of agent errors.
        start_time: Unix timestamp when run started.
    """

    run_id: str
    total_api_calls: int = 0
    cache_hits: int = 0
    llm_calls: int = 0
    llm_tokens_used: int = 0
    estimated_llm_cost_usd: float = 0.0
    records_processed: int = 0
    errors: int = 0
    start_time: float = field(default_factory=time.time)
    stage_durations: dict[str, float] = field(default_factory=dict)

    @property
    def cache_hit_rate(self) -> float:
        """Fraction of API calls served from cache."""
        if self.total_api_calls == 0:
            return 0.0
        return self.cache_hits / self.total_api_calls

    @property
    def elapsed_seconds(self) -> float:
        """Seconds elapsed since run started."""
        return time.time() - self.start_time

    def record_api_call(self, cache_hit: bool = False) -> None:
        """Increment API call counter."""
        self.total_api_calls += 1
        if cache_hit:
            self.cache_hits += 1

    def record_llm_call(self, tokens: int, model: str = "claude-sonnet-4-5") -> None:
        """Record LLM usage and estimate cost.

        Args:
            tokens: Total tokens (input + output).
            model: Model identifier for cost estimation.
        """
        self.llm_calls += 1
        self.llm_tokens_used += tokens
        # Rough cost estimates (per 1M tokens)
        costs = {
            "claude-sonnet-4-5": 3.0,
            "claude-haiku-4-5-20251001": 0.25,
        }
        rate = costs.get(model, 3.0)
        self.estimated_llm_cost_usd += (tokens / 1_000_000) * rate

    def to_dict(self) -> dict[str, Any]:
        """Serialize metrics to a plain dict."""
        return {
            "run_id": self.run_id,
            "total_api_calls": self.total_api_calls,
            "cache_hits": self.cache_hits,
            "cache_hit_rate": round(self.cache_hit_rate, 3),
            "llm_calls": self.llm_calls,
            "llm_tokens_used": self.llm_tokens_used,
            "estimated_llm_cost_usd": round(self.estimated_llm_cost_usd, 4),
            "records_processed": self.records_processed,
            "errors": self.errors,
            "elapsed_seconds": round(self.elapsed_seconds, 1),
            "stage_durations": self.stage_durations,
        }
