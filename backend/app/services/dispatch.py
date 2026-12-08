"""Hand normalised messages to background processing (PDF 2: Celery + Redis).

Platforms expect a fast webhook acknowledgement (Discord: 3 s, Slack: 3 s,
Telegram retries slow webhooks), while generating an AI reply can take much
longer. `WebhookHandler` therefore acknowledges first and passes the message to
a dispatcher:

- `InProcessDispatcher` runs `MessageRouterService.route_message` in the API
  process after the response is sent (FastAPI `BackgroundTasks` or an asyncio
  task). Good for development and single-process deployments.
- `CeleryDispatcher` queues the message for a Celery worker
  (`app.services.messaging_tasks.route_inbound_message`), so replies survive API
  restarts and scale across workers. Use it with `RedisConversationStore` so all
  processes share history, deduplication and locks.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.services.exceptions import RateLimitError, UpstreamTimeoutError
from app.services.interfaces import InboundMessage, OutboundMessage, RoutingResult
from app.services.resilience import is_retryable_exception
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

BackgroundJob = Callable[[], Awaitable[Any]]
"""A zero-argument async function, e.g. what FastAPI's `BackgroundTasks.add_task` accepts."""

BackgroundTaskScheduler = Callable[[BackgroundJob], None]

ROUTE_TASK_NAME = "app.services.messaging_tasks.route_inbound_message"

FAILURE_REPLY_TEXT = "Sorry, KREUU couldn't finish that request. Please try again in a moment."
TIMEOUT_REPLY_TEXT = "Sorry, KREUU took too long to answer that. Please try again in a moment."


@dataclass(frozen=True)
class JobRetryPolicy:
    """How a background job is retried after a transient failure.

    The router already retries each AI call and delivery a few times within
    seconds. This outer retry covers longer outages (provider down for a
    minute, Redis lock busy, long rate limits) by re-running the whole job
    later. Failures during delivery (`ReplyDeliveryError`) are never re-run,
    because part of the reply may already be posted.
    """

    max_attempts: int = 3
    base_delay_seconds: float = 5.0
    max_delay_seconds: float = 60.0
    max_retry_after_seconds: float = 300.0

    def delay_for(self, exc: BaseException, attempt: int) -> float | None:
        """Seconds to wait before attempt `attempt + 1`, or None to give up."""
        if attempt >= self.max_attempts or not is_retryable_exception(exc):
            return None
        if isinstance(exc, RateLimitError) and exc.retry_after is not None:
            return exc.retry_after if exc.retry_after <= self.max_retry_after_seconds else None
        return min(self.base_delay_seconds * (2 ** (attempt - 1)), self.max_delay_seconds)


DEFAULT_JOB_RETRY_POLICY = JobRetryPolicy()


def failure_text(exc: BaseException) -> str:
    if isinstance(exc, (UpstreamTimeoutError, TimeoutError, asyncio.TimeoutError)) or any(
        cls.__name__ in {"APITimeoutError", "TimeoutException"} for cls in type(exc).__mro__
    ):
        return TIMEOUT_REPLY_TEXT
    return FAILURE_REPLY_TEXT


async def send_failure_reply(
    router: MessageRouterService,
    inbound: InboundMessage,
    exc: BaseException,
) -> None:
    """Tell the requester KREUU couldn't answer (never raises).

    For Discord slash commands this replaces the "KREUU is thinking..." placeholder.
    Only sent for new messages that asked KREUU for something.
    """
    if not (inbound.is_mention and inbound.event_type == "message"):
        return
    try:
        adapter = router.get_adapter(inbound.platform)
        await adapter.send_message(
            OutboundMessage(
                platform=inbound.platform,
                group_id=inbound.group_id,
                channel_id=inbound.channel_id or inbound.group_id,
                text=failure_text(exc),
                reply_to_message_id=inbound.reply_to_message_id or inbound.message_id,
                metadata=dict(inbound.metadata),
            )
        )
    except Exception:
        logger.exception("Could not send failure reply to %s", inbound.platform)


async def route_safely(
    router: MessageRouterService,
    inbound: InboundMessage,
    *,
    retry_policy: JobRetryPolicy | None = None,
    sleep_func: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> RoutingResult | None:
    """Route one message in the background, retrying transient failures. Never raises.

    The platform already received its acknowledgement, so it will not redeliver;
    if every attempt fails, the requester gets a short apology instead of silence.
    """
    policy = retry_policy or DEFAULT_JOB_RETRY_POLICY
    attempt = 0
    while True:
        attempt += 1
        try:
            return await router.route_message(inbound)
        except Exception as exc:
            delay = policy.delay_for(exc, attempt)
            if delay is not None:
                logger.warning(
                    "Background routing of %s message %s failed (attempt %d/%d): %s; retrying in %.1fs",
                    inbound.platform,
                    inbound.message_id,
                    attempt,
                    policy.max_attempts,
                    exc,
                    delay,
                )
                await sleep_func(delay)
                continue
            logger.exception(
                "Background routing failed for %s group=%s message=%s",
                inbound.platform,
                inbound.group_id,
                inbound.message_id,
            )
            await send_failure_reply(router, inbound, exc)
            return None


class InProcessDispatcher:
    """Runs routing in this process after the webhook response is returned."""

    def __init__(
        self,
        router: MessageRouterService,
        *,
        scheduler: BackgroundTaskScheduler | None = None,
        retry_policy: JobRetryPolicy | None = None,
    ) -> None:
        self._router = router
        self._scheduler = scheduler
        self._retry_policy = retry_policy
        # Strong references so fire-and-forget tasks aren't garbage collected.
        self._tasks: set[asyncio.Task[Any]] = set()

    def with_scheduler(self, scheduler: BackgroundTaskScheduler) -> "InProcessDispatcher":
        """Same router, different scheduler (e.g. this request's `BackgroundTasks`)."""
        return InProcessDispatcher(self._router, scheduler=scheduler, retry_policy=self._retry_policy)

    async def dispatch(self, message: InboundMessage) -> None:
        async def job() -> RoutingResult | None:
            return await route_safely(self._router, message, retry_policy=self._retry_policy)

        if self._scheduler is not None:
            self._scheduler(job)
            return
        task = asyncio.create_task(job())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for scheduled asyncio tasks (tests and graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


class CeleryDispatcher:
    """Queues messages for a Celery worker running `route_inbound_message`."""

    def __init__(self, celery_app: Any | None = None, *, task_name: str = ROUTE_TASK_NAME) -> None:
        if celery_app is None:
            from app.services.celery_app import celery_app as default_app

            celery_app = default_app
        self._celery = celery_app
        self._task_name = task_name

    async def dispatch(self, message: InboundMessage) -> None:
        payload = message.model_dump(mode="json")
        # `send_task` talks to the broker synchronously; keep the event loop free.
        await asyncio.to_thread(self._celery.send_task, self._task_name, args=[payload])
