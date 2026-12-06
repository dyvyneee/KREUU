"""Shared service interfaces and canonical DTOs for KREUU backend modules.

These Protocols define the contracts between:
- FastAPI routes (`app/api/`, Uncle T)
- Business services (`app/services/`, Express & Beryl)
- External messaging adapters (`app/integrations/`, Express)
- KREUU Core AI engine (`app/core/ai/` & `app/core/langgraph/`, JPCE)
- Persistence / models (`app/db/` & `app/models/`, Tee & Promise Dev)
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Mapping, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel, Field

from app.core.ai.contracts import ChatMessage, CoreRequest, CoreResponse, Platform

RoutingStatus = Literal[
    "replied",
    "accepted",
    "updated",
    "deleted",
    "ignored_bot",
    "ignored_duplicate",
    "ignored_not_triggered",
    "ignored_empty",
    "ignored_unknown_message",
    "denied_permission",
    "denied_action",
    "challenge",
]

InboundEventType = Literal["message", "edit", "delete"]

LockPurpose = Literal["state", "reply"]
"""`state`: short critical sections (dedupe, history writes). `reply`: one AI
reply at a time per group, held across the AI call and delivery."""


class InboundMessage(BaseModel):
    """Platform-normalised inbound message produced by a KREUU Connect adapter.

    Adapters translate raw Telegram, Slack, or Discord payloads into this
    canonical shape before handing off to `MessageRouterService`.
    """

    platform: Platform
    group_id: str = Field(
        ...,
        description=(
            "Stable group ID matching KREUU Core rules: "
            "Discord '<guild_id>-<channel_id>', Slack '<team_id>-<channel_id>', "
            "Telegram chat ID."
        ),
    )
    message_id: str = Field(..., description="Platform-native message ID for dedupe/replies")
    sender_id: str
    sender_name: str
    text: str = Field(..., description="Cleaned message text (with bot mention stripped if applicable)")
    raw_text: str = Field(default="", description="Original unstripped text from the platform")
    sent_at: datetime | None = None
    is_bot: bool = False
    is_mention: bool = Field(
        default=False,
        description="True if KREUU was explicitly mentioned, replied to, or invoked via command",
    )
    reply_to_message_id: str | None = Field(
        default=None,
        description="Platform message/thread ID to thread or reply against",
    )
    channel_id: str = Field(
        default="",
        description="Native channel/chat ID used by the adapter for outbound delivery",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional adapter-specific delivery context (e.g. interaction token, thread_ts)",
    )
    event_type: InboundEventType = Field(
        default="message",
        description=(
            "'message' for a new message; 'edit' when the sender changed an earlier "
            "message (`message_id` is the edited message, `text` its new content); "
            "'delete' when an earlier message was removed."
        ),
    )

    def to_chat_message(self) -> ChatMessage:
        """Convert this inbound event into JPCE's canonical `ChatMessage`."""
        return ChatMessage(
            sender_id=self.sender_id,
            sender_name=self.sender_name,
            text=self.text,
            sent_at=self.sent_at,
            is_bot=self.is_bot,
        )


class OutboundMessage(BaseModel):
    """Canonical reply sent from `MessageRouterService` back to a platform adapter."""

    platform: Platform
    group_id: str
    channel_id: str
    text: str
    reply_to_message_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    delivery_id: str = Field(
        default_factory=lambda: uuid4().hex,
        description=(
            "Stable ID for this reply. Adapters use it to remember which chunks were "
            "already delivered, so a retried send resumes instead of re-posting them."
        ),
    )


class DeliveryReceipt(BaseModel):
    """Confirmation returned by a platform adapter after sending a reply."""

    platform: Platform
    group_id: str
    chunks_sent: int = 1
    external_message_ids: list[str] = Field(default_factory=list)


class WebhookOutcome(BaseModel):
    """Result of parsing an incoming webhook payload at the adapter boundary.

    Adapters may return either:
    - an immediate HTTP response (e.g. Slack `url_verification`, Discord `PING`),
    - a normalised `InboundMessage` for routing, or
    - neither (an irrelevant/ignored platform event).
    """

    immediate_response: dict[str, Any] | None = None
    message: InboundMessage | None = None
    ignored_reason: str | None = None


class RoutingResult(BaseModel):
    """End-to-end outcome of processing an inbound message or webhook."""

    status: RoutingStatus
    platform: Platform
    group_id: str | None = None
    thread_id: str | None = None
    reply: str | None = None
    model: str | None = None
    immediate_response: dict[str, Any] | None = None
    delivery: DeliveryReceipt | None = None
    reason: str | None = None


