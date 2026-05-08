"""Abstract base class for all pipeline agents."""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from typing import Any

from loguru import logger

from observability.logger import log_agent_run
from observability.metrics import RunMetrics

# Import lazily to avoid circular imports at module load time
_PipelineContext: type | None = None


def _get_context_cls() -> type:
    global _PipelineContext
    if _PipelineContext is None:
        from orchestrator.context import PipelineContext
        _PipelineContext = PipelineContext
    return _PipelineContext


class BaseAgent(ABC):
    """Abstract base for all pipeline agents.

    Subclasses must implement `run()`. The base class handles timing,
    structured logging, metrics accumulation, and transparent
    PipelineContext ↔ dict conversion at the execute() boundary so
    individual agents can be migrated from dict to PipelineContext
    signatures incrementally.

    Args:
        name: Human-readable agent name (defaults to class name).
        metrics: Shared RunMetrics instance for this pipeline run.
    """

    def __init__(
        self,
        name: str | None = None,
        metrics: RunMetrics | None = None,
    ) -> None:
        self.name = name or self.__class__.__name__
        self.metrics = metrics or RunMetrics(run_id=str(uuid.uuid4())[:8])

    @abstractmethod
    async def run(self, context: dict[str, Any]) -> dict[str, Any]:
        """Execute the agent's primary logic.

        Args:
            context: Pipeline context (dict or PipelineContext-derived dict).

        Returns:
            Updated context dict with this agent's outputs.
        """
        ...

    async def execute(self, context: Any) -> Any:
        """Wrap `run()` with timing, logging, and error handling.

        Accepts either a plain dict or a PipelineContext.  When given a
        PipelineContext the result is merged back into a new PipelineContext
        via model_copy(update={...}) for immutability.

        Args:
            context: Pipeline context — dict or PipelineContext.

        Returns:
            Same type as input (dict or PipelineContext).
        """
        CtxCls = _get_context_cls()
        is_model = isinstance(context, CtxCls)

        # Normalise to dict for the actual run() call
        ctx_dict: dict[str, Any] = context.model_dump() if is_model else context

        start = time.monotonic()
        run_id = ctx_dict.get("run_id", self.metrics.run_id)
        input_size = len(ctx_dict.get("awards", []))

        try:
            logger.info(f"[{self.name}] starting (run_id={run_id})")
            result_dict = await self.run(ctx_dict)
            duration_ms = int((time.monotonic() - start) * 1000)
            output_size = len(result_dict.get("awards", result_dict.get("results", [])))
            log_agent_run(
                agent_name=self.name,
                run_id=run_id,
                duration_ms=duration_ms,
                input_size=input_size,
                output_size=output_size,
                status="success",
            )
            # Re-wrap in PipelineContext if that's what we received
            if is_model:
                return context.model_copy(update=result_dict)
            return result_dict

        except Exception as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            self.metrics.errors += 1
            log_agent_run(
                agent_name=self.name,
                run_id=run_id,
                duration_ms=duration_ms,
                input_size=input_size,
                output_size=0,
                status="error",
                error=str(exc),
            )
            logger.exception(f"[{self.name}] failed: {exc}")
            if is_model:
                return context.with_error(self.name, str(exc))
            ctx_dict["errors"] = ctx_dict.get("errors", []) + [
                {"agent": self.name, "error": str(exc)}
            ]
            return ctx_dict

    async def health_check(self) -> dict[str, Any]:
        """Verify the agent can reach its dependencies.

        Returns:
            Dict with 'healthy' bool and optional 'message'.
        """
        return {"healthy": True, "agent": self.name}
