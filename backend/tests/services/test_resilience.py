"""Unit tests for retry, timeout, and chunking resilience utilities."""

import asyncio

import pytest

from app.integrations.base import chunk_message
from app.services.exceptions import (
    DeliveryError,
    RateLimitError,
    UpstreamTimeoutError,
    WebhookVerificationError,
)
from app.services.resilience import RetryPolicy, execute_with_retry, is_retryable_exception


def run(coro):
    return asyncio.run(coro)


def test_retry_succeeds_after_transient_failures():
    attempts = 0
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    async def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise DeliveryError("upstream 503", platform="telegram", status_code=503, retryable=True)
        return "ok"

    policy = RetryPolicy(max_attempts=3, base_delay_seconds=0.5, max_delay_seconds=5.0, jitter_ratio=0.0)
    result = run(execute_with_retry("send", flaky, policy=policy, sleep_func=fake_sleep))

    assert result == "ok"
    assert attempts == 3
    assert delays == [0.5, 1.0]


def test_retry_does_not_retry_permanent_errors():
    attempts = 0

    async def permanent_fail() -> None:
        nonlocal attempts
        attempts += 1
        raise WebhookVerificationError("bad signature", platform="slack")

    with pytest.raises(WebhookVerificationError):
        run(
            execute_with_retry(
                "verify",
                permanent_fail,
                policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.0),
            )
        )

    assert attempts == 1


def test_retry_respects_rate_limit_retry_after():
    attempts = 0
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    async def rate_limited() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RateLimitError("slow down", platform="discord", retry_after=2.5)
        return "recovered"

    policy = RetryPolicy(max_attempts=3, base_delay_seconds=0.1, max_delay_seconds=5.0, jitter_ratio=0.0)
    result = run(execute_with_retry("deliver", rate_limited, policy=policy, sleep_func=fake_sleep))

    assert result == "recovered"
    assert delays == [2.5]


def test_timeout_retries_and_raises_upstream_timeout():
    attempts = 0

    async def fake_sleep(_: float) -> None:
        return None

    async def slow() -> str:
        nonlocal attempts
        attempts += 1
        await asyncio.sleep(1.0)
        return "too late"

    policy = RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0)
    with pytest.raises(UpstreamTimeoutError) as exc_info:
        run(
            execute_with_retry(
                "slow_core",
                slow,
                policy=policy,
                timeout_seconds=0.02,
                sleep_func=fake_sleep,
            )
        )

    assert attempts == 2
    assert exc_info.value.operation == "slow_core"


def test_chunk_message_splits_cleanly_at_boundaries():
    text = "Paragraph one is short.\n\nParagraph two has several words to split cleanly."
    chunks = chunk_message(text, max_length=30)

    assert len(chunks) >= 3
    assert all(len(c) <= 30 for c in chunks)
    assert "Paragraph one is short." in chunks[0]


def test_chunk_message_handles_unbroken_long_token():
    token = "A" * 55
    chunks = chunk_message(token, max_length=20)

    assert chunks == ["A" * 20, "A" * 20, "A" * 15]


def test_provider_timeout_and_transient_status_errors_are_retryable():
    class APITimeoutError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    class SDKStatusError(Exception):
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    assert is_retryable_exception(APITimeoutError("timed out")) is True
    assert is_retryable_exception(APIConnectionError("connection dropped")) is True
    for code in (408, 429, 500, 502, 503, 504, 529):
        assert is_retryable_exception(SDKStatusError(code)) is True
    for code in (400, 401, 403, 404, 422):
        assert is_retryable_exception(SDKStatusError(code)) is False


def test_anthropic_timeout_retries_and_recovers():
    anthropic = pytest.importorskip("anthropic")
    httpx = pytest.importorskip("httpx")
    attempts = 0

    async def fake_sleep(_: float) -> None:
        return None

    async def flaky_ai() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
        return "recovered"

    policy = RetryPolicy(max_attempts=3, base_delay_seconds=0.0, jitter_ratio=0.0)
    result = run(execute_with_retry("claude", flaky_ai, policy=policy, sleep_func=fake_sleep))

    assert result == "recovered"
    assert attempts == 2
