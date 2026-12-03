"""Retry and timeout resilience utilities for KREUU Core and messaging adapters.

Provides:
- `TimeoutConfig`: centralised timeout budgets for AI calls and platform deliveries.
- `RetryPolicy`: exponential backoff with jitter, respecting upstream `Retry-After`.
- `execute_with_retry`: async wrapper combining per-attempt timeouts with retries.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.services.exceptions import (
    KreuuServiceError,
    RateLimitError,
    UpstreamTimeoutError,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass(frozen=True)
class TimeoutConfig:
    """Timeout budgets (in seconds) for external network operations."""

    ai_core_seconds: float = 30.0
    adapter_delivery_seconds: float = 10.0


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration for bounded exponential backoff retries."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    jitter_ratio: float = 0.25

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < 0:
            raise ValueError("max_delay_seconds must be >= 0")

    def compute_delay(
        self,
        attempt: int,
        *,
        retry_after: float | None = None,
    ) -> float:
        """Calculate delay before the next retry (attempt is 1-indexed)."""
        if retry_after is not None and retry_after >= 0:
            return min(retry_after, self.max_delay_seconds)

        raw = self.base_delay_seconds * (2 ** max(0, attempt - 1))
        capped = min(raw, self.max_delay_seconds)
        if self.jitter_ratio <= 0 or capped == 0:
            return capped
        jitter = capped * self.jitter_ratio
        return max(0.0, capped + random.uniform(-jitter, jitter))


def is_retryable_exception(exc: BaseException) -> bool:
    """Return True if an exception represents a transient failure safe to retry."""
    if isinstance(exc, KreuuServiceError):
        return exc.retryable
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    return False


async def execute_with_retry(
    operation_name: str,
    func: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy | None = None,
    timeout_seconds: float | None = None,
    should_retry: Callable[[BaseException], bool] = is_retryable_exception,
    sleep_func: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Run an async callable with per-attempt timeout and exponential backoff.

    Raises:
        UpstreamTimeoutError: if all attempts time out.
        Exception: re-raises the final exception when attempts are exhausted or
            when `should_retry(exc)` returns False.
    """
    active_policy = policy or RetryPolicy()

    for attempt in range(1, active_policy.max_attempts + 1):
        try:
            if timeout_seconds is not None:
                return await asyncio.wait_for(func(), timeout=timeout_seconds)
            return await func()
        except asyncio.TimeoutError as exc:
            wrapped = UpstreamTimeoutError(
                f"Operation {operation_name!r} timed out after {timeout_seconds}s",
                operation=operation_name,
                timeout_seconds=timeout_seconds or 0.0,
            )
            if attempt >= active_policy.max_attempts or not should_retry(wrapped):
                logger.error(
                    "Operation %s failed with timeout on final attempt %d/%d",
                    operation_name,
                    attempt,
                    active_policy.max_attempts,
                )
                raise wrapped from exc
            delay = active_policy.compute_delay(attempt)
            logger.warning(
                "Operation %s timed out (attempt %d/%d); retrying in %.2fs",
                operation_name,
                attempt,
                active_policy.max_attempts,
                delay,
            )
            await sleep_func(delay)
        except Exception as exc:
            if attempt >= active_policy.max_attempts or not should_retry(exc):
                logger.error(
                    "Operation %s failed (attempt %d/%d, retryable=%s): %s",
                    operation_name,
                    attempt,
                    active_policy.max_attempts,
                    should_retry(exc),
                    exc,
                )
                raise
            retry_after = exc.retry_after if isinstance(exc, RateLimitError) else None
            delay = active_policy.compute_delay(attempt, retry_after=retry_after)
            logger.warning(
                "Operation %s failed transiently on attempt %d/%d (%s); retrying in %.2fs",
                operation_name,
                attempt,
                active_policy.max_attempts,
                exc,
                delay,
            )
            await sleep_func(delay)

    # Unreachable because max_attempts >= 1 always returns or raises in the loop.
    raise RuntimeError(f"Operation {operation_name!r} exited retry loop unexpectedly")
