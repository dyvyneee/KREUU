"""Central KREUU Connect message routing & orchestration service.

Bridges external messaging adapters (`app/integrations/`), conversation/permission
services (`app/services/`), and KREUU Core (`app/core/langgraph/engine.py`) with:
- webhook signature verification & normalisation
- idempotent message deduplication
- bot self-reply loop prevention
- per-group serialisation locks (no overlapping replies in one group)
- strict permission & group-isolation checks
- timeout & exponential-backoff retry handling for both AI generation and delivery
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping

from app.core.ai.contracts import ChatMessage, CoreRequest, Platform
from app.core.langgraph.isolation import make_thread_id
from app.services.context_service import ContextManager
from app.services.conversation_service import (
    GroupPermissionService,
    InMemoryConversationStore,
)
from app.services.exceptions import UnsupportedPlatformError
from app.services.interfaces import (
    AICoreProtocol,
    ConversationStoreProtocol,
    InboundMessage,
    OutboundMessage,
    PermissionServiceProtocol,
    PlatformAdapterProtocol,
    RoutingResult,
)
from app.services.resilience import RetryPolicy, TimeoutConfig, execute_with_retry

logger = logging.getLogger(__name__)


class MessageRouterService:
    """Routes normalised platform events to KREUU Core and delivers replies back."""

    def __init__(
        self,
        *,
        core: AICoreProtocol,
        adapters: Mapping[Platform, PlatformAdapterProtocol],
        conversation_store: ConversationStoreProtocol | None = None,
        permission_service: PermissionServiceProtocol | None = None,
        core_retry_policy: RetryPolicy | None = None,
        delivery_retry_policy: RetryPolicy | None = None,
        timeouts: TimeoutConfig | None = None,
        recent_context_limit: int = 15,
    ) -> None:
        self._core = core
        self._adapters: dict[Platform, PlatformAdapterProtocol] = dict(adapters)
        self._store: ConversationStoreProtocol = (
            conversation_store or InMemoryConversationStore()
        )
        self._context = ContextManager(
            self._store,
            recent_limit=recent_context_limit,
        )
        self._permissions: PermissionServiceProtocol = (
            permission_service or GroupPermissionService(default_enabled=True)
        )
        self._core_retry = core_retry_policy or RetryPolicy(max_attempts=3)
        self._delivery_retry = delivery_retry_policy or RetryPolicy(max_attempts=3)
        self._timeouts = timeouts or TimeoutConfig()
        self._recent_context_limit = recent_context_limit
        self._fallback_locks: dict[str, asyncio.Lock] = {}
        # Messages recorded as context without triggering KREUU, so a later
        # mention-copy of the same message (Slack `app_mention`) can still reply.
        self._untriggered: OrderedDict[str, None] = OrderedDict()
        self._max_untriggered = 2000

    def get_adapter(self, platform: Platform) -> PlatformAdapterProtocol:
        adapter = self._adapters.get(platform)
        if adapter is None:
            raise UnsupportedPlatformError(platform)
        return adapter

    @asynccontextmanager
    async def _group_lock(
        self,
        platform: Platform,
        group_id: str,
    ) -> AsyncIterator[None]:
        if isinstance(self._store, InMemoryConversationStore):
            lock = self._store.get_group_lock(platform, group_id)
        else:
            key = make_thread_id(platform, group_id)
            lock = self._fallback_locks.setdefault(key, asyncio.Lock())
        async with lock:
            yield

    async def handle_webhook(
        self,
        platform: Platform,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
        payload: Mapping[str, Any],
        verify_signature: bool = True,
    ) -> RoutingResult:
        """Full webhook entry point called by FastAPI routes (`app/api/`).

        Steps:
        1. Resolve adapter for `platform`.
        2. Verify webhook signature/secret token (unless explicitly disabled in dev).
        3. Parse payload into a `WebhookOutcome`.
        4. Short-circuit platform handshakes (`url_verification`, Discord `PING`).
        5. Route the normalised `InboundMessage` through `route_message()`.
        """
        adapter = self.get_adapter(platform)
        if verify_signature:
            adapter.verify_webhook(headers=headers, raw_body=raw_body)

        outcome = adapter.parse_webhook(payload)

        if outcome.immediate_response is not None:
            return RoutingResult(
                status="challenge",
                platform=platform,
                immediate_response=outcome.immediate_response,
                reason=outcome.ignored_reason,
            )

        if outcome.message is None:
            return RoutingResult(
                status="ignored_empty",
                platform=platform,
                reason=outcome.ignored_reason or "event did not contain a routable message",
            )

        return await self.route_message(outcome.message)

    async def route_message(self, inbound: InboundMessage) -> RoutingResult:
        """Process a normalised `InboundMessage` end-to-end."""
        adapter = self.get_adapter(inbound.platform)

        # Validate platform + group_id immediately using KREUU Core's single source of truth.
        thread_id = make_thread_id(inbound.platform, inbound.group_id)

        if inbound.is_bot:
            return RoutingResult(
                status="ignored_bot",
                platform=inbound.platform,
                group_id=inbound.group_id,
                thread_id=thread_id,
                reason="ignored message sent by a bot to prevent reply loops",
            )

        if not inbound.text.strip():
            return RoutingResult(
                status="ignored_empty",
                platform=inbound.platform,
                group_id=inbound.group_id,
                thread_id=thread_id,
                reason="empty message text",
            )

        async with self._group_lock(inbound.platform, inbound.group_id):
            untriggered_key = f"{thread_id}|{inbound.message_id}"
            is_new = await self._store.mark_processed_if_new(
                inbound.platform,
                inbound.group_id,
                inbound.message_id,
            )
            upgraded_to_mention = False
            if not is_new:
                # Slack can deliver the same post twice: first as a plain `message`
                # event (not recognised as a mention) and then as `app_mention`.
                # If the first copy was only recorded as context, let the mention
                # copy trigger a reply instead of discarding it as a duplicate.
                if inbound.is_mention and untriggered_key in self._untriggered:
                    self._untriggered.pop(untriggered_key, None)
                    upgraded_to_mention = True
                else:
                    return RoutingResult(
                        status="ignored_duplicate",
                        platform=inbound.platform,
                        group_id=inbound.group_id,
                        thread_id=thread_id,
                        reason=f"duplicate message_id {inbound.message_id!r}",
                    )

            try:
                return await self._process_message(
                    inbound,
                    adapter=adapter,
                    thread_id=thread_id,
                    untriggered_key=untriggered_key,
                    already_recorded=upgraded_to_mention,
                )
            except BaseException:
                # Release the message so the platform's redelivery is retried rather
                # than silently dropped as a duplicate.
                await self._store.forget_processed(
                    inbound.platform,
                    inbound.group_id,
                    inbound.message_id,
                )
                if upgraded_to_mention:
                    self._remember_untriggered(untriggered_key)
                raise

    def _remember_untriggered(self, key: str) -> None:
        self._untriggered[key] = None
        self._untriggered.move_to_end(key)
        while len(self._untriggered) > self._max_untriggered:
            self._untriggered.popitem(last=False)

    async def _process_message(
        self,
        inbound: InboundMessage,
        *,
        adapter: PlatformAdapterProtocol,
        thread_id: str,
        untriggered_key: str,
        already_recorded: bool,
    ) -> RoutingResult:
        """Record context and, if KREUU was triggered, generate and deliver a reply.

        Must be called while holding the group lock.
        """
        chat_message = inbound.to_chat_message()

        # Build relevance-aware context (relevant older history + recent window)
        # BEFORE appending the trigger so KREUU Core doesn't see duplicates.
        recent_messages = await self._context.build_context(
            inbound.platform,
            inbound.group_id,
            query_text=inbound.text,
        )
        if already_recorded:
            # The trigger was stored earlier as plain context; drop it from the
            # context window so Core doesn't see it twice.
            recent_messages = [
                m
                for m in recent_messages
                if not (m.sender_id == chat_message.sender_id and m.text == chat_message.text)
            ]

        can_record = await self._permissions.can_record_context(
            inbound.platform,
            inbound.group_id,
            inbound.sender_id,
        )
        if can_record and not already_recorded:
            if isinstance(self._store, InMemoryConversationStore):
                await self._store.append_message(
                    inbound.platform,
                    inbound.group_id,
                    chat_message,
                    message_id=inbound.message_id,
                )
            else:
                await self._store.append_message(
                    inbound.platform,
                    inbound.group_id,
                    chat_message,
                )

        if not inbound.is_mention:
            self._remember_untriggered(untriggered_key)
            return RoutingResult(
                status="ignored_not_triggered",
                platform=inbound.platform,
                group_id=inbound.group_id,
                thread_id=thread_id,
                reason="message recorded as group context; KREUU was not mentioned",
            )

        allowed = await self._permissions.can_respond(
            inbound.platform,
            inbound.group_id,
            inbound.sender_id,
        )
        if not allowed:
            logger.info(
                "Permission denied for %s group=%s sender=%s",
                inbound.platform,
                inbound.group_id,
                inbound.sender_id,
            )
            return RoutingResult(
                status="denied_permission",
                platform=inbound.platform,
                group_id=inbound.group_id,
                thread_id=thread_id,
                reason="KREUU is disabled or sender is blocked in this group",
            )

        core_request = CoreRequest(
            platform=inbound.platform,
            group_id=inbound.group_id,
            message=chat_message,
            recent_messages=recent_messages,
        )

        core_response = await execute_with_retry(
            f"kreuu_core:{thread_id}",
            lambda: self._core.handle(core_request),
            policy=self._core_retry,
            timeout_seconds=self._timeouts.ai_core_seconds,
        )

        outbound = OutboundMessage(
            platform=inbound.platform,
            group_id=inbound.group_id,
            channel_id=inbound.channel_id or inbound.group_id,
            text=core_response.reply,
            reply_to_message_id=inbound.reply_to_message_id or inbound.message_id,
            metadata=dict(inbound.metadata),
        )

        receipt = await execute_with_retry(
            f"deliver:{inbound.platform}:{inbound.group_id}",
            lambda: adapter.send_message(outbound),
            policy=self._delivery_retry,
            timeout_seconds=self._timeouts.adapter_delivery_seconds,
        )

        if can_record:
            bot_reply = ChatMessage(
                sender_id="kreuu",
                sender_name="KREUU",
                text=core_response.reply,
                is_bot=True,
            )
            await self._store.append_message(
                inbound.platform,
                inbound.group_id,
                bot_reply,
            )

        return RoutingResult(
            status="replied",
            platform=inbound.platform,
            group_id=inbound.group_id,
            thread_id=core_response.thread_id,
            reply=core_response.reply,
            model=core_response.model,
            delivery=receipt,
        )
