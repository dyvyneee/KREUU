"""Celery tasks for KREUU Connect message processing.

`CeleryDispatcher` queues each acknowledged webhook message here; a worker
rebuilds the `InboundMessage`, routes it through `MessageRouterService`
(KREUU Core + Redis history + optional PostgreSQL checkpointer & archive)
and delivers the reply to the platform.

Transient failures before delivery (AI provider down, Redis lock busy, long
rate limits) are retried by Celery with backoff, so they survive worker
restarts; after the last attempt the requester gets a short apology. Each run
is also bounded by Celery time limits derived from the reply deadline.

Run a worker with:  celery -A app.services.celery_app worker --loglevel=info
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import AsyncExitStack
from typing import Any, Callable

from app.services.celery_app import celery_app
from app.services.dispatch import DEFAULT_JOB_RETRY_POLICY, ROUTE_TASK_NAME, JobRetryPolicy, send_failure_reply
from app.services.interfaces import InboundMessage
from app.services.resilience import TimeoutConfig
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

RouterFactory = Callable[[], MessageRouterService]


def _default_router_factory() -> MessageRouterService:
    from app.integrations.runtime import build_router_service

    return build_router_service()


# Tests (or a custom deployment) can replace these.
router_factory: RouterFactory = _default_router_factory
retry_policy: JobRetryPolicy = DEFAULT_JOB_RETRY_POLICY

_TIMEOUTS = TimeoutConfig.from_env()
# Soft limit: past the reply deadline plus time to deliver; hard limit kills a stuck run.
SOFT_TIME_LIMIT_SECONDS = int(_TIMEOUTS.reply_deadline_seconds + 4 * _TIMEOUTS.adapter_delivery_seconds + 30)
HARD_TIME_LIMIT_SECONDS = SOFT_TIME_LIMIT_SECONDS + 30


async def _close(router: MessageRouterService) -> None:
    store = router.conversation_store
    store_close = getattr(store, "aclose", None)
    if store_close is not None:
        await store_close()
        return
    close = getattr(getattr(store, "_redis", None), "aclose", None)
    if close is not None:
        await close()


def _postgres_archive_enabled() -> bool:
    flag = os.getenv("KREUU_ARCHIVE_POSTGRES")
    if flag is not None:
        return flag.strip().lower() in {"1", "true", "yes", "on"}
    return os.getenv("KREUU_CHECKPOINTER", "memory").strip().lower() == "postgres"


async def _build_default_worker_router(stack: AsyncExitStack) -> MessageRouterService:
    from app.core.ai.router import get_provider
    from app.core.config import Settings, load_env
    from app.core.langgraph.engine import KreuuCore
    from app.integrations.runtime import build_redis_store, build_router_service

    load_env()
    checkpointer: Any = None
    if os.getenv("KREUU_CHECKPOINTER", "memory").strip().lower() == "postgres":
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        checkpointer = await stack.enter_async_context(
            AsyncPostgresSaver.from_conn_string(Settings().postgres_psycopg_dsn())
        )

    store: Any = build_redis_store()
    if _postgres_archive_enabled():
        from app.services.postgres_archive import ArchivedConversationStore, PostgresArchiveRepository

        store = ArchivedConversationStore(store, PostgresArchiveRepository())

    core = KreuuCore(provider=get_provider(), checkpointer=checkpointer)
    return build_router_service(core=core, conversation_store=store)


async def _route_once(payload: dict[str, Any]) -> dict[str, Any] | None:
    inbound = InboundMessage.model_validate(payload)
    async with AsyncExitStack() as stack:
        if router_factory is _default_router_factory:
            router = await _build_default_worker_router(stack)
        else:
            router = router_factory()
        try:
            result = await router.route_message(inbound)
        finally:
            await _close(router)
    return result.model_dump(mode="json")


async def _apologise(payload: dict[str, Any], exc: BaseException) -> None:
    inbound = InboundMessage.model_validate(payload)
    async with AsyncExitStack() as stack:
        if router_factory is _default_router_factory:
            router = await _build_default_worker_router(stack)
        else:
            router = router_factory()
        try:
            await send_failure_reply(router, inbound, exc)
        finally:
            await _close(router)


@celery_app.task(
    name=ROUTE_TASK_NAME,
    bind=True,
    acks_late=True,  # a worker crash mid-task leaves the message queued
    soft_time_limit=SOFT_TIME_LIMIT_SECONDS,
    time_limit=HARD_TIME_LIMIT_SECONDS,
)
def route_inbound_message(self: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Route one normalised message; returns the `RoutingResult` as JSON, or None on failure."""
    try:
        return asyncio.run(_route_once(payload))
    except Exception as exc:
        attempt = self.request.retries + 1
        delay = retry_policy.delay_for(exc, attempt)
        if delay is not None:
            logger.warning(
                "Task %s attempt %d/%d failed: %s; retrying in %.1fs",
                ROUTE_TASK_NAME,
                attempt,
                retry_policy.max_attempts,
                exc,
                delay,
            )
            raise self.retry(exc=exc, countdown=delay, max_retries=retry_policy.max_attempts - 1)
        logger.exception("Task %s failed for message %s", ROUTE_TASK_NAME, payload.get("message_id"))
        asyncio.run(_apologise(payload, exc))
        return None
