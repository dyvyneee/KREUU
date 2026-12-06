from typing import Any

from app.services.cache import delete_cached_value, get_cached_json, set_cached_json

CONVERSATION_STATE_TTL_SECONDS = 3600


def conversation_state_key(conversation_id: str) -> str:
    conversation_id = conversation_id.strip()
    if not conversation_id:
        raise ValueError("Conversation ID must not be empty")
    return f"conversation:{conversation_id}:state"


async def get_conversation_state(conversation_id: str) -> dict[str, Any] | None:
    state = await get_cached_json(conversation_state_key(conversation_id))
    if state is None:
        return None
    if not isinstance(state, dict):
        raise ValueError("Stored conversation state must be a JSON object")
    return state


async def set_conversation_state(
    conversation_id: str,
    state: dict[str, Any],
    ttl_seconds: int = CONVERSATION_STATE_TTL_SECONDS,
) -> None:
    if not isinstance(state, dict):
        raise TypeError("Conversation state must be a dictionary")
    await set_cached_json(
        conversation_state_key(conversation_id),
        state,
        ttl_seconds,
    )


async def delete_conversation_state(conversation_id: str) -> bool:
    return await delete_cached_value(conversation_state_key(conversation_id))
