import asyncio

import pytest

from app.services import cache
from app.services.conversation_state import (
    CONVERSATION_STATE_TTL_SECONDS,
    delete_conversation_state,
    get_conversation_state,
    set_conversation_state,
)


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.expirations = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ex):
        self.values[key] = value
        self.expirations[key] = ex

    async def delete(self, key):
        return int(self.values.pop(key, None) is not None)


def test_conversation_state_round_trip_and_ttl(monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr(cache, "redis_client", client)
    state = {"messages": [{"role": "user", "content": "hello"}]}

    async def exercise_state():
        await set_conversation_state("conv-123", state)
        assert await get_conversation_state("conv-123") == state
        assert client.expirations["conversation:conv-123:state"] == (
            CONVERSATION_STATE_TTL_SECONDS
        )
        assert await delete_conversation_state("conv-123") is True
        assert await get_conversation_state("conv-123") is None

    asyncio.run(exercise_state())


def test_conversation_state_is_namespaced_by_conversation(monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr(cache, "redis_client", client)

    async def exercise_state():
        await set_conversation_state("one", {"value": 1})
        await set_conversation_state("two", {"value": 2})
        assert await get_conversation_state("one") == {"value": 1}
        assert await get_conversation_state("two") == {"value": 2}

    asyncio.run(exercise_state())


@pytest.mark.parametrize(
    "conversation_id,ttl_seconds",
    [("", 60), ("   ", 60), ("valid-id", 0), ("valid-id", -1)],
)
def test_conversation_state_rejects_empty_id_or_nonpositive_ttl(
    conversation_id, ttl_seconds
):
    async def exercise_state():
        with pytest.raises(ValueError):
            await set_conversation_state(conversation_id, {}, ttl_seconds)

    asyncio.run(exercise_state())
