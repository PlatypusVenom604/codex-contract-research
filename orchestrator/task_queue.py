"""Async task queue for pipeline stage parallelism."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine

from loguru import logger


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class Task:
    """A single unit of work in the pipeline.

    Attributes:
        name: Human-readable task name.
        coro_factory: Callable that returns a coroutine when called.
        task_id: Unique task identifier.
        status: Current execution status.
        result: Task output on success.
        error: Exception on failure.
        depends_on: Task IDs that must complete before this task.
    """

    name: str
    coro_factory: Callable[[], Coroutine[Any, Any, Any]]
    task_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    status: TaskStatus = TaskStatus.PENDING
    result: Any = None
    error: Exception | None = None
    depends_on: list[str] = field(default_factory=list)


class TaskQueue:
    """Async task queue with dependency resolution.

    Runs tasks concurrently up to max_concurrent, respecting
    declared dependencies between tasks.

    Args:
        max_concurrent: Maximum simultaneously running tasks.
    """

    def __init__(self, max_concurrent: int = 5) -> None:
        self.max_concurrent = max_concurrent
        self._tasks: dict[str, Task] = {}
        self._semaphore = asyncio.Semaphore(max_concurrent)

    def add_task(self, task: Task) -> None:
        """Register a task with the queue.

        Args:
            task: Task to register.
        """
        self._tasks[task.task_id] = task

    def _dependencies_met(self, task: Task) -> bool:
        """Check if all dependencies for a task have completed.

        Args:
            task: Task to check.

        Returns:
            True if all dependencies are in DONE status.
        """
        for dep_id in task.depends_on:
            dep = self._tasks.get(dep_id)
            if dep is None or dep.status != TaskStatus.DONE:
                return False
        return True

    async def _run_task(self, task: Task) -> None:
        """Execute a single task under the semaphore.

        Args:
            task: Task to execute.
        """
        async with self._semaphore:
            task.status = TaskStatus.RUNNING
            logger.debug(f"TaskQueue: starting {task.name} ({task.task_id})")
            try:
                task.result = await task.coro_factory()
                task.status = TaskStatus.DONE
                logger.debug(f"TaskQueue: completed {task.name}")
            except Exception as exc:
                task.status = TaskStatus.FAILED
                task.error = exc
                logger.error(f"TaskQueue: {task.name} failed: {exc}")

    async def run_all(self) -> dict[str, Any]:
        """Run all registered tasks respecting dependencies.

        Returns:
            Dict mapping task_id → result for all completed tasks.
        """
        pending = list(self._tasks.values())
        running_coros: list[asyncio.Task[None]] = []

        while pending or running_coros:
            # Start tasks whose dependencies are met
            ready = [t for t in pending if self._dependencies_met(t)]
            for task in ready:
                pending.remove(task)
                coro_task = asyncio.create_task(self._run_task(task))
                running_coros.append(coro_task)

            if running_coros:
                done, running_coros_set = await asyncio.wait(
                    running_coros, return_when=asyncio.FIRST_COMPLETED
                )
                running_coros = list(running_coros_set)
            elif pending:
                # No tasks ready and nothing running — dependency deadlock
                logger.error("TaskQueue: dependency deadlock detected!")
                break
            else:
                await asyncio.sleep(0.01)

        return {
            task_id: task.result
            for task_id, task in self._tasks.items()
            if task.status == TaskStatus.DONE
        }

    def get_summary(self) -> dict[str, Any]:
        """Get execution summary.

        Returns:
            Dict with counts by status.
        """
        counts = {status: 0 for status in TaskStatus}
        for task in self._tasks.values():
            counts[task.status] += 1
        return {
            "total": len(self._tasks),
            "done": counts[TaskStatus.DONE],
            "failed": counts[TaskStatus.FAILED],
            "skipped": counts[TaskStatus.SKIPPED],
        }
