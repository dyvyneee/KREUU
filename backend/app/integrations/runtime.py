"""Build production KREUU Connect runtime components from environment configuration.

Used by both the FastAPI application (`app.main`) and the Celery worker
(`app.services.messaging_tasks`) so both sides share consistent environment
loading, adapters, history storage, and timeout budgets.
"""

from __future__ import annotations

import os
from typing import Any

from app.core.ai.contracts import Platform
from app.core.config import load_env
from app.services.conversation_service import (
    GroupPermissionService,
    InMemoryConversationStore,
)
from app.services.interfaces import (
    ConversationStoreProtocol,
    MessageDispatcherProtocol,
    PlatformAdapterProtocol,
)
from app.services.resilience import TimeoutConfig
from app.services.router_service import MessageRouterService


def build_adapters_from_env() -> dict[Platform, PlatformAdapterProtocol]:
    """Instantiate adapters for every messaging platform configured in the environment."""
    load_env()
    from app.integrations.discord.adapter import DiscordAdapter
    from app.integrations.slack.adapter import SlackAdapter
    from app.integrations.telegram.adapter import TelegramAdapter

    adapters: dict[Platform, PlatformAdapterProtocol] = {}
    if os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_WEBHOOK_SECRET"):
        adapters["telegram"] = TelegramAdapter()
    if os.getenv("SLACK_BOT_TOKEN") or os.getenv("SLACK_SIGNING_SECRET"):
        adapters["slack"] = SlackAdapter()
    if (
        os.getenv("DISCORD_BOT_TOKEN")
        or os.getenv("DISCORD_APPLICATION_ID")
        or os.getenv("DISCORD_PUBLIC_KEY")
    ):
        adapters["discord"] = DiscordAdapter()
    return adapters


def build_redis_store(redis_client: Any | None = None) -> ConversationStoreProtocol:
    from app.services.redis_client import create_redis_client
    from app.services.redis_conversation_store import RedisConversationStore

    return RedisConversationStore(redis_client or create_redis_client())


def build_conversation_store_from_env(
    *,
    default: str = "memory",
) -> ConversationStoreProtocol:
    """Select Redis or in-memory conversation store based on `KREUU_CONVERSATION_STORE`."""
    load_env()
    mode = os.getenv("KREUU_CONVERSATION_STORE", default).strip().lower()
    if mode == "redis":
        return build_redis_store()
    if mode == "memory":
        return InMemoryConversationStore()
    raise ValueError(
        f"Unsupported KREUU_CONVERSATION_STORE={mode!r}; expected 'memory' or 'redis'"
    )


def build_dispatcher_from_env() -> MessageDispatcherProtocol | None:
    """Return `CeleryDispatcher` when `KREUU_DISPATCH_MODE=celery`, else `None` (in-process)."""
    load_env()
    mode = os.getenv("KREUU_DISPATCH_MODE", "in_process").strip().lower()
    if mode == "celery":
        from app.services.dispatch import CeleryDispatcher

        return CeleryDispatcher()
    if mode == "in_process":
        return None
    raise ValueError(
        f"Unsupported KREUU_DISPATCH_MODE={mode!r}; expected 'in_process' or 'celery'"
    )


def build_router_service(
    *,
    core: Any | None = None,
    conversation_store: ConversationStoreProtocol | None = None,
    adapters: dict[Platform, PlatformAdapterProtocol] | None = None,
    permission_service: Any | None = None,
) -> MessageRouterService:
    """Router wired to KREUU Core, Redis history (by default) and env-configured adapters.

    Create one per event loop: the Redis asyncio client is bound to the loop
    it first runs on, and each Celery task runs its own loop.
    """
    load_env()
    if core is None:
        from app.core.ai.router import get_provider
        from app.core.langgraph.engine import KreuuCore

        core = KreuuCore(get_provider())
    return MessageRouterService(
        core=core,
        adapters=adapters if adapters is not None else build_adapters_from_env(),
        conversation_store=conversation_store or build_redis_store(),
        permission_service=permission_service or GroupPermissionService(default_enabled=True),
        timeouts=TimeoutConfig.from_env(),
    )
