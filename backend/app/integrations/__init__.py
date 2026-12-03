"""KREUU Connect — external messaging platform adapters, registry, and webhook handler."""

from app.integrations.base import (
    BasePlatformAdapter,
    DefaultAsyncHTTPClient,
    FakeHTTPClient,
    RecordedHTTPCall,
    chunk_message,
)
from app.integrations.discord import DiscordAdapter, DiscordBotBridge, create_discord_client
from app.integrations.registry import AdapterRegistry
from app.integrations.slack import SlackAdapter, SlackBoltBridge, create_slack_bolt_app
from app.integrations.telegram import TelegramAdapter
from app.integrations.webhook_handler import WebhookHandler, WebhookHTTPResult

__all__ = [
    "AdapterRegistry",
    "BasePlatformAdapter",
    "DefaultAsyncHTTPClient",
    "DiscordAdapter",
    "DiscordBotBridge",
    "FakeHTTPClient",
    "RecordedHTTPCall",
    "SlackAdapter",
    "SlackBoltBridge",
    "TelegramAdapter",
    "WebhookHTTPResult",
    "WebhookHandler",
    "chunk_message",
    "create_discord_client",
    "create_slack_bolt_app",
]
