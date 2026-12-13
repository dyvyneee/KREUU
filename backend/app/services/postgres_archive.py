"""PostgreSQL permanent conversation archival & 30-day memory recall for KREUU.

Mirrors every group message, edit, and deletion into PostgreSQL (`conversations`,
`participants`, `messages` with `body_tsv` GIN full-text index) alongside Redis:
- Hot path stays fast in Redis (`RedisConversationStore`, 500 msgs / 30d TTL).
- If Redis is empty (cold start or after 30-day TTL expiry), reads hydrate
  automatically from PostgreSQL.
- `search_messages()` queries PostgreSQL's `body_tsv` GIN index so KREUU can
  recall relevant older discussions from archived history (>500 msgs / >30 days).
- `archive_older_than(days=30)` + `flush_redis_to_postgres()` guarantee every
  30-day window is safely backed up in PostgreSQL and marked archived.
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

from sqlalchemy import and_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.ai.contracts import ChatMessage, Platform
from app.core.config import Settings
from app.db.database import build_async_database_config
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.participant import Participant
from app.services.interfaces import ConversationStoreProtocol

logger = logging.getLogger(__name__)


class PostgresArchiveRepository:
    """Async PostgreSQL repository for permanent group message history & archival."""

    def __init__(
        self,
        *,
        engine: AsyncEngine | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._owns_engine = engine is None and session_factory is None
        if session_factory is not None:
            self._engine = engine
            self._sessions = session_factory
        else:
            if engine is None:
                settings = Settings()
                url, connect_args = build_async_database_config(settings.postgres_asyncpg_url())
                engine = create_async_engine(url, pool_pre_ping=True, connect_args=connect_args)
            self._engine = engine
            self._sessions = async_sessionmaker(
                bind=engine,
                expire_on_commit=False,
                autoflush=False,
            )

    async def aclose(self) -> None:
        if self._owns_engine and self._engine is not None:
            await self._engine.dispose()

    async def _get_or_create_conversation(
        self,
        session: AsyncSession,
        platform: str,
        group_id: str,
    ) -> Conversation:
        res = await session.execute(
            select(Conversation).where(
                and_(Conversation.platform == platform, Conversation.external_id == group_id)
            )
        )
        conv = res.scalar_one_or_none()
        if conv is not None:
            return conv

        conv = Conversation(
            id=uuid.uuid4(),
            platform=platform,
            external_id=group_id,
            title=f"{platform}:{group_id}",
        )
        try:
            async with session.begin_nested():
                session.add(conv)
                await session.flush()
            return conv
        except IntegrityError:
            res = await session.execute(
                select(Conversation).where(
                    and_(Conversation.platform == platform, Conversation.external_id == group_id)
                )
            )
            return res.scalar_one()

    async def _get_or_create_participant(
        self,
        session: AsyncSession,
        conversation_id: uuid.UUID,
        *,
        sender_id: str,
        sender_name: str,
        is_bot: bool,
    ) -> Participant:
        kind = "ai" if is_bot else "human"
        ext_sender = (sender_id or ("kreuu" if is_bot else "unknown"))[:128]
        disp = (sender_name or ("KREUU" if is_bot else ext_sender))[:150]

        res = await session.execute(
            select(Participant).where(
                and_(
                    Participant.conversation_id == conversation_id,
                    Participant.kind == kind,
                    Participant.external_sender_id == ext_sender,
                )
            )
        )
        participant = res.scalar_one_or_none()
        if participant is not None:
            if disp and participant.display_name != disp:
                participant.display_name = disp
            return participant

        participant = Participant(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            kind=kind,
            role="assistant" if is_bot else "member",
            external_sender_id=ext_sender,
            display_name=disp,
        )
        session.add(participant)
        await session.flush()
        return participant

    async def record_message(
        self,
        platform: str,
        group_id: str,
        message: ChatMessage,
        *,
        message_id: str | None = None,
    ) -> bool:
        """Persist one message idempotently (returns True if inserted, False if duplicate)."""
        async with self._sessions() as session:
            conv = await self._get_or_create_conversation(session, platform, group_id)
            if message_id:
                existing = await session.execute(
                    select(Message.id).where(
                        and_(
                            Message.conversation_id == conv.id,
                            Message.external_id == message_id,
                        )
                    )
                )
                if existing.scalar_one_or_none() is not None:
                    await session.commit()
                    return False

            participant = await self._get_or_create_participant(
                session,
                conv.id,
                sender_id=message.sender_id,
                sender_name=message.sender_name,
                is_bot=message.is_bot,
            )

            created_at = message.sent_at
            if created_at is not None and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)

            row = Message(
                id=uuid.uuid4(),
                conversation_id=conv.id,
                participant_id=participant.id,
                external_id=message_id,
                body=message.text,
                created_at=created_at or datetime.now(timezone.utc),
            )
            try:
                async with session.begin_nested():
                    session.add(row)
                    await session.flush()
                await session.commit()
                return True
            except IntegrityError:
                await session.commit()
                return False

    async def edit_message(
        self,
        platform: str,
        group_id: str,
        message_id: str,
        new_text: str,
    ) -> bool:
        async with self._sessions() as session:
            conv_res = await session.execute(
                select(Conversation.id).where(
                    and_(Conversation.platform == platform, Conversation.external_id == group_id)
                )
            )
            conv_id = conv_res.scalar_one_or_none()
            if conv_id is None:
                return False
            res = await session.execute(
                update(Message)
                .where(
                    and_(
                        Message.conversation_id == conv_id,
                        Message.external_id == message_id,
                        Message.deleted_at.is_(None),
                    )
                )
                .values(body=new_text, edited_at=datetime.now(timezone.utc))
            )
            await session.commit()
            return (res.rowcount or 0) > 0

    async def delete_message(
        self,
        platform: str,
        group_id: str,
        message_id: str,
    ) -> bool:
        async with self._sessions() as session:
            conv_res = await session.execute(
                select(Conversation.id).where(
                    and_(Conversation.platform == platform, Conversation.external_id == group_id)
                )
            )
            conv_id = conv_res.scalar_one_or_none()
            if conv_id is None:
                return False
            res = await session.execute(
                update(Message)
                .where(
                    and_(
                        Message.conversation_id == conv_id,
                        Message.external_id == message_id,
                        Message.deleted_at.is_(None),
                    )
                )
                .values(deleted_at=datetime.now(timezone.utc))
            )
            await session.commit()
            return (res.rowcount or 0) > 0

    async def get_recent_messages(
        self,
        platform: str,
        group_id: str,
        *,
        limit: int = 15,
    ) -> list[ChatMessage]:
        """Return the latest non-deleted messages for one isolated group, oldest-first."""
        if limit <= 0:
            return []
        async with self._sessions() as session:
            stmt = (
                select(
                    Message.body,
                    Message.created_at,
                    Participant.kind,
                    Participant.external_sender_id,
                    Participant.display_name,
                )
                .join(Conversation, Message.conversation_id == Conversation.id)
                .join(Participant, Message.participant_id == Participant.id)
                .where(
                    and_(
                        Conversation.platform == platform,
                        Conversation.external_id == group_id,
                        Message.deleted_at.is_(None),
                    )
                )
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
            rows = list((await session.execute(stmt)).all())
            rows.reverse()
            return [
                ChatMessage(
                    sender_id=ext_id or ("kreuu" if kind == "ai" else "unknown"),
                    sender_name=disp or ("KREUU" if kind == "ai" else (ext_id or "Member")),
                    text=body,
                    sent_at=created_at,
                    is_bot=(kind == "ai"),
                )
                for body, created_at, kind, ext_id, disp in rows
            ]

    async def search_messages(
        self,
        platform: str,
        group_id: str,
        query: str,
        *,
        limit: int = 5,
    ) -> list[ChatMessage]:
        """Full-text search PostgreSQL archived history for one isolated group."""
        cleaned = (query or "").strip()
        if not cleaned or limit <= 0:
            return []
        async with self._sessions() as session:
            stmt = text(
                """
                SELECT m.body, m.created_at, p.kind, p.external_sender_id, p.display_name
                FROM messages m
                JOIN conversations c ON m.conversation_id = c.id
                JOIN participants p ON m.participant_id = p.id
                WHERE c.platform = :platform
                  AND c.external_id = :group_id
                  AND m.deleted_at IS NULL
                  AND m.body_tsv @@ websearch_to_tsquery('english', :query)
                ORDER BY ts_rank(m.body_tsv, websearch_to_tsquery('english', :query)) DESC,
                         m.created_at DESC
                LIMIT :limit
                """
            )
            rows = list(
                (
                    await session.execute(
                        stmt,
                        {
                            "platform": platform,
                            "group_id": group_id,
                            "query": cleaned,
                            "limit": limit,
                        },
                    )
                ).all()
            )
            rows.sort(key=lambda r: r[1] or datetime.min.replace(tzinfo=timezone.utc))
            return [
                ChatMessage(
                    sender_id=ext_id or ("kreuu" if kind == "ai" else "unknown"),
                    sender_name=disp or ("KREUU" if kind == "ai" else (ext_id or "Member")),
                    text=body,
                    sent_at=created_at,
                    is_bot=(kind == "ai"),
                )
                for body, created_at, kind, ext_id, disp in rows
            ]

    async def archive_older_than(self, *, days: int = 30) -> int:
        """Mark active messages older than `days` as archived (retaining full searchability)."""
        if days <= 0:
            raise ValueError("days must be greater than zero")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        now = datetime.now(timezone.utc)
        async with self._sessions() as session:
            res = await session.execute(
                update(Message)
                .where(and_(Message.archived_at.is_(None), Message.created_at < cutoff))
                .values(archived_at=now)
            )
            await session.commit()
            return int(res.rowcount or 0)

    async def flush_redis_to_postgres(self, redis_client: Any) -> dict[str, int]:
        """Backfill any Redis-retained group messages into PostgreSQL before TTL expiry."""
        groups_scanned = 0
        messages_inserted = 0
        cursor = 0

        while True:
            cursor, keys = await redis_client.scan(
                cursor=cursor, match="kreuu:connect:*:*:order", count=100
            )
            for order_key in keys:
                parts = str(order_key).split(":")
                # Format: kreuu:connect:<platform>:<group_id>:order
                if len(parts) < 5:
                    continue
                platform = parts[2]
                group_id = ":".join(parts[3:-1])
                msgs_key = f"kreuu:connect:{platform}:{group_id}:msgs"
                groups_scanned += 1

                ids = await redis_client.lrange(order_key, 0, -1)
                if not ids:
                    continue
                raw_items = await redis_client.hmget(msgs_key, ids)
                for msg_id, raw in zip(ids, raw_items):
                    if not raw:
                        continue
                    try:
                        data = json.loads(raw)
                        if isinstance(data, dict) and data.get("deleted"):
                            continue
                        msg_payload = data["m"] if isinstance(data, dict) and "m" in data else data
                        chat_msg = ChatMessage.model_validate(msg_payload)
                    except Exception:
                        continue
                    inserted = await self.record_message(
                        platform, group_id, chat_msg, message_id=str(msg_id)
                    )
                    if inserted:
                        messages_inserted += 1

            if cursor == 0:
                break

        return {"groups_scanned": groups_scanned, "messages_inserted": messages_inserted}


class ArchivedConversationStore:
    """Decorator wrapping a fast primary store (Redis) with permanent PostgreSQL archival."""

    def __init__(
        self,
        primary: ConversationStoreProtocol,
        archive: PostgresArchiveRepository,
    ) -> None:
        self._primary = primary
        self._archive = archive

    @property
    def _redis(self) -> Any:
        return getattr(self._primary, "_redis", None)

    async def aclose(self) -> None:
        close_redis = getattr(self._redis, "aclose", None)
        if close_redis is not None:
            await close_redis()
        await self._archive.aclose()

    async def append_message(
        self,
        platform: Platform,
        group_id: str,
        message: ChatMessage,
        *,
        message_id: str | None = None,
    ) -> None:
        await self._primary.append_message(platform, group_id, message, message_id=message_id)
        try:
            await self._archive.record_message(platform, group_id, message, message_id=message_id)
        except Exception:  # noqa: BLE001 - archive is best-effort on live path
            logger.warning(
                "Could not archive %s message %s to PostgreSQL",
                platform,
                message_id,
                exc_info=True,
            )

    async def edit_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
        new_text: str,
    ) -> bool:
        updated = await self._primary.edit_message(platform, group_id, message_id, new_text)
        try:
            pg_updated = await self._archive.edit_message(platform, group_id, message_id, new_text)
            return updated or pg_updated
        except Exception:  # noqa: BLE001
            logger.warning("Could not mirror edit %s to PostgreSQL", message_id, exc_info=True)
            return updated

    async def delete_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> bool:
        deleted = await self._primary.delete_message(platform, group_id, message_id)
        try:
            pg_deleted = await self._archive.delete_message(platform, group_id, message_id)
            return deleted or pg_deleted
        except Exception:  # noqa: BLE001
            logger.warning("Could not mirror delete %s to PostgreSQL", message_id, exc_info=True)
            return deleted

    async def get_recent_messages(
        self,
        platform: Platform,
        group_id: str,
        *,
        limit: int = 15,
    ) -> list[ChatMessage]:
        messages = await self._primary.get_recent_messages(platform, group_id, limit=limit)
        if messages:
            return messages
        try:
            return await self._archive.get_recent_messages(platform, group_id, limit=limit)
        except Exception:  # noqa: BLE001
            logger.warning("Could not hydrate %s:%s from PostgreSQL", platform, group_id, exc_info=True)
            return []

    async def get_all_messages(self, platform: Platform, group_id: str) -> list[ChatMessage]:
        get_all = getattr(self._primary, "get_all_messages", None)
        if get_all is not None:
            messages = await get_all(platform, group_id)
            if messages:
                return messages
        try:
            return await self._archive.get_recent_messages(platform, group_id, limit=50)
        except Exception:  # noqa: BLE001
            logger.warning("Could not hydrate full history for %s:%s", platform, group_id, exc_info=True)
            return []

    async def search_archived_messages(
        self,
        platform: Platform,
        group_id: str,
        query: str,
        *,
        limit: int = 5,
    ) -> list[ChatMessage]:
        try:
            return await self._archive.search_messages(platform, group_id, query, limit=limit)
        except Exception:  # noqa: BLE001
            logger.warning("Could not search PostgreSQL archive for %s:%s", platform, group_id, exc_info=True)
            return []

    async def mark_processed_if_new(self, platform: Platform, group_id: str, message_id: str) -> bool:
        return await self._primary.mark_processed_if_new(platform, group_id, message_id)

    async def forget_processed(self, platform: Platform, group_id: str, message_id: str) -> None:
        await self._primary.forget_processed(platform, group_id, message_id)

    async def remember_untriggered(self, platform: Platform, group_id: str, message_id: str) -> None:
        fn = getattr(self._primary, "remember_untriggered", None)
        if fn is not None:
            await fn(platform, group_id, message_id)

    async def consume_untriggered(self, platform: Platform, group_id: str, message_id: str) -> bool:
        fn = getattr(self._primary, "consume_untriggered", None)
        if fn is not None:
            return bool(await fn(platform, group_id, message_id))
        return False

    @asynccontextmanager
    async def lock(
        self,
        platform: Platform,
        group_id: str,
        *,
        purpose: str = "group",
    ) -> AsyncIterator[None]:
        async with self._primary.lock(platform, group_id, purpose=purpose):
            yield
