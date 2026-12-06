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
from typing import Any, Awaitable, Callable

from app.services.interfaces import InboundMessage, OutboundMessage, RoutingResult
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

BackgroundJob = Callable[[], Awaitable[Any]]
"""A zero-argument async function, e.g. what FastAPI's `BackgroundTasks.add_task` accepts."""

BackgroundTaskScheduler = Callable[[BackgroundJob], None]

ROUTE_TASK_NAME = "app.services.messaging_tasks.route_inbound_message"

FAILURE_REPLY_TEXT = "Sorry, KREUU couldn't finish that request. Please try again in a moment."


async def route_safely(
    router: MessageRouterService,
    inbound: InboundMessage,
) -> RoutingResult | None:
    """Route one message in the background. Never raises.

    The platform already received its acknowledgement, so it will not redeliver.
    If the message asked KREUU for something, post a short apology instead of
    leaving the user waiting (for Discord slash commands this replaces the
    "KREUU is thinking..." placeholder).
    """
    try:
        return await router.route_message(inbound)
    except Exception:
        logger.exception(
            "Background routing failed for %s group=%s message=%s",
            inbound.platform,
            inbound.group_id,
            inbound.message_id,
        )
        if inbound.is_mention and inbound.event_type == "message":
            try:
                adapter = router.get_adapter(inbound.platform)
                await adapter.send_message(
                    OutboundMessage(
                        platform=inbound.platform,
                        group_id=inbound.group_id,
                        channel_id=inbound.channel_id or inbound.group_id,
                        text=FAILURE_REPLY_TEXT,
                        reply_to_message_id=inbound.reply_to_message_id or inbound.message_id,
                        metadata=dict(inbound.metadata),
                    )
                )
            except Exception:
                logger.exception("Could not send failure reply to %s", inbound.platform)
        return None


class InProcessDispatcher:
    """Runs routing in this process after the webhook response is returned."""

    def __init__(
        self,
        router: MessageRouterService,
        *,
        scheduler: BackgroundTaskScheduler | None = None,
    ) -> None:
        self._router = router
        self._scheduler = scheduler
        # Strong references so fire-and-forget tasks aren't garbage collected.
        self._tasks: set[asyncio.Task[Any]] = set()

    def with_scheduler(self, scheduler: BackgroundTaskScheduler) -> "InProcessDispatcher":
        """Same router, different scheduler (e.g. this request's `BackgroundTasks`)."""
        return InProcessDispatcher(self._router, scheduler=scheduler)

    async def dispatch(self, message: InboundMessage) -> None:
        async def job() -> RoutingResult | None:
            return await route_safely(self._router, message)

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
