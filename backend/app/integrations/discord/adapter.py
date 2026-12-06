"""Discord Bot & Interactions adapter for KREUU Connect.

Handles:
- Ed25519 webhook signature verification (`X-Signature-Ed25519` + `X-Signature-Timestamp`)
  using PyNaCl (`nacl`), `cryptography`, or an injected verifier callback.
- Interactions API payloads:
  - `type == 1` (`PING`) -> immediate `{"type": 1}` (`PONG`) handshake.
  - `type == 2` (`APPLICATION_COMMAND`, e.g. `/kreuu`) -> normalised `InboundMessage`
    with followup webhook delivery metadata.
- Gateway / REST `MESSAGE_CREATE` payloads:
  - `group_id = "<guild_id>-<channel_id>"` (or `"dm-<channel_id>"` for DMs),
    matching KREUU Core's `isolation.py` rules.
  - Trigger detection via `<@BOT_ID>`, `<@!BOT_ID>`, `mentions` array, reply to bot,
    or `@KREUU`.
- Outbound delivery via either Interaction Followup webhook or Channel Messages API,
  automatically chunked to Discord's 2000-character limit.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Mapping

from app.integrations.base import (
    BasePlatformAdapter,
    chunk_message,
    get_header,
    sanitise_group_segment,
)
from app.services.exceptions import (
    DeliveryError,
    NormalisationError,
    WebhookVerificationError,
)
from app.services.interfaces import (
    DeliveryReceipt,
    HTTPClientProtocol,
    InboundMessage,
    OutboundMessage,
    WebhookOutcome,
)

SignatureVerifier = Callable[[bytes, bytes, bytes], bool]


def _default_ed25519_verify(public_key_bytes: bytes, signature_bytes: bytes, message: bytes) -> bool:
    """Verify an Ed25519 signature via PyNaCl or cryptography if available."""
    try:
        from nacl.exceptions import BadSignatureError  # type: ignore[import-not-found]
        from nacl.signing import VerifyKey  # type: ignore[import-not-found]

        verify_key = VerifyKey(public_key_bytes)
        try:
            verify_key.verify(message, signature_bytes)
            return True
        except BadSignatureError:
            return False
    except ImportError:
        pass

    try:
        from cryptography.exceptions import InvalidSignature  # type: ignore[import-not-found]
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # type: ignore[import-not-found]
            Ed25519PublicKey,
        )

        pub = Ed25519PublicKey.from_public_bytes(public_key_bytes)
        try:
            pub.verify(signature_bytes, message)
            return True
        except InvalidSignature:
            return False
    except ImportError as exc:
        raise WebhookVerificationError(
            "Discord Ed25519 verification requires 'PyNaCl' or 'cryptography' to be installed",
            platform="discord",
        ) from exc


# "@kreuu" typed as plain text; whole handle only (not "@kreuu_fans").
_KREUU_HANDLE_RE = re.compile(r"(?<![\w.@])@kreuu(?![\w@])", re.IGNORECASE)


class DiscordAdapter(BasePlatformAdapter):
    """KREUU Connect adapter for Discord Interactions & Bot REST API."""

    platform = "discord"
    max_message_length = 2000

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        bot_user_id: str | None = None,
        public_key: str | None = None,
        application_id: str | None = None,
        api_base_url: str = "https://discord.com/api/v10",
        signature_verifier: SignatureVerifier | None = None,
        http_client: HTTPClientProtocol | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        super().__init__(http_client=http_client, request_timeout=request_timeout)
        self._bot_token = bot_token if bot_token is not None else os.getenv("DISCORD_BOT_TOKEN", "")
        self._bot_user_id = (
            bot_user_id if bot_user_id is not None else os.getenv("DISCORD_BOT_USER_ID", "")
        )
        self._public_key = (
            public_key if public_key is not None else os.getenv("DISCORD_PUBLIC_KEY", "")
        )
        self._application_id = (
            application_id
            if application_id is not None
            else os.getenv("DISCORD_APPLICATION_ID", "")
        )
        self._api_base_url = api_base_url.rstrip("/")
        self._verify_fn: SignatureVerifier = signature_verifier or _default_ed25519_verify

    def verify_webhook(
        self,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> None:
        """Verify Discord's Ed25519 signature over `timestamp + raw_body`."""
        if not self._public_key:
            raise WebhookVerificationError(
                "DISCORD_PUBLIC_KEY is not configured",
                platform=self.platform,
            )

        signature_hex = get_header(headers, "X-Signature-Ed25519")
        timestamp = get_header(headers, "X-Signature-Timestamp")
        if not signature_hex or not timestamp:
            raise WebhookVerificationError(
                "Missing X-Signature-Ed25519 or X-Signature-Timestamp header",
                platform=self.platform,
            )

        try:
            public_key_bytes = bytes.fromhex(self._public_key)
            signature_bytes = bytes.fromhex(signature_hex)
        except ValueError as exc:
            raise WebhookVerificationError(
                "Malformed hex in Discord public key or signature header",
                platform=self.platform,
            ) from exc

        message = timestamp.encode("utf-8") + raw_body
        if not self._verify_fn(public_key_bytes, signature_bytes, message):
            raise WebhookVerificationError(
                "Discord Ed25519 signature verification failed",
                platform=self.platform,
            )

    def parse_webhook(self, payload: Mapping[str, Any]) -> WebhookOutcome:
        """Normalise either a Discord Interaction or a MESSAGE_CREATE event."""
        # Case 1: Discord Interactions API webhook (has integer `type` and `token` or `type == 1`).
        interaction_type = payload.get("type")
        if isinstance(interaction_type, int) and (
            interaction_type == 1 or "token" in payload or "data" in payload
        ):
            return self._parse_interaction(payload, interaction_type)

        # Case 2: Discord Gateway dispatch envelope {"t": "MESSAGE_CREATE", "d": {...}}
        if payload.get("t") == "MESSAGE_CREATE" and isinstance(payload.get("d"), Mapping):
            return self._parse_message_create(payload["d"])
        if payload.get("t") == "MESSAGE_UPDATE" and isinstance(payload.get("d"), Mapping):
            return self._parse_message_change(payload["d"], event_type="edit")
        if payload.get("t") == "MESSAGE_DELETE" and isinstance(payload.get("d"), Mapping):
            return self._parse_message_change(payload["d"], event_type="delete")

        # Case 3: Direct Discord Message object forwarded from a bot listener
        if "author" in payload and "channel_id" in payload:
            return self._parse_message_create(payload)

        return WebhookOutcome(ignored_reason="unsupported Discord event payload")

    def _parse_interaction(
        self,
        payload: Mapping[str, Any],
        interaction_type: int,
    ) -> WebhookOutcome:
        if interaction_type == 1:  # PING
            return WebhookOutcome(
                immediate_response={"type": 1},
                ignored_reason="discord ping handshake",
            )

        if interaction_type != 2:  # APPLICATION_COMMAND
            return WebhookOutcome(
                ignored_reason=f"unsupported Discord interaction type: {interaction_type}"
            )

        channel_raw = payload.get("channel_id")
        if not channel_raw:
            raise NormalisationError(
                "Discord interaction missing channel_id",
                platform=self.platform,
            )
        channel_id = sanitise_group_segment(
            str(channel_raw),
            platform=self.platform,
            field_name="channel_id",
        )
        guild_raw = payload.get("guild_id")
        if guild_raw:
            guild_id = sanitise_group_segment(
                str(guild_raw),
                platform=self.platform,
                field_name="guild_id",
            )
            group_id = f"{guild_id}-{channel_id}"
        else:
            group_id = f"dm-{channel_id}"

        member = payload.get("member")
        user = member.get("user") if isinstance(member, Mapping) else payload.get("user")
        if not isinstance(user, Mapping) or "id" not in user:
            raise NormalisationError("Discord interaction missing user.id", platform=self.platform)

        sender_id = str(user["id"])
        sender_name = str(
            (member.get("nick") if isinstance(member, Mapping) else None)
            or user.get("global_name")
            or user.get("username")
            or sender_id
        )
        is_bot = bool(user.get("bot", False))

        data = payload.get("data")
        prompt_text = self._extract_command_text(data)
        if not prompt_text:
            return WebhookOutcome(ignored_reason="Discord application command had no text")

        interaction_id = str(payload.get("id") or "")
        if not interaction_id:
            raise NormalisationError("Discord interaction missing id", platform=self.platform)

        inbound = InboundMessage(
            platform="discord",
            group_id=group_id,
            channel_id=channel_id,
            message_id=interaction_id,
            sender_id=sender_id,
            sender_name=sender_name,
            text=prompt_text,
            raw_text=prompt_text,
            sent_at=datetime.now(timezone.utc),
            is_bot=is_bot,
            is_mention=True,
            reply_to_message_id=None,
            metadata={
                "interaction_token": payload.get("token"),
                "application_id": payload.get("application_id") or self._application_id,
                "guild_id": str(guild_raw) if guild_raw else None,
            },
        )
        return WebhookOutcome(message=inbound)

    @staticmethod
    def _extract_command_text(data: Any) -> str:
        if not isinstance(data, Mapping):
            return ""
        options = data.get("options")
        if isinstance(options, list):
            parts: list[str] = []
            for option in options:
                if isinstance(option, Mapping) and "value" in option:
                    parts.append(str(option["value"]).strip())
            return " ".join(p for p in parts if p)
        # No options: the command name ("kreuu") is not a request.
        return ""

    def _group_id(self, message: Mapping[str, Any]) -> tuple[str, str]:
        channel_raw = message.get("channel_id")
        if not channel_raw:
            raise NormalisationError("Discord message missing channel_id", platform=self.platform)
        channel_id = sanitise_group_segment(str(channel_raw), platform=self.platform, field_name="channel_id")
        guild_raw = message.get("guild_id")
        if guild_raw:
            guild_id = sanitise_group_segment(str(guild_raw), platform=self.platform, field_name="guild_id")
            return channel_id, f"{guild_id}-{channel_id}"
        return channel_id, f"dm-{channel_id}"

    def _parse_message_change(
        self,
        message: Mapping[str, Any],
        *,
        event_type: Literal["edit", "delete"],
    ) -> WebhookOutcome:
        """Gateway MESSAGE_UPDATE / MESSAGE_DELETE -> history edit/delete event."""
        message_id = str(message.get("id") or "")
        if not message_id:
            return WebhookOutcome(ignored_reason=f"Discord {event_type} event has no message id")
        channel_id, group_id = self._group_id(message)
        author = message.get("author") if isinstance(message.get("author"), Mapping) else {}
        sender_id = str(author.get("id") or "unknown")
        text = ""
        if event_type == "edit":
            raw = message.get("content")
            if not isinstance(raw, str):
                # Embed/attachment-only updates carry no new text.
                return WebhookOutcome(ignored_reason="Discord message update without content")
            if author.get("bot") or (self._bot_user_id and sender_id == self._bot_user_id):
                return WebhookOutcome(ignored_reason="ignored edit of a bot message")
            text = self._strip_trigger(raw)
        return WebhookOutcome(
            message=InboundMessage(
                platform="discord",
                event_type=event_type,
                group_id=group_id,
                channel_id=channel_id,
                message_id=message_id,
                sender_id=sender_id,
                sender_name=str(author.get("username") or sender_id),
                text=text,
                raw_text=str(message.get("content") or ""),
            )
        )

    def _parse_message_create(self, message: Mapping[str, Any]) -> WebhookOutcome:
        raw_text = message.get("content")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return WebhookOutcome(ignored_reason="Discord message contains no text")

        channel_raw = message.get("channel_id")
        author = message.get("author")
        if not channel_raw:
            raise NormalisationError("Discord message missing channel_id", platform=self.platform)
        if not isinstance(author, Mapping) or "id" not in author:
            raise NormalisationError("Discord message missing author.id", platform=self.platform)

        channel_id = sanitise_group_segment(
            str(channel_raw),
            platform=self.platform,
            field_name="channel_id",
        )
        guild_raw = message.get("guild_id")
        if guild_raw:
            guild_id = sanitise_group_segment(
                str(guild_raw),
                platform=self.platform,
                field_name="guild_id",
            )
            group_id = f"{guild_id}-{channel_id}"
        else:
            group_id = f"dm-{channel_id}"

        message_id = str(message.get("id") or "")
        if not message_id:
            raise NormalisationError("Discord message missing id", platform=self.platform)

        sender_id = str(author["id"])
        member = message.get("member")
        sender_name = str(
            (member.get("nick") if isinstance(member, Mapping) else None)
            or author.get("global_name")
            or author.get("username")
            or sender_id
        )
        is_bot = bool(
            author.get("bot", False)
            or (self._bot_user_id and sender_id == self._bot_user_id)
        )

        sent_at = self._parse_iso_timestamp(message.get("timestamp"))
        is_mention = self._is_message_triggered(message, raw_text, is_dm=guild_raw is None)
        # A bare mention leaves empty text; the router replies with usage help.
        cleaned_text = self._strip_trigger(raw_text) if is_mention else raw_text.strip()

        inbound = InboundMessage(
            platform="discord",
            group_id=group_id,
            channel_id=channel_id,
            message_id=message_id,
            sender_id=sender_id,
            sender_name=sender_name,
            text=cleaned_text,
            raw_text=raw_text,
            sent_at=sent_at,
            is_bot=is_bot,
            is_mention=is_mention,
            reply_to_message_id=message_id,
            metadata={"guild_id": str(guild_raw) if guild_raw else None},
        )
        return WebhookOutcome(message=inbound)

    @staticmethod
    def _parse_iso_timestamp(raw: Any) -> datetime | None:
        if not isinstance(raw, str) or not raw:
            return None
        try:
            normalised = raw.replace("Z", "+00:00")
            return datetime.fromisoformat(normalised)
        except ValueError:
            return None

    def _is_message_triggered(
        self,
        message: Mapping[str, Any],
        text: str,
        *,
        is_dm: bool,
    ) -> bool:
        if is_dm:
            return True

        if self._bot_user_id:
            if f"<@{self._bot_user_id}>" in text or f"<@!{self._bot_user_id}>" in text:
                return True
            mentions = message.get("mentions")
            if isinstance(mentions, list):
                for entry in mentions:
                    if isinstance(entry, Mapping) and str(entry.get("id") or "") == self._bot_user_id:
                        return True
            referenced = message.get("referenced_message")
            if isinstance(referenced, Mapping):
                ref_author = referenced.get("author")
                if (
                    isinstance(ref_author, Mapping)
                    and str(ref_author.get("id") or "") == self._bot_user_id
                ):
                    return True

        return bool(_KREUU_HANDLE_RE.search(text))

    def _strip_trigger(self, text: str) -> str:
        cleaned = text.strip()
        if self._bot_user_id:
            cleaned = re.sub(rf"<@!?{re.escape(self._bot_user_id)}>", "", cleaned)
        cleaned = _KREUU_HANDLE_RE.sub("", cleaned)
        return re.sub(r"\s{2,}", " ", cleaned).strip()

    async def send_message(self, message: OutboundMessage) -> DeliveryReceipt:
        """Deliver a (chunked) reply via Discord Followup Webhook or Channel Messages API."""
        chunks = chunk_message(message.text, self.max_message_length)
        if not chunks:
            return DeliveryReceipt(platform="discord", group_id=message.group_id, chunks_sent=0)

        interaction_token = message.metadata.get("interaction_token")
        application_id = message.metadata.get("application_id") or self._application_id

        if interaction_token and application_id:
            url = f"{self._api_base_url}/webhooks/{application_id}/{interaction_token}"
            headers: dict[str, str] = {}
            is_followup = True
        else:
            if not self._bot_token:
                raise DeliveryError(
                    "DISCORD_BOT_TOKEN is not configured",
                    platform=self.platform,
                    retryable=False,
                )
            url = f"{self._api_base_url}/channels/{message.channel_id}/messages"
            headers = {"Authorization": f"Bot {self._bot_token}"}
            is_followup = False

        async def send_chunk(index: int, chunk: str) -> str | None:
            body: dict[str, Any] = {
                "content": chunk,
                # Never let AI-generated text ping @everyone/@here, roles, or users;
                # still notify the person KREUU is replying to.
                "allowed_mentions": {"parse": [], "replied_user": True},
            }
            if not is_followup and index == 0 and message.reply_to_message_id:
                body["message_reference"] = {
                    "message_id": str(message.reply_to_message_id),
                    "fail_if_not_exists": False,
                }

            response = await self._post_json_checked(url, payload=body, headers=headers)
            if isinstance(response.body, dict) and "id" in response.body:
                return str(response.body["id"])
            return None

        sent_ids = await self._deliver_chunks(message.delivery_id, chunks, send_chunk)

        return DeliveryReceipt(
            platform="discord",
            group_id=message.group_id,
            chunks_sent=len(chunks),
            external_message_ids=sent_ids,
        )
