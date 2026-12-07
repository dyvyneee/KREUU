"""Central KREUU Connect message routing & orchestration service.

Bridges external messaging adapters (`app/integrations/`), conversation/permission
services (`app/services/`), and KREUU Core (`app/core/langgraph/engine.py`) with:
- webhook signature verification & normalisation
- idempotent message deduplication
- bot self-reply loop prevention
- message edits and deletions applied to stored history
- per-group locking: a short `state` lock for history writes and a separate
  `reply` lock so one group gets one AI reply at a time, without blocking
  context recording while KREUU Core is thinking
- permission, per-group action allowlist, and group-isolation checks
- timeout & exponential-backoff retry handling for both AI generation and delivery
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import Any, Mapping

from app.core.ai.contracts import ChatMessage, CoreRequest, Platform
from app.core.langgraph.isolation import make_thread_id
from app.services.actions import classify_action
from app.services.context_service import ContextManager
from app.services.conversation_service import (
    GroupPermissionService,
    InMemoryConversationStore,
)
from app.services.exceptions import ReplyDeliveryError, UnsupportedPlatformError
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

HELP_TEXT = (
    "Hi, I'm KREUU. Mention me with a request, for example: "
    "\"summarise today's discussion\", \"brainstorm names for the launch\", "
    "or \"list the action items\"."
)

BOT_SENDER_ID = "kreuu"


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
        enrich_timeout_seconds: float = 3.0,
        backfill_timeout_seconds: float = 5.0,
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
        self._enrich_timeout = enrich_timeout_seconds
        self._backfill_timeout = backfill_timeout_seconds
        # Messages recorded as context without triggering KREUU, so a later
        # mention-copy of the same message (Slack `app_mention`) can still reply.
        # Stores that are shared between processes (Redis) keep these markers
        # themselves; this dict is the single-process fallback.
        self._untriggered: OrderedDict[str, None] = OrderedDict()
        self._max_untriggered = 2000

    @property
    def conversation_store(self) -> ConversationStoreProtocol:
        return self._store

    def get_adapter(self, platform: Platform) -> PlatformAdapterProtocol:
        adapter = self._adapters.get(platform)
        if adapter is None:
            raise UnsupportedPlatformError(platform)
        return adapter

    async def handle_webhook(
        self,
        platform: Platform,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
        payload: Mapping[str, Any],
        verify_signature: bool = True,
    ) -> RoutingResult:
        """Verify, parse and route one webhook inline (used by tests and simple setups).

        Production webhooks go through `WebhookHandler`, which acknowledges the
        platform immediately and runs `route_message()` in the background.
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

    # ------------------------------------------------------------------ routing

    async def route_message(self, inbound: InboundMessage) -> RoutingResult:
        """Process a normalised `InboundMessage` end-to-end."""
        adapter = self.get_adapter(inbound.platform)

        # Validate platform + group_id immediately using KREUU Core's single source of truth.
        thread_id = make_thread_id(inbound.platform, inbound.group_id)

        if inbound.is_bot:
            return self._result(inbound, thread_id, "ignored_bot",
                                "ignored message sent by a bot to prevent reply loops")

        if inbound.event_type == "edit":
            return await self._apply_edit(inbound, thread_id)
        if inbound.event_type == "delete":
            return await self._apply_delete(inbound, thread_id)

        if not inbound.text.strip() and not inbound.is_mention:
            return self._result(inbound, thread_id, "ignored_empty", "empty message text")

        inbound = await self._enrich(adapter, inbound)
        untriggered_key = f"{thread_id}|{inbound.message_id}"

        async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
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
                if inbound.is_mention and await self._consume_untriggered(
                    inbound, untriggered_key
                ):
                    upgraded_to_mention = True
                else:
                    return self._result(
                        inbound, thread_id, "ignored_duplicate",
                        f"duplicate message_id {inbound.message_id!r}",
                    )

        try:
            return await self._process_message(
                inbound,
                adapter=adapter,
                thread_id=thread_id,
                untriggered_key=untriggered_key,
                already_recorded=upgraded_to_mention,
            )
        except ReplyDeliveryError:
            # The reply was generated and may be partly posted: keep the message
            # marked as handled so a redelivery can't post a second answer.
            raise
        except BaseException:
            # Release the message so the platform's redelivery is retried rather
            # than silently dropped as a duplicate.
            await self._store.forget_processed(
                inbound.platform,
                inbound.group_id,
                inbound.message_id,
            )
            if upgraded_to_mention:
                await self._remember_untriggered(inbound, untriggered_key)
            raise

    async def _process_message(
        self,
        inbound: InboundMessage,
        *,
        adapter: PlatformAdapterProtocol,
        thread_id: str,
        untriggered_key: str,
        already_recorded: bool,
    ) -> RoutingResult:
        """Record context and, if KREUU was triggered, generate and deliver a reply."""
        chat_message = inbound.to_chat_message()

        can_record = await self._permissions.can_record_context(
            inbound.platform,
            inbound.group_id,
            inbound.sender_id,
        )

        # Check if we need a cold-start history backfill (e.g. Slack channels after restart).
        needs_backfill = False
        if inbound.is_mention and can_record and not already_recorded:
            async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
                existing_preview = await self._store.get_recent_messages(
                    inbound.platform, inbound.group_id, limit=1
                )
                needs_backfill = not existing_preview

        backfilled: list[tuple[str, ChatMessage]] = []
        if needs_backfill:
            backfilled = await self._backfill_history(adapter, inbound)

        # Short critical section: seed backfill if still empty, snapshot context, then store trigger.
        async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
            if backfilled:
                still_empty = not await self._store.get_recent_messages(
                    inbound.platform, inbound.group_id, limit=1
                )
                if still_empty:
                    for hist_id, hist_msg in backfilled:
                        await self._store.append_message(
                            inbound.platform,
                            inbound.group_id,
                            hist_msg,
                            message_id=hist_id,
                        )

            recent_messages: list[ChatMessage] = []
            if inbound.is_mention:
                # Built BEFORE appending the trigger so Core doesn't see it twice.
                recent_messages = await self._context.build_context(
                    inbound.platform,
                    inbound.group_id,
                    query_text=inbound.text,
                )
                if already_recorded:
                    # The trigger was stored earlier as plain context.
                    recent_messages = [
                        m
                        for m in recent_messages
                        if not (
                            m.sender_id == chat_message.sender_id
                            and m.text == chat_message.text
                        )
                    ]
            if can_record and not already_recorded and chat_message.text.strip():
                await self._store.append_message(
                    inbound.platform,
                    inbound.group_id,
                    chat_message,
                    message_id=inbound.message_id,
                )

        if not inbound.is_mention:
            await self._remember_untriggered(inbound, untriggered_key)
            return self._result(
                inbound, thread_id, "ignored_not_triggered",
                "message recorded as group context; KREUU was not mentioned",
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
            return self._result(
                inbound, thread_id, "denied_permission",
                "KREUU is disabled or sender is blocked in this group",
            )

        if not inbound.text.strip():
            # Bare mention or `/kreuu` with no request: explain usage, skip the AI.
            return await self._reply(
                inbound, adapter=adapter, thread_id=thread_id, text=HELP_TEXT,
                model=None, record=False,
            )

        action = classify_action(inbound.text)
        if not await self._permissions.can_perform_action(
            inbound.platform,
            inbound.group_id,
            inbound.sender_id,
            action,
        ):
            return self._result(
                inbound, thread_id, "denied_action",
                f"action {action!r} is not allowed in this group",
            )

        core_request = CoreRequest(
            platform=inbound.platform,
            group_id=inbound.group_id,
            message=chat_message,
            recent_messages=recent_messages,
        )

        # One AI reply at a time per group. History writes use the separate
        # `state` lock, so other messages are still recorded meanwhile.
        async with self._store.lock(inbound.platform, inbound.group_id, purpose="reply"):
            core_response = await execute_with_retry(
                f"kreuu_core:{thread_id}",
                lambda: self._core.handle(core_request),
                policy=self._core_retry,
                timeout_seconds=self._timeouts.ai_core_seconds,
                deadline_seconds=self._timeouts.reply_deadline_seconds,
            )
            return await self._reply(
                inbound,
                adapter=adapter,
                thread_id=core_response.thread_id,
                text=core_response.reply,
                model=core_response.model,
                record=can_record,
            )

    async def _reply(
        self,
        inbound: InboundMessage,
        *,
        adapter: PlatformAdapterProtocol,
        thread_id: str,
        text: str,
        model: str | None,
        record: bool,
    ) -> RoutingResult:
        outbound = OutboundMessage(
            platform=inbound.platform,
            group_id=inbound.group_id,
            channel_id=inbound.channel_id or inbound.group_id,
            text=text,
            reply_to_message_id=inbound.reply_to_message_id or inbound.message_id,
            metadata=dict(inbound.metadata),
        )

        try:
            receipt = await execute_with_retry(
                f"deliver:{inbound.platform}:{inbound.group_id}",
                lambda: adapter.send_message(outbound),
                policy=self._delivery_retry,
                timeout_seconds=self._timeouts.adapter_delivery_seconds,
            )
        except Exception as exc:
            raise ReplyDeliveryError(
                f"Could not deliver KREUU's reply to {inbound.platform} group "
                f"{inbound.group_id}: {exc}",
                platform=inbound.platform,
                group_id=inbound.group_id,
            ) from exc

        if record:
            bot_reply = ChatMessage(
                sender_id=BOT_SENDER_ID,
                sender_name="KREUU",
                text=text,
                is_bot=True,
            )
            async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
                await self._store.append_message(
                    inbound.platform,
                    inbound.group_id,
                    bot_reply,
                    message_id=f"kreuu-reply:{inbound.message_id}",
                )

        return RoutingResult(
            status="replied",
            platform=inbound.platform,
            group_id=inbound.group_id,
            thread_id=thread_id,
            reply=text,
            model=model,
            delivery=receipt,
        )

    # ------------------------------------------------------------ edits/deletes

    async def _apply_edit(self, inbound: InboundMessage, thread_id: str) -> RoutingResult:
        if not await self._permissions.can_record_context(
            inbound.platform, inbound.group_id, inbound.sender_id
        ):
            return self._result(inbound, thread_id, "denied_permission",
                                "sender's messages are not recorded in this group")
        async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
            updated = await self._store.edit_message(
                inbound.platform, inbound.group_id, inbound.message_id, inbound.text
            )
        if not updated:
            return self._result(inbound, thread_id, "ignored_unknown_message",
                                "edited message is not in stored history")
        return self._result(inbound, thread_id, "updated", "stored message text updated")

    async def _apply_delete(self, inbound: InboundMessage, thread_id: str) -> RoutingResult:
        async with self._store.lock(inbound.platform, inbound.group_id, purpose="state"):
            deleted = await self._store.delete_message(
                inbound.platform, inbound.group_id, inbound.message_id
            )
        if not deleted:
            return self._result(inbound, thread_id, "ignored_unknown_message",
                                "deleted message is not in stored history")
        return self._result(inbound, thread_id, "deleted",
                            "message removed from future AI context")

    # ----------------------------------------------------------------- helpers

    async def _enrich(
        self,
        adapter: PlatformAdapterProtocol,
        inbound: InboundMessage,
    ) -> InboundMessage:
        """Let the adapter fill in API-derived details (e.g. Slack display names)."""
        enrich = getattr(adapter, "enrich_inbound", None)
        if enrich is None:
            return inbound
        try:
            return await asyncio.wait_for(enrich(inbound), timeout=self._enrich_timeout)
        except Exception:  # noqa: BLE001 - enrichment is best-effort
            logger.warning(
                "Could not enrich %s message %s; using it as received",
                inbound.platform,
                inbound.message_id,
                exc_info=True,
            )
            return inbound

    async def _backfill_history(
        self,
        adapter: PlatformAdapterProtocol,
        inbound: InboundMessage,
    ) -> list[tuple[str, ChatMessage]]:
        """Best-effort cold-start history fetch for platforms that support it (e.g. Slack)."""
        fetcher = getattr(adapter, "fetch_recent_history", None)
        if fetcher is None:
            return []
        try:
            return list(
                await asyncio.wait_for(
                    fetcher(inbound, limit=self._recent_context_limit),
                    timeout=self._backfill_timeout,
                )
            )
        except Exception:  # noqa: BLE001 - backfill is best-effort
            logger.warning(
                "Could not backfill %s history for group %s; continuing without it",
                inbound.platform,
                inbound.group_id,
                exc_info=True,
            )
            return []

    async def _remember_untriggered(self, inbound: InboundMessage, key: str) -> None:
        remember = getattr(self._store, "remember_untriggered", None)
        if remember is not None:
            await remember(inbound.platform, inbound.group_id, inbound.message_id)
            return
        self._untriggered[key] = None
        self._untriggered.move_to_end(key)
        while len(self._untriggered) > self._max_untriggered:
            self._untriggered.popitem(last=False)

    async def _consume_untriggered(self, inbound: InboundMessage, key: str) -> bool:
        consume = getattr(self._store, "consume_untriggered", None)
        if consume is not None:
            return bool(await consume(inbound.platform, inbound.group_id, inbound.message_id))
        if key in self._untriggered:
            self._untriggered.pop(key, None)
            return True
        return False

    @staticmethod
    def _result(
        inbound: InboundMessage,
        thread_id: str,
        status: str,
        reason: str,
    ) -> RoutingResult:
        return RoutingResult(
            status=status,  # type: ignore[arg-type]
            platform=inbound.platform,
            group_id=inbound.group_id,
            thread_id=thread_id,
            reason=reason,
        )
