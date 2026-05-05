"""Structured logging with loguru — JSON audit sink + pretty console sink."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from loguru import logger


def setup_logger(run_id: str, audit_dir: str = "outputs/audit") -> None:
    """Configure loguru with dual sinks for a pipeline run.

    Args:
        run_id: Unique identifier for this pipeline run.
        audit_dir: Directory where JSON audit logs are written.
    """
    logger.remove()

    # Pretty console sink
    logger.add(
        sys.stderr,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan> - <level>{message}</level>",
        level="INFO",
        colorize=True,
    )

    # JSON audit sink
    audit_path = Path(audit_dir)
    audit_path.mkdir(parents=True, exist_ok=True)
    log_file = audit_path / f"run_{run_id}.jsonl"

    logger.add(
        str(log_file),
        format="{message}",
        level="DEBUG",
        serialize=True,
        rotation="100 MB",
    )

    logger.info(f"Logger initialized for run_id={run_id}, audit={log_file}")


def log_agent_run(
    agent_name: str,
    run_id: str,
    duration_ms: int,
    input_size: int,
    output_size: int,
    status: str,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit a structured log entry for an agent invocation.

    Args:
        agent_name: Name of the agent that ran.
        run_id: Pipeline run identifier.
        duration_ms: Wall-clock duration in milliseconds.
        input_size: Number of input records.
        output_size: Number of output records.
        status: 'success' | 'error' | 'skipped'.
        error: Error message if status is 'error'.
        extra: Additional key-value pairs to include.
    """
    payload: dict[str, Any] = {
        "agent_name": agent_name,
        "run_id": run_id,
        "duration_ms": duration_ms,
        "input_size": input_size,
        "output_size": output_size,
        "status": status,
    }
    if error:
        payload["error"] = error
    if extra:
        payload.update(extra)

    if status == "error":
        logger.error(f"Agent {agent_name} failed after {duration_ms}ms: {error}")
    else:
        logger.info(f"Agent {agent_name} completed in {duration_ms}ms ({output_size} records)")
