"""Celery tasks for KREUU Connect message processing.

`CeleryDispatcher` queues each acknowledged webhook message here; a worker
rebuilds the `InboundMessage`, routes it through `MessageRouterService`
(KREUU Core + Redis history) and delivers the reply to the platform.

Run a worker with:  celery -A app.services.celery_app worker --loglevel=info
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.services.celery_app import celery_app
from app.services.dispatch import ROUTE_TASK_NAME, route_safely
from app.services.interfaces import InboundMessage
from app.services.router_service import MessageRouterService

RouterFactory = Callable[[], MessageRouterService]


def _default_router_factory() -> MessageRouterService:
    from app.integrations.runtime import build_router_service

    return build_router_service()


# Tests (or a custom deployment) can replace this with their own factory.
router_factory: RouterFactory = _default_router_factory


async def _route(payload: dict[str, Any]) -> dict[str, Any] | None:
    inbound = InboundMessage.model_validate(payload)
    router = router_factory()
    try:
        result = await route_safely(router, inbound)
    finally:
        close = getattr(getattr(router.conversation_store, "_redis", None), "aclose", None)
        if close is not None:
            await close()
    return result.model_dump(mode="json") if result is not None else None


@celery_app.task(name=ROUTE_TASK_NAME)
def route_inbound_message(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Route one normalised message; returns the `RoutingResult` as JSON."""
    return asyncio.run(_route(payload))
