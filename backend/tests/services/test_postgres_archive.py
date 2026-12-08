"""Tests for ArchivedConversationStore, ContextManager archive recall, and 30-day archival task."""

from __future__ import annotations

import asyncio

import pytest

from app.core.ai.contracts import ChatMessage
from app.services.celery_app import celery_app
from app.services.context_service import ContextManager
from app.services.conversation_service import InMemoryConversationStore
from app.services.postgres_archive import ArchivedConversationStore


def run(coro):
    return asyncio.run(coro)


class FakeArchiveRepo:
    def __init__(self) -> None:
        self.messages: dict[tuple[str, str], list[tuple[str | None, ChatMessage]]] = {}
        self.edits: list[tuple[str, str, str, str]] = []
        self.deletes: list[tuple[str, str, str]] = []
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True

    async def record_message(self, platform, group_id, message, *, message_id=None) -> bool:
        bucket = self.messages.setdefault((platform, group_id), [])
        if message_id and any(mid == message_id for mid, _ in bucket):
            return False
        bucket.append((message_id, message))
        return True

    async def edit_message(self, platform, group_id, message_id, new_text) -> bool:
        self.edits.append((platform, group_id, message_id, new_text))
        bucket = self.messages.get((platform, group_id), [])
        for idx, (mid, msg) in enumerate(bucket):
            if mid == message_id:
                bucket[idx] = (mid, msg.model_copy(update={"text": new_text}))
                return True
        return False

    async def delete_message(self, platform, group_id, message_id) -> bool:
        self.deletes.append((platform, group_id, message_id))
        bucket = self.messages.get((platform, group_id), [])
        before = len(bucket)
        self.messages[(platform, group_id)] = [(mid, m) for mid, m in bucket if mid != message_id]
        return len(self.messages[(platform, group_id)]) < before

    async def get_recent_messages(self, platform, group_id, *, limit=15) -> list[ChatMessage]:
        return [m for _, m in self.messages.get((platform, group_id), [])[-limit:]]

    async def search_messages(self, platform, group_id, query, *, limit=5) -> list[ChatMessage]:
        q = query.lower()
        hits = [
            m
            for _, m in self.messages.get((platform, group_id), [])
            if any(word in m.text.lower() for word in q.split() if len(word) >= 3)
        ]
        return hits[:limit]


def test_archived_store_mirrors_writes_and_hydrates_on_cold_primary():
    primary = InMemoryConversationStore()
    archive = FakeArchiveRepo()
    store = ArchivedConversationStore(primary, archive)

    msg = ChatMessage(sender_id="u1", sender_name="Quadri", text="We chose OptiPlex for KREUU.")
    run(store.append_message("telegram", "-1001", msg, message_id="m1"))
    assert len(archive.messages[("telegram", "-1001")]) == 1

    # Simulate cold Redis (fresh empty primary store) -> hydrates seamlessly from Postgres archive!
    cold_store = ArchivedConversationStore(InMemoryConversationStore(), archive)
    hydrated = run(cold_store.get_recent_messages("telegram", "-1001", limit=10))
    assert len(hydrated) == 1
    assert hydrated[0].text == "We chose OptiPlex for KREUU."

    # Edits & deletes propagate to archive too
    assert run(cold_store.edit_message("telegram", "-1001", "m1", "Updated OptiPlex note")) is True
    assert run(cold_store.get_recent_messages("telegram", "-1001", limit=10))[0].text == "Updated OptiPlex note"
    assert run(cold_store.delete_message("telegram", "-1001", "m1")) is True
    assert run(cold_store.get_recent_messages("telegram", "-1001", limit=10)) == []


def test_context_manager_recalls_older_archived_messages_isolated_to_group():
    primary = InMemoryConversationStore()
    archive = FakeArchiveRepo()
    # Older archived message in Postgres (no longer in hot primary store!)
    run(
        archive.record_message(
            "slack",
            "T1-C1",
            ChatMessage(sender_id="u1", sender_name="Ada", text="We decided pricing is 15 dollars monthly."),
            message_id="old-1",
        )
    )
    # Message in a DIFFERENT group with matching keyword — must NEVER leak!
    run(
        archive.record_message(
            "slack",
            "T2-C9",
            ChatMessage(sender_id="u9", sender_name="Mallory", text="Secret pricing is 999 dollars."),
            message_id="other-1",
        )
    )

    store = ArchivedConversationStore(primary, archive)
    run(
        primary.append_message(
            "slack",
            "T1-C1",
            ChatMessage(sender_id="u2", sender_name="Quadri", text="Good morning team!"),
            message_id="new-1",
        )
    )

    ctx = ContextManager(store, recent_limit=5, relevant_older_limit=3)
    assembled = run(ctx.build_context("slack", "T1-C1", query_text="What pricing did we agree on?"))
    texts = [m.text for m in assembled]
    assert "We decided pricing is 15 dollars monthly." in texts
    assert "Good morning team!" in texts
    assert "Secret pricing is 999 dollars." not in texts


def test_celery_beat_registers_daily_30day_archival_schedule():
    schedule = celery_app.conf.beat_schedule
    assert "archive-30day-group-memory-daily" in schedule
    assert schedule["archive-30day-group-memory-daily"]["task"] == "app.services.tasks.archive_30day_memory"


def test_flush_redis_to_postgres_reads_redis_conversation_store_envelope():
    fakeredis_aioredis = pytest.importorskip("fakeredis.aioredis")
    from app.services.postgres_archive import PostgresArchiveRepository
    from app.services.redis_conversation_store import RedisConversationStore

    async def exercise():
        fake_redis = fakeredis_aioredis.FakeRedis(decode_responses=True)
        redis_store = RedisConversationStore(fake_redis)
        await redis_store.append_message(
            "telegram",
            "-100999",
            ChatMessage(sender_id="u1", sender_name="Quadri", text="Archive me"),
            message_id="m1",
        )
        await redis_store.append_message(
            "telegram",
            "-100999",
            ChatMessage(sender_id="u2", sender_name="Ada", text="Delete me"),
            message_id="m2",
        )
        await redis_store.delete_message("telegram", "-100999", "m2")

        recorded: list[tuple[str, str, str, str]] = []
        repo = PostgresArchiveRepository.__new__(PostgresArchiveRepository)

        async def fake_record(platform, group_id, message, *, message_id=None):
            recorded.append((platform, group_id, message_id, message.text))
            return True

        repo.record_message = fake_record  # type: ignore[method-assign]
        summary = await repo.flush_redis_to_postgres(fake_redis)
        await fake_redis.aclose()
        return summary, recorded

    summary, recorded = run(exercise())
    assert summary == {"groups_scanned": 1, "messages_inserted": 1}
    assert recorded == [("telegram", "-100999", "m1", "Archive me")]
