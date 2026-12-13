import asyncio
import json
import os
from typing import Any

from redis import Redis

from app.services.celery_app import celery_app
from app.services.conversation_state import (
    CONVERSATION_STATE_TTL_SECONDS,
    conversation_state_key,
)
from app.services.redis_client import REDIS_URL, create_redis_client


@celery_app.task(name="app.services.tasks.ping")
def ping_task() -> str:
    return "pong"


@celery_app.task(name="app.services.tasks.store_conversation_state")
def store_conversation_state_task(
    conversation_id: str,
    state: dict[str, Any],
    ttl_seconds: int = CONVERSATION_STATE_TTL_SECONDS,
) -> bool:
    if ttl_seconds <= 0:
        raise ValueError("Conversation state TTL must be greater than zero")
    key = conversation_state_key(conversation_id)
    with Redis.from_url(REDIS_URL, decode_responses=True) as client:
        return bool(client.set(key, json.dumps(state), ex=ttl_seconds))


async def _run_archive_30day_memory(days: int) -> dict[str, int]:
    from app.services.postgres_archive import PostgresArchiveRepository

    repo = PostgresArchiveRepository()
    redis_client = create_redis_client()
    try:
        flushed = await repo.flush_redis_to_postgres(redis_client)
        archived_count = await repo.archive_older_than(days=days)
        return {
            "groups_scanned": flushed["groups_scanned"],
            "messages_flushed": flushed["messages_inserted"],
            "messages_archived": archived_count,
            "retention_days": days,
        }
    finally:
        await redis_client.aclose()
        await repo.aclose()


@celery_app.task(name="app.services.tasks.archive_30day_memory")
def archive_30day_memory_task(days: int | None = None) -> dict[str, int]:
    """Flush Redis group memory to PostgreSQL and mark messages older than `days` (default 30) archived."""
    resolved_days = days if days is not None else int(os.getenv("KREUU_ARCHIVE_DAYS", "30"))
    if resolved_days <= 0:
        raise ValueError("Archive window days must be greater than zero")
    return asyncio.run(_run_archive_30day_memory(resolved_days))
