"""Shared service interfaces and canonical DTOs for KREUU backend modules.

These Protocols define the contracts between:
- FastAPI routes (`app/api/`, Uncle T)
- Business services (`app/services/`, Express & Beryl)
- External messaging adapters (`app/integrations/`, Express)
- KREUU Core AI engine (`app/core/ai/` & `app/core/langgraph/`, JPCE)
- Persistence / models (`app/db/` & `app/models/`, Tee & Promise Dev)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Mapping, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel, Field

from app.core.ai.contracts import ChatMessage, CoreRequest, CoreResponse, Platform

RoutingStatus = Literal[
    "replied",
    "ignored_bot",
    "ignored_duplicate",
    "ignored_not_triggered",
    "ignored_empty",
    "denied_permission",
    "challenge",
]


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


@runtime_checkable
class AICoreProtocol(Protocol):
    """Interface matching `app.core.langgraph.engine.KreuuCore`."""

    async def handle(self, request: CoreRequest) -> CoreResponse: ...


@runtime_checkable
class ConversationStoreProtocol(Protocol):
    """Per-group message history, deduplication, and concurrency lock contract.

    Express provides an in-memory implementation (`InMemoryConversationStore`)
    for immediate use and tests; Beryl/Tee can drop in a Redis/PostgreSQL
    implementation adhering to this exact protocol without changing the router.
    """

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
    ) -> None:
        """Persist a message into the group's isolated history.

        Implementations must be idempotent per platform message ID so that a
        redelivered message is not stored twice.
        """
        ...

    async def get_recent_messages(
        self,
        platform: Platform,
        group_id: str,
        *,
        limit: int = 20,
    ) -> list[ChatMessage]:
        """Return up to `limit` recent messages for this group, oldest first."""
        ...


@runtime_checkable
class PermissionServiceProtocol(Protocol):
    """Controls whether KREUU may store context or respond in a given group."""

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
    """Contract implemented by every KREUU Connect messaging adapter."""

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