@dataclass(frozen=True)
class HTTPResponse:
    """Minimal HTTP response object returned by `HTTPClientProtocol`."""

    status_code: int
    body: dict[str, Any] | str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300



@runtime_checkable
class HTTPClientProtocol(Protocol):
    """Async HTTP transport abstraction for external platform API calls."""

    async def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse: ...

    async def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse: ...


@runtime_checkable
class AICoreProtocol(Protocol):
    """Interface matching `app.core.langgraph.engine.KreuuCore`."""

    async def handle(self, request: CoreRequest) -> CoreResponse: ...


@runtime_checkable
class ConversationStoreProtocol(Protocol):
    """Per-group message history, deduplication, and concurrency lock contract.

    Implementations: `InMemoryConversationStore` (single process, tests) and
    `RedisConversationStore` (shared across API processes and Celery workers).
    A PostgreSQL implementation can be added behind this same protocol once the
    message models land, without changing the router.
    """

    def lock(
        self,
        platform: Platform,
        group_id: str,
        *,
        purpose: LockPurpose,
    ) -> AbstractAsyncContextManager[Any]:
        """Return a per-group lock (`async with store.lock(...)`) for `purpose`."""
        ...

    async def mark_processed_if_new(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> bool:
        """Return True if this message_id has not been seen before and mark it seen."""
        ...

    async def forget_processed(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> None:
        """Un-mark a message so a platform redelivery is processed again.

        Called when handling a message fails part-way, so the retry that Telegram,
        Slack, or Discord sends is not discarded as a duplicate.
        """
        ...

    async def append_message(
        self,
        platform: Platform,
        group_id: str,
        message: ChatMessage,
        *,
        message_id: str | None = None,
    ) -> None:
        """Persist a message into the group's isolated history.

        Idempotent per `message_id`, so a redelivered message is stored once.
        """
        ...

    async def edit_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
        new_text: str,
    ) -> bool:
        """Replace a stored message's text. Returns False if it isn't stored."""
        ...

    async def delete_message(
        self,
        platform: Platform,
        group_id: str,
        message_id: str,
    ) -> bool:
        """Remove a message from all future AI context. Returns False if not stored."""
        ...

    async def get_recent_messages(
        self,
        platform: Platform,
        group_id: str,
        *,
        limit: int = 20,
    ) -> list[ChatMessage]:
        """Return up to `limit` recent non-deleted messages, oldest first."""
        ...

    async def get_all_messages(
        self,
        platform: Platform,
        group_id: str,
    ) -> list[ChatMessage]:
        """Return every retained non-deleted message for this group, oldest first.

        Used by `ContextManager` to find relevant older discussion.
        """
        ...


@runtime_checkable
class PermissionServiceProtocol(Protocol):
    """Controls whether KREUU may store context, respond, or act in a given group."""

    async def can_record_context(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
    ) -> bool: ...

    async def can_respond(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
    ) -> bool: ...

    async def can_perform_action(
        self,
        platform: Platform,
        group_id: str,
        sender_id: str,
        action: str,
    ) -> bool: ...


@runtime_checkable
class AuthServiceProtocol(Protocol):
    """Shared contract for user registration and authentication services.

    Allows Uncle T's auth routes and Tee's persistence layer to integrate
    against a single typed service boundary.
    """

    async def register_user(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
    ) -> Any: ...

    async def authenticate_user(self, *, email: str, password: str) -> Any | None: ...


@runtime_checkable
class PlatformAdapterProtocol(Protocol):
    """Contract implemented by every KREUU Connect messaging adapter.

    Adapters may also define an optional
    `async def enrich_inbound(self, message: InboundMessage) -> InboundMessage`
    to fill in details that need an API call (e.g. Slack display names). The
    router calls it when present and keeps the original message if it fails.
    """

    platform: Platform
    max_message_length: int

    def verify_webhook(
        self,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> None:
        """Verify authenticity of an incoming webhook; raise `WebhookVerificationError` on failure."""
        ...

    def parse_webhook(self, payload: Mapping[str, Any]) -> WebhookOutcome:
        """Translate a raw platform payload into a `WebhookOutcome`."""
        ...

    async def send_message(self, message: OutboundMessage) -> DeliveryReceipt:
        """Deliver a (possibly chunked) outbound message back to the platform."""
        ...


@runtime_checkable
class MessageDispatcherProtocol(Protocol):
    """Hands a normalised message to whatever runs `MessageRouterService`.

    `InProcessDispatcher` runs it in the API process after the webhook response
    is sent; `CeleryDispatcher` queues it for a Celery worker.
    """

    async def dispatch(self, message: InboundMessage) -> None: ...
