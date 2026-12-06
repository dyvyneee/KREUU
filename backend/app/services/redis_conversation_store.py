"""Redis-backed conversation store shared by API processes and Celery workers.

Implements `ConversationStoreProtocol` on Beryl's Redis client
(`app.services.redis_client`) so message history, deduplication, Slack
mention-upgrade markers and per-group locks are shared across every process,
and survive restarts for `history_ttl_seconds`.

Layout per group (`thread = make_thread_id(platform, group_id)`):

    kreuu:connect:<thread>:order          LIST  message IDs, oldest first
    kreuu:connect:<thread>:msgs           HASH  message ID -> JSON record
    kreuu:connect:<thread>:seen:<id>      STR   dedupe marker (TTL)
    kreuu:connect:<thread>:untrig:<id>    STR   recorded-but-not-triggered marker (TTL)
    kreuu:connect:<thread>:lock:<purpose> Redis lock

Long-term storage in PostgreSQL can sit behind the same protocol once the
message models are merged; the router and context search need no changes.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.ai.contracts import ChatMessage, Platform
from app.core.langgraph.isolation import make_thread_id
from app.services.interfaces import LockPurpose

KEY_PREFIX = "kreuu:connect"


class RedisConversationStore:
    """`ConversationStoreProtocol` implementation backed by `redis.asyncio`."""

    def __init__(
        self,
        client: Any,
        *,
        max_messages_per_group: int = 500,
        history_ttl_seconds: int = 30 * 24 * 3600,
        dedupe_ttl_seconds: int = 3 * 24 * 3600,
        untriggered_ttl_seconds: int = 3600,
        state_lock_timeout_seconds: float = 30.0,
        reply_lock_timeout_seconds: float = 300.0,
    ) -> None:
        """`client` is a `redis.asyncio.Redis` created with `decode_responses=True`.

        Lock timeouts are both how long a lock may be held (it auto-expires if a
        worker dies) and how long to wait for it. The reply lock must outlast an
        AI call plus delivery retries.
        """
        self._redis = client
        self._max_messages = max_messages_per_group
        self._history_ttl = history_ttl_seconds
        self._dedupe_ttl = dedupe_ttl_seconds
        self._untriggered_ttl = untriggered_ttl_seconds
        self._lock_timeouts: dict[str, float] = {
            "state": state_lock_timeout_seconds,
            "reply": reply_lock_timeout_seconds,
        }

    # ----------------------------------------------------------------- keys

    @staticmethod
    def _base(platform: Platform, group_id: str) -> str:
        return f"{KEY_PREFIX}:{make_thread_id(platform, group_id)}"

    # ---------------------------------------------------------------- locks

    def lock(
        self,
        platform: Platform,
        group_id: str,
        *,
        purpose: LockPurpose = "state",
    ) -> Any:
        timeout = self._lock_timeouts[purpose]
        return self._redis.lock(
            f"{self._base(platform, group_id)}:lock:{purpose}",
            timeout=timeout,
            blocking_timeout=timeout,
        )

    # --------------------------------------------------------------- dedupe

    async def mark_processed_if_new(self, platform: Platform, group_id: str, message_id: str) -> bool:
        key = f"{self._base(platform, group_id)}:seen:{message_id}"
        return bool(await self._redis.set(key, "1", nx=True, ex=self._dedupe_ttl))

    async def forget_processed(self, platform: Platform, group_id: str, message_id: str) -> None:
        await self._redis.delete(f"{self._base(platform, group_id)}:seen:{message_id}")

    async def remember_untriggered(self, platform: Platform, group_id: str, message_id: str) -> None:
        key = f"{self._base(platform, group_id)}:untrig:{message_id}"
        await self._redis.set(key, "1", ex=self._untriggered_ttl)

    async def consume_untriggered(self, platform: Platform, group_id: str, message_id: str) -> bool:
        key = f"{self._base(platform, group_id)}:untrig:{message_id}"
        return bool(await self._redis.delete(key))

    # -------------------------------------------------------------- history

    async def append_message(
        self,
        platform: Platform,
        group_id: str,
        message: ChatMessage,
        *,
        message_id: str | None = None,
    ) -> None:
        base = self._base(platform, group_id)
        order_key, msgs_key = f"{base}:order", f"{base}:msgs"
        if message_id is None:
            message_id = f"seq-{await self._redis.incr(f'{base}:seq')}"

        record = json.dumps({"m": message.model_dump(mode="json"), "deleted": False})
        if not await self._redis.hsetnx(msgs_key, message_id, record):
            return  # already stored: appends are idempotent per message ID

        length = await self._redis.rpush(order_key, message_id)
        overflow = length - self._max_messages
        if overflow > 0:
            dropped = await self._redis.lpop(order_key, overflow)
            if dropped:
                await self._redis.hdel(msgs_key, *dropped)
        await self._redis.expire(order_key, self._history_ttl)
        await self._redis.expire(msgs_key, self._history_ttl)

    async def _load(self, platform: Platform, group_id: str, message_id: str) -> dict[str, Any] | None:
        raw = await self._redis.hget(f"{self._base(platform, group_id)}:msgs", message_id)
        return json.loads(raw) if raw else None

    async def edit_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
        new_text: str,
    ) -> bool:
        record = await self._load(platform, group_id, message_id)
        if record is None or record.get("deleted"):
            return False
        record["m"]["text"] = new_text
        await self._redis.hset(f"{self._base(platform, group_id)}:msgs", message_id, json.dumps(record))
        return True

    async def delete_message(self, platform: Platform, group_id: str, message_id: str) -> bool:
        record = await self._load(platform, group_id, message_id)
        if record is None:
            return False
        record["deleted"] = True
        record["m"]["text"] = ""  # don't keep deleted content around
        await self._redis.hset(f"{self._base(platform, group_id)}:msgs", message_id, json.dumps(record))
        return True

    async def get_all_messages(self, platform: Platform, group_id: str) -> list[ChatMessage]:
        base = self._base(platform, group_id)
        ids = await self._redis.lrange(f"{base}:order", 0, -1)
        if not ids:
            return []
        raws = await self._redis.hmget(f"{base}:msgs", ids)
        messages: list[ChatMessage] = []
        for raw in raws:
            if not raw:
                continue
            record = json.loads(raw)
            if record.get("deleted"):
                continue
            messages.append(ChatMessage.model_validate(record["m"]))
        return messages

    async def get_recent_messages(
        self,
        platform: Platform,
        group_id: str,
        *,
        limit: int = 20,
    ) -> list[ChatMessage]:
        if limit <= 0:
            return []
        return (await self.get_all_messages(platform, group_id))[-limit:]
