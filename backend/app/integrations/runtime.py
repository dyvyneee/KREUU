"""Build a production `MessageRouterService` from environment configuration.

Used by the Celery worker (`app.services.messaging_tasks`) and available to the
FastAPI app so both sides share the same Redis-backed history, deduplication and
locks. Adapters read their credentials from the environment (see
`app/integrations/README.md`); a platform with no bot token configured is left
out.
"""

from __future__ import annotations

import os
from typing import Any

from app.core.ai.contracts import Platform
from app.services.conversation_service import GroupPermissionService
from app.services.interfaces import ConversationStoreProtocol, PlatformAdapterProtocol
from app.services.resilience import TimeoutConfig
from app.services.router_service import MessageRouterService


def build_adapters_from_env() -> dict[Platform, PlatformAdapterProtocol]:
    from app.integrations.discord.adapter import DiscordAdapter
    from app.integrations.slack.adapter import SlackAdapter
    from app.integrations.telegram.adapter import TelegramAdapter

    adapters: dict[Platform, PlatformAdapterProtocol] = {}
    if os.getenv("TELEGRAM_BOT_TOKEN"):
        adapters["telegram"] = TelegramAdapter()
    if os.getenv("SLACK_BOT_TOKEN"):
        adapters["slack"] = SlackAdapter()
    if os.getenv("DISCORD_BOT_TOKEN") or os.getenv("DISCORD_APPLICATION_ID"):
        adapters["discord"] = DiscordAdapter()
    return adapters


def build_redis_store(redis_client: Any | None = None) -> ConversationStoreProtocol:
    from app.services.redis_client import create_redis_client
    from app.services.redis_conversation_store import RedisConversationStore

    return RedisConversationStore(redis_client or create_redis_client())


def build_router_service(
    *,
    core: Any | None = None,
    conversation_store: ConversationStoreProtocol | None = None,
    adapters: dict[Platform, PlatformAdapterProtocol] | None = None,
    permission_service: Any | None = None,
) -> MessageRouterService:
    """Router wired to KREUU Core, Redis history and env-configured adapters.

    Create one per event loop: the Redis asyncio client is bound to the loop
    it first runs on, and each Celery task runs its own loop.
    """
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
