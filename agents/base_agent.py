"""Abstract base class for all pipeline agents."""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from typing import Any

from loguru import logger

from observability.logger import log_agent_run
from observability.metrics import RunMetrics


class BaseAgent(ABC):
    """Abstract base for all pipeline agents.

    Subclasses must implement `run()`. The base class handles timing,
    structured logging, and metrics accumulation automatically.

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
            context: Shared pipeline context dict.

        Returns:
            Updated context dict with this agent's outputs.
        """
        ...

    async def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        """Wrap `run()` with timing, logging, and error handling.

        Args:
            context: Pipeline context passed through the DAG.

        Returns:
            Updated context or context with error flag set.
        """
        start = time.monotonic()
        run_id = context.get("run_id", self.metrics.run_id)
        input_size = len(context.get("awards", []))

        try:
            logger.info(f"[{self.name}] starting (run_id={run_id})")
            result = await self.run(context)
            duration_ms = int((time.monotonic() - start) * 1000)
            output_size = len(result.get("awards", result.get("results", [])))
            log_agent_run(
                agent_name=self.name,
                run_id=run_id,
                duration_ms=duration_ms,
                input_size=input_size,
                output_size=output_size,
                status="success",
            )
            return result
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
            context["errors"] = context.get("errors", []) + [
                {"agent": self.name, "error": str(exc)}
            ]
            return context

    async def health_check(self) -> dict[str, Any]:
        """Verify the agent can reach its dependencies.

        Returns:
            Dict with 'healthy' bool and optional 'message'.
        """
        return {"healthy": True, "agent": self.name}
