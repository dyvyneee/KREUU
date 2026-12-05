import json
from typing import Any

from redis import Redis

from app.services.celery_app import celery_app
from app.services.conversation_state import (
    CONVERSATION_STATE_TTL_SECONDS,
    conversation_state_key,
)
from app.services.redis_client import REDIS_URL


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
