"""Discord Gateway Bot bridge (`app/integrations/discord/bot.py`).

Satisfies PDF 3 (Section 6: `app/integrations/discord/`: Discord bot, interactions,
webhooks, and message normalisation).

Provides:
- `DiscordBotBridge`: translates `discord.Message` objects (or dict equivalents)
  into `DiscordAdapter` -> `MessageRouterService`.
- `create_discord_client()`: lazily constructs a `discord.Client` with
  `message_content` intent enabled when `discord.py` is installed, without making
  `discord.py` a hard import-time dependency for webhook/test deployments.
"""

from __future__ import annotations

from typing import Any

from app.integrations.discord.adapter import DiscordAdapter
from app.services.interfaces import RoutingResult
from app.services.router_service import MessageRouterService


class DiscordBotBridge:
    """Bridges live `discord.py` Gateway message events into `MessageRouterService`."""

    def __init__(
        self,
        *,
        adapter: DiscordAdapter,
        router_service: MessageRouterService,
    ) -> None:
        self._adapter = adapter
        self._router = router_service

    @staticmethod
    def message_to_payload(message: Any) -> dict[str, Any]:
        """Convert a `discord.Message`-like object into a standard MESSAGE_CREATE dict."""
        author = getattr(message, "author", None)
        channel = getattr(message, "channel", None)
        guild = getattr(message, "guild", None)
        created_at = getattr(message, "created_at", None)
        mentions = getattr(message, "mentions", None) or []
        reference = getattr(message, "reference", None)

        payload: dict[str, Any] = {
            "id": str(getattr(message, "id", "")),
            "channel_id": str(getattr(channel, "id", getattr(message, "channel_id", ""))),
            "guild_id": str(guild.id) if guild is not None and getattr(guild, "id", None) else None,
            "content": str(getattr(message, "content", "")),
            "author": {
                "id": str(getattr(author, "id", "")),
                "username": str(getattr(author, "name", "")),
                "global_name": getattr(author, "display_name", None),
                "bot": bool(getattr(author, "bot", False)),
            },
            "mentions": [{"id": str(getattr(m, "id", ""))} for m in mentions],
            "timestamp": created_at.isoformat() if hasattr(created_at, "isoformat") else None,
        }

        resolved_ref = getattr(reference, "resolved", None) if reference is not None else None
        if resolved_ref is not None and getattr(resolved_ref, "author", None) is not None:
            ref_author = resolved_ref.author
            payload["referenced_message"] = {
                "id": str(getattr(resolved_ref, "id", "")),
                "author": {"id": str(getattr(ref_author, "id", ""))},
            }

        return payload

    async def handle_discord_message(self, message: Any) -> RoutingResult | None:
        """Process a `discord.py` Message object through `DiscordAdapter` -> `MessageRouterService`."""
        payload = self.message_to_payload(message)
        outcome = self._adapter.parse_webhook(payload)
        if outcome.message is None:
            return None
        return await self._router.route_message(outcome.message)

    async def handle_raw_edit(self, data: dict[str, Any]) -> RoutingResult | None:
        """Apply a Gateway MESSAGE_UPDATE (`RawMessageUpdateEvent.data`) to history."""
        return await self._route_envelope({"t": "MESSAGE_UPDATE", "d": data})

    async def handle_raw_delete(
        self,
        *,
        message_id: Any,
        channel_id: Any,
        guild_id: Any = None,
    ) -> RoutingResult | None:
        """Apply a Gateway MESSAGE_DELETE to history."""
        data = {
            "id": str(message_id),
            "channel_id": str(channel_id),
            "guild_id": str(guild_id) if guild_id else None,
        }
        return await self._route_envelope({"t": "MESSAGE_DELETE", "d": data})

    async def _route_envelope(self, envelope: dict[str, Any]) -> RoutingResult | None:
        outcome = self._adapter.parse_webhook(envelope)
        if outcome.message is None:
            return None
        return await self._router.route_message(outcome.message)


def create_discord_client(
    *,
    router_service: MessageRouterService,
    adapter: DiscordAdapter | None = None,
) -> Any:
    """Build a `discord.Client` wired to `MessageRouterService` (requires `discord.py`)."""
    try:
        import discord  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "discord.py is not installed. Run `pip install discord.py` to run the Gateway bot, "
            "or use `DiscordAdapter` + `WebhookHandler` for HTTP Interactions webhooks."
        ) from exc

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    discord_adapter = adapter or DiscordAdapter()
    bridge = DiscordBotBridge(adapter=discord_adapter, router_service=router_service)

    @client.event
    async def on_message(message: Any) -> None:
        await bridge.handle_discord_message(message)

    # Raw events fire even when the message isn't in discord.py's cache.
    @client.event
    async def on_raw_message_edit(payload: Any) -> None:
        await bridge.handle_raw_edit(dict(payload.data))

    @client.event
    async def on_raw_message_delete(payload: Any) -> None:
        await bridge.handle_raw_delete(
            message_id=payload.message_id,
            channel_id=payload.channel_id,
            guild_id=payload.guild_id,
        )

    return client
