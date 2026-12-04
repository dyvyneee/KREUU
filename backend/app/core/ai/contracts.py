"""The contract between the messaging adapters and KREUU Core.

Adapters (Telegram, Slack, Discord) turn a platform event into a CoreRequest.
Core answers with a CoreResponse. Nothing platform-specific crosses this line.

DRAFT: agree these fields with Express (adapters) and Uncle T (routes) before
building on them. If Promise Dev wants them in app/schemas/, they can move there.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Platform = Literal["discord", "telegram", "slack"]


class ChatMessage(BaseModel):
    """One message from the group chat, as Core sees it."""

    sender_id: str = Field(..., description="Platform user ID of the sender")
    sender_name: str = Field(..., description="Display name, shown to the model")
    text: str
    sent_at: datetime | None = None
    is_bot: bool = Field(False, description="True if KREUU itself sent this message")


class CoreRequest(BaseModel):
    """What an adapter sends to Core when someone mentions or replies to KREUU."""

    platform: Platform
    group_id: str = Field(
        ...,
        description=(
            "Stable ID of the group on its platform. Discord: '<guild_id>-<channel_id>'. "
            "Telegram: the chat ID. Slack: '<team_id>-<channel_id>'."
        ),
    )
    message: ChatMessage = Field(..., description="The message that triggered KREUU")
    recent_messages: list[ChatMessage] = Field(
        default_factory=list,
        description="Recent group messages, oldest first, fetched by the adapter",
    )


class CoreResponse(BaseModel):
    """What Core returns to the adapter, which posts it in the same group."""

    reply: str
    model: str = Field(..., description="Which model produced the reply")
    thread_id: str = Field(..., description="The isolated memory thread that was used")
