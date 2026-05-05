"""Lightweight span-based tracing for pipeline stages."""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Generator

from loguru import logger


@dataclass
class Span:
    """A single timed unit of work.

    Attributes:
        name: Human-readable span name.
        trace_id: Parent trace identifier.
        span_id: Unique span identifier.
        start_time: Unix timestamp when span opened.
        end_time: Unix timestamp when span closed (None if open).
        attributes: Arbitrary key-value metadata.
    """

    name: str
    trace_id: str
    span_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    start_time: float = field(default_factory=time.time)
    end_time: float | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_ms(self) -> float | None:
        """Duration in milliseconds, or None if span is open."""
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000

    def close(self) -> None:
        """Mark the span as complete."""
        self.end_time = time.time()

    def to_dict(self) -> dict[str, Any]:
        """Serialize span to a plain dict."""
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "name": self.name,
            "duration_ms": self.duration_ms,
            "attributes": self.attributes,
        }


class Tracer:
    """Simple in-process tracer that logs completed spans.

    Args:
        trace_id: Identifier for the logical trace (e.g., run_id).
    """

    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id
        self._spans: list[Span] = []

    @contextmanager
    def span(self, name: str, **attrs: Any) -> Generator[Span, None, None]:
        """Context manager that opens and closes a span.

        Args:
            name: Span name.
            **attrs: Additional attributes to attach.

        Yields:
            The open Span object.
        """
        s = Span(name=name, trace_id=self.trace_id, attributes=dict(attrs))
        try:
            yield s
        finally:
            s.close()
            self._spans.append(s)
            logger.debug(f"[trace] {name} completed in {s.duration_ms:.1f}ms")

    def spans(self) -> list[dict[str, Any]]:
        """Return all completed spans as dicts."""
        return [s.to_dict() for s in self._spans]
