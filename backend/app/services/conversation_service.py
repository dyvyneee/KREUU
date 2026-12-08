"""Conversation Manager, Group Registry, and Permission Manager for KREUU.

Implements PDF 2 (Section 2.3):
- Conversation Manager: manages groups, conversations, memberships, and message
  history (including edit/delete tombstoning), strictly partitioned by
  `make_thread_id(platform, group_id)`.
- Permission Manager: controls private-group membership access, per-group AI
  enablement, admin roles, blocked senders, and allowed AI actions.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

from app.core.ai.contracts import ChatMessage, Platform
from app.core.langgraph.isolation import make_thread_id
from app.services.interfaces import LockPurpose

DEFAULT_ALLOWED_ACTIONS: frozenset[str] = frozenset(
    {"chat", "summarise", "research", "brainstorm", "extract_actions"}
)


@dataclass
class ConversationGroup:
    """Metadata and membership record for one isolated group conversation."""

    platform: Platform
    group_id: str
    thread_id: str
    title: str = ""
    members: set[str] = field(default_factory=set)
    admins: set[str] = field(default_factory=set)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class StoredMessage:
    """Message stored in the Conversation Manager with platform ID and tombstone flag."""

    message_id: str
    chat_message: ChatMessage
    deleted: bool = False
    edited_at: datetime | None = None


class InMemoryConversationStore:
    """In-memory Conversation Manager, history store, dedupe cache, and lock manager.

    Satisfies `ConversationStoreProtocol` and also provides rich group/conversation
    management (membership, message search, edit/delete tombstoning). Beryl/Tee can
    swap in a Redis/PostgreSQL implementation behind the same interfaces.
    """

    def __init__(
        self,
        *,
        max_messages_per_group: int = 200,
        max_dedupe_ids_per_group: int = 500,
    ) -> None:
        self._max_messages = max_messages_per_group
        self._max_dedupe = max_dedupe_ids_per_group
        self._groups: dict[str, ConversationGroup] = {}
        self._history: dict[str, deque[StoredMessage]] = {}
        self._seen_ids: dict[str, OrderedDict[str, None]] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._seq: int = 0

    def lock(
        self,
        platform: Platform,
        group_id: str,
        *,
        purpose: LockPurpose = "state",
    ) -> asyncio.Lock:
        """Return the per-group lock for `purpose` (use as `async with`).

        Process-local: only serialises work inside this Python process. Use
        `RedisConversationStore` when several API processes or Celery workers run.
        """
        key = (make_thread_id(platform, group_id), purpose)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def get_group_lock(self, platform: Platform, group_id: str) -> asyncio.Lock:
        """Backward-compatible alias for the group's short `state` lock."""
        return self.lock(platform, group_id, purpose="state")

    async def get_or_create_group(
        self,
        platform: Platform,
        group_id: str,
        *,
        title: str = "",
    ) -> ConversationGroup:
        key = make_thread_id(platform, group_id)
        group = self._groups.get(key)
        if group is None:
            group = ConversationGroup(
                platform=platform,
                group_id=group_id,
                thread_id=key,
                title=title or group_id,
            )
            self._groups[key] = group
        return group

    async def get_group(
        self,
        platform: Platform,
        group_id: str,
    ) -> ConversationGroup | None:
        return self._groups.get(make_thread_id(platform, group_id))

    async def list_groups(self, *, platform: Platform | None = None) -> list[ConversationGroup]:
        groups = list(self._groups.values())
        if platform is not None:
            return [g for g in groups if g.platform == platform]
        return groups

    async def add_member(
        self,
        platform: Platform,
        group_id: str,
        member_id: str,
        *,
        is_admin: bool = False,
    ) -> ConversationGroup:
        group = await self.get_or_create_group(platform, group_id)
        group.members.add(member_id)
        if is_admin:
            group.admins.add(member_id)
        return group

    async def remove_member(
        self,
        platform: Platform,
        group_id: str,
        member_id: str,
    ) -> None:
        group = await self.get_group(platform, group_id)
        if group is not None:
            group.members.discard(member_id)
            group.admins.discard(member_id)

    async def mark_processed_if_new(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> bool:
        """Idempotency guard: returns False if `message_id` was already processed."""
        key = make_thread_id(platform, group_id)
        seen = self._seen_ids.setdefault(key, OrderedDict())
        if message_id in seen:
            return False
        seen[message_id] = None
        while len(seen) > self._max_dedupe:
            seen.popitem(last=False)
        return True

    async def forget_processed(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> None:
        """Un-mark `message_id` so a redelivery after a failure is processed again."""
        key = make_thread_id(platform, group_id)
        seen = self._seen_ids.get(key)
        if seen is not None:
            seen.pop(message_id, None)

    async def append_message(
        self,
        platform: Platform,
        group_id: str,
        message: ChatMessage,
        *,
        message_id: str | None = None,
    ) -> None:
        """Persist a message into the isolated group history.

        Idempotent per `message_id`: storing the same platform message twice
        (e.g. a redelivery after a failed reply) keeps a single copy.
        """
        key = make_thread_id(platform, group_id)
        group = await self.get_or_create_group(platform, group_id)
        if not message.is_bot and message.sender_id:
            group.members.add(message.sender_id)

        buf = self._history.get(key)
        if buf is None:
            buf = deque(maxlen=self._max_messages)
            self._history[key] = buf

        if message_id is not None and any(item.message_id == message_id for item in buf):
            return

        if message_id is None:
            self._seq += 1
            resolved_id = f"seq-{self._seq}"
        else:
            resolved_id = message_id

        buf.append(StoredMessage(message_id=resolved_id, chat_message=message))

    async def edit_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
        new_text: str,
    ) -> bool:
        """Update an existing stored message in-place (honouring platform edits)."""
        key = make_thread_id(platform, group_id)
        buf = self._history.get(key)
        if not buf:
            return False
        for item in buf:
            if item.message_id == message_id and not item.deleted:
                item.chat_message = item.chat_message.model_copy(update={"text": new_text})
                item.edited_at = datetime.now(timezone.utc)
                return True
        return False

    async def delete_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> bool:
        """Tombstone a deleted message so it is excluded from all future AI context."""
        key = make_thread_id(platform, group_id)
        buf = self._history.get(key)
        if not buf:
            return False
        for item in buf:
            if item.message_id == message_id:
                item.deleted = True
                return True
        return False

    async def get_recent_messages(
        self,
        platform: Platform,
        group_id: str,
        *,
        limit: int = 20,
    ) -> list[ChatMessage]:
        """Return up to `limit` non-deleted recent messages for this group, oldest first."""
        if limit <= 0:
            return []
        key = make_thread_id(platform, group_id)
        buf = self._history.get(key)
        if not buf:
            return []
        active = [item.chat_message for item in buf if not item.deleted]
        return active[-limit:]

    async def get_all_messages(
        self,
        platform: Platform,
        group_id: str,
    ) -> list[ChatMessage]:
        """Return all retained non-deleted messages for this isolated group, oldest first."""
        key = make_thread_id(platform, group_id)
        buf = self._history.get(key)
        if not buf:
            return []
        return [item.chat_message for item in buf if not item.deleted]


# Alias matching PDF 2 (Section 2.3: Conversation Manager)
ConversationManager = InMemoryConversationStore


class GroupPermissionService:
    """Permission Manager controlling private group access, AI toggle, and actions.

    Enforces:
    - Per-group AI enable/disable (`default_enabled` or explicit allow/deny).
    - Private group membership enforcement (unauthorised users cannot access or
      trigger AI in a private group).
    - Per-group action allowlists (`chat`, `summarise`, `research`, `admin`, etc.).
    - Group admin role management and sender blocklists.

    This service is the single owner of permission data (AI toggle, private
    membership, action allowlists, blocklist). Admin roles may also come from the
    Conversation Manager: pass `group_registry` (an `InMemoryConversationStore`)
    and anyone recorded there with `add_member(..., is_admin=True)` is an admin.
    """

    def __init__(
        self,
        *,
        default_enabled: bool = True,
        enabled_groups: Iterable[tuple[Platform, str]] = (),
        disabled_groups: Iterable[tuple[Platform, str]] = (),
        blocked_senders: Iterable[tuple[Platform, str]] = (),
        group_registry: InMemoryConversationStore | None = None,
    ) -> None:
        self._registry = group_registry
        self._default_enabled = default_enabled
        self._enabled: set[str] = {
            make_thread_id(platform, group_id) for platform, group_id in enabled_groups
        }
        self._disabled: set[str] = {
            make_thread_id(platform, group_id) for platform, group_id in disabled_groups
        }
        self._blocked_senders: set[tuple[str, str]] = {
            (platform, sender_id) for platform, sender_id in blocked_senders
        }
        self._private_members: dict[str, set[str]] = {}
        self._group_admins: dict[str, set[str]] = {}
        self._group_actions: dict[str, set[str]] = {}

    def enable_group(self, platform: Platform, group_id: str) -> None:
        key = make_thread_id(platform, group_id)
        self._disabled.discard(key)
        self._enabled.add(key)

    def disable_group(self, platform: Platform, group_id: str) -> None:
        key = make_thread_id(platform, group_id)
        self._enabled.discard(key)
        self._disabled.add(key)

    def set_private_group(
        self,
        platform: Platform,
        group_id: str,
        *,
        allowed_members: Iterable[str],
    ) -> None:
        """Restrict a private group so only listed members may access or invoke AI."""
        key = make_thread_id(platform, group_id)
        self._private_members[key] = set(allowed_members)

    def add_private_member(self, platform: Platform, group_id: str, sender_id: str) -> None:
        key = make_thread_id(platform, group_id)
        self._private_members.setdefault(key, set()).add(sender_id)

    def grant_admin(self, platform: Platform, group_id: str, sender_id: str) -> None:
        key = make_thread_id(platform, group_id)
        self._group_admins.setdefault(key, set()).add(sender_id)

    async def is_group_admin(self, platform: Platform, group_id: str, sender_id: str) -> bool:
        key = make_thread_id(platform, group_id)
        if sender_id in self._group_admins.get(key, set()):
            return True
        if self._registry is not None:
            group = await self._registry.get_group(platform, group_id)
            return group is not None and sender_id in group.admins
        return False

    def set_allowed_actions(
        self,
        platform: Platform,
        group_id: str,
        actions: Iterable[str],
    ) -> None:
        key = make_thread_id(platform, group_id)
        self._group_actions[key] = {a.strip().lower() for a in actions}

    def block_sender(self, platform: Platform, sender_id: str) -> None:
        self._blocked_senders.add((platform, sender_id))

    def unblock_sender(self, platform: Platform, sender_id: str) -> None:
        self._blocked_senders.discard((platform, sender_id))

    def _is_group_enabled(self, platform: Platform, group_id: str) -> bool:
        key = make_thread_id(platform, group_id)
        if key in self._disabled:
            return False
        if key in self._enabled:
            return True
        return self._default_enabled

    def _is_member_authorised(self, platform: Platform, group_id: str, sender_id: str) -> bool:
        key = make_thread_id(platform, group_id)
        if key not in self._private_members:
            return True
        return sender_id in self._private_members[key]

    async def can_access_conversation(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
    ) -> bool:
        if (platform, sender_id) in self._blocked_senders:
            return False
        return self._is_member_authorised(platform, group_id, sender_id)

    async def can_record_context(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
    ) -> bool:
        if not await self.can_access_conversation(platform, group_id, sender_id):
            return False
        return self._is_group_enabled(platform, group_id)

    async def can_respond(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
    ) -> bool:
        if not await self.can_access_conversation(platform, group_id, sender_id):
            return False
        return self._is_group_enabled(platform, group_id)

    async def can_perform_action(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
        action: str,
    ) -> bool:
        if not await self.can_respond(platform, group_id, sender_id):
            return False
        normalised = action.strip().lower()
        if normalised == "admin":
            return await self.is_group_admin(platform, group_id, sender_id)
        key = make_thread_id(platform, group_id)
        allowed = self._group_actions.get(key, DEFAULT_ALLOWED_ACTIONS)
        return normalised in allowed


# Alias matching PDF 2 (Section 2.3: Permission Manager)
PermissionManager = GroupPermissionService
