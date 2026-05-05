"""Retry policies for pipeline stages and API calls."""
from __future__ import annotations

import asyncio
import functools
from typing import Any, Callable, TypeVar

from loguru import logger

F = TypeVar("F", bound=Callable[..., Any])


class RetryPolicy:
    """Configurable retry policy with exponential backoff.

    Args:
        max_attempts: Maximum number of attempts.
        base_delay: Initial delay between retries in seconds.
        max_delay: Maximum delay cap in seconds.
        backoff_factor: Multiplier for each retry delay.
        retryable_exceptions: Exception types that trigger a retry.
    """

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        backoff_factor: float = 2.0,
        retryable_exceptions: tuple[type[Exception], ...] = (Exception,),
    ) -> None:
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.backoff_factor = backoff_factor
        self.retryable_exceptions = retryable_exceptions

    def delay_for_attempt(self, attempt: int) -> float:
        """Calculate delay for a given attempt number (0-indexed).

        Args:
            attempt: Zero-indexed attempt number.

        Returns:
            Delay in seconds.
        """
        delay = self.base_delay * (self.backoff_factor ** attempt)
        return min(delay, self.max_delay)

    async def execute(
        self,
        func: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Execute a coroutine with retry logic.

        Args:
            func: Async function to call.
            *args: Positional arguments to pass.
            **kwargs: Keyword arguments to pass.

        Returns:
            Return value of the function on success.

        Raises:
            Last exception if all retries are exhausted.
        """
        last_exc: Exception | None = None

        for attempt in range(self.max_attempts):
            try:
                return await func(*args, **kwargs)
            except self.retryable_exceptions as exc:
                last_exc = exc
                if attempt < self.max_attempts - 1:
                    delay = self.delay_for_attempt(attempt)
                    logger.warning(
                        f"Attempt {attempt + 1}/{self.max_attempts} failed: {exc}. "
                        f"Retrying in {delay:.1f}s..."
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(
                        f"All {self.max_attempts} attempts failed. Last error: {exc}"
                    )

        raise last_exc or RuntimeError("All retry attempts exhausted")


# Pre-configured policies for common use cases

AGGRESSIVE_RETRY = RetryPolicy(
    max_attempts=5,
    base_delay=2.0,
    max_delay=60.0,
    backoff_factor=2.0,
)

GENTLE_RETRY = RetryPolicy(
    max_attempts=3,
    base_delay=0.5,
    max_delay=10.0,
    backoff_factor=1.5,
)

NO_RETRY = RetryPolicy(
    max_attempts=1,
    base_delay=0,
    max_delay=0,
    backoff_factor=1.0,
)


def with_retry(policy: RetryPolicy = GENTLE_RETRY) -> Callable[[F], F]:
    """Decorator that applies a retry policy to an async function.

    Args:
        policy: RetryPolicy instance to use.

    Returns:
        Decorated function with retry logic applied.
    """
    def decorator(func: F) -> F:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            return await policy.execute(func, *args, **kwargs)
        return wrapper  # type: ignore[return-value]
    return decorator
