"""Retry and timeout resilience utilities for KREUU Core and messaging adapters.

Provides:
- `TimeoutConfig`: centralised timeout budgets for AI calls and platform deliveries.
- `RetryPolicy`: exponential backoff with jitter, respecting upstream `Retry-After`.
- `execute_with_retry`: async wrapper combining per-attempt timeouts with retries.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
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


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number of seconds, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True)
class TimeoutConfig:
    """Timeout budgets (in seconds) for external network operations.

    - `ai_core_seconds`: one KREUU Core attempt.
    - `adapter_delivery_seconds`: one platform API delivery attempt.
    - `reply_deadline_seconds`: total budget for producing one reply, across all
      AI retries and backoff. Past it, KREUU stops retrying and apologises
      instead of answering minutes later.
    """

    ai_core_seconds: float = 30.0
    adapter_delivery_seconds: float = 10.0
    reply_deadline_seconds: float = 90.0

    @classmethod
    def from_env(cls) -> "TimeoutConfig":
        """Read `KREUU_AI_TIMEOUT_SECONDS`, `KREUU_DELIVERY_TIMEOUT_SECONDS` and
        `KREUU_REPLY_DEADLINE_SECONDS`, falling back to the defaults."""
        defaults = cls()
        return cls(
            ai_core_seconds=_env_float("KREUU_AI_TIMEOUT_SECONDS", defaults.ai_core_seconds),
            adapter_delivery_seconds=_env_float(
                "KREUU_DELIVERY_TIMEOUT_SECONDS", defaults.adapter_delivery_seconds
            ),
            reply_deadline_seconds=_env_float(
                "KREUU_REPLY_DEADLINE_SECONDS", defaults.reply_deadline_seconds
            ),
        )


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration for bounded exponential backoff retries.

    A platform's `Retry-After` is honoured in full (not capped at
    `max_delay_seconds`, which would just get rate-limited again) up to
    `max_retry_after_seconds`; a longer wait is not attempted in-process and the
    error is raised so a background job can be rescheduled instead.
    """

    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    jitter_ratio: float = 0.25
    max_retry_after_seconds: float = 30.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < 0:
            raise ValueError("max_delay_seconds must be >= 0")
        if self.max_retry_after_seconds < 0:
            raise ValueError("max_retry_after_seconds must be >= 0")

    def compute_delay(
        self,
        attempt: int,
        *,
        retry_after: float | None = None,
    ) -> float:
        """Calculate delay before the next retry (attempt is 1-indexed)."""
        if retry_after is not None and retry_after >= 0:
            return retry_after

        raw = self.base_delay_seconds * (2 ** max(0, attempt - 1))
        capped = min(raw, self.max_delay_seconds)
        if self.jitter_ratio <= 0 or capped == 0:
            return capped
        jitter = capped * self.jitter_ratio
        return max(0.0, capped + random.uniform(-jitter, jitter))


_RETRYABLE_STATUS_CODES = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
_RETRYABLE_EXCEPTION_NAMES = frozenset(
    {
        "APITimeoutError",
        "APIConnectionError",
        "TimeoutException",
        "NetworkError",
        "ConnectError",
        "ReadError",
        "WriteError",
        "RemoteProtocolError",
    }
)


def is_retryable_exception(exc: BaseException) -> bool:
    """Return True if an exception represents a transient failure safe to retry."""
    if isinstance(exc, KreuuServiceError):
        return exc.retryable
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code in _RETRYABLE_STATUS_CODES
    return any(cls.__name__ in _RETRYABLE_EXCEPTION_NAMES for cls in type(exc).__mro__)


async def execute_with_retry(
    operation_name: str,
    func: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy | None = None,
    timeout_seconds: float | None = None,
    should_retry: Callable[[BaseException], bool] = is_retryable_exception,
    sleep_func: Callable[[float], Awaitable[None]] = asyncio.sleep,
    deadline_seconds: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> T:
    """Run an async callable with per-attempt timeout and exponential backoff.

    `deadline_seconds` bounds the whole operation (all attempts and waits):
    each attempt's timeout is shortened to the time left, and no retry starts
    once the next wait would run past the deadline.

    Raises:
        UpstreamTimeoutError: if an attempt times out and no retry is left, or
            the deadline is reached.
        Exception: re-raises the final exception when attempts are exhausted,
            `should_retry(exc)` is False, the platform asks to wait longer than
            `policy.max_retry_after_seconds`, or the deadline would be passed.
    """
    active_policy = policy or RetryPolicy()
    deadline = clock() + deadline_seconds if deadline_seconds is not None else None

    def remaining() -> float | None:
        return None if deadline is None else deadline - clock()

    def deadline_error() -> UpstreamTimeoutError:
        return UpstreamTimeoutError(
            f"Operation {operation_name!r} exceeded its {deadline_seconds}s deadline",
            operation=operation_name,
            timeout_seconds=deadline_seconds or 0.0,
        )

    for attempt in range(1, active_policy.max_attempts + 1):
        left = remaining()
        if left is not None and left <= 0:
            raise deadline_error()
        attempt_timeout = timeout_seconds
        if left is not None:
            attempt_timeout = left if attempt_timeout is None else min(attempt_timeout, left)
        try:
            if attempt_timeout is not None:
                return await asyncio.wait_for(func(), timeout=attempt_timeout)
            return await func()
        except asyncio.TimeoutError as exc:
            wrapped = UpstreamTimeoutError(
                f"Operation {operation_name!r} timed out after {attempt_timeout:.2f}s",
                operation=operation_name,
                timeout_seconds=attempt_timeout or 0.0,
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
            left = remaining()
            if left is not None and delay >= left:
                logger.error("Operation %s timed out and its deadline leaves no time to retry", operation_name)
                raise deadline_error() from exc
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
            if retry_after is not None and retry_after > active_policy.max_retry_after_seconds:
                logger.error(
                    "Operation %s rate-limited for %.1fs (over the %.1fs in-process limit); giving up",
                    operation_name,
                    retry_after,
                    active_policy.max_retry_after_seconds,
                )
                raise
            delay = active_policy.compute_delay(attempt, retry_after=retry_after)
            left = remaining()
            if left is not None and delay >= left:
                logger.error(
                    "Operation %s failed and its deadline leaves no time to retry: %s",
                    operation_name,
                    exc,
                )
                raise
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
