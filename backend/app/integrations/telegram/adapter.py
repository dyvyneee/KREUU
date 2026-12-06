"""Telegram Bot API adapter for KREUU Connect.

Handles:
- Webhook secret token verification (`X-Telegram-Bot-Api-Secret-Token`).
- Normalisation of Telegram `Update` payloads (`message`, `edited_message`) into
  `InboundMessage`, preserving negative supergroup chat IDs (e.g. `-1001234567890`).
- Trigger detection via `@<bot_username>`, `/kreuu` command, reply to bot, or private DM.
- Outbound `sendMessage` delivery with 4096-character chunking and Telegram `ok: false`
  / `retry_after` error handling.
"""

from __future__ import annotations

import hmac
import os
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from app.integrations.base import (
    BasePlatformAdapter,
    chunk_message,
    get_header,
    parse_retry_after,
    sanitise_group_segment,
)
from app.services.exceptions import (
    DeliveryError,
    NormalisationError,
    RateLimitError,
    WebhookVerificationError,
)
from app.services.interfaces import (
    DeliveryReceipt,
    HTTPClientProtocol,
    InboundMessage,
    OutboundMessage,
    WebhookOutcome,
)


class TelegramAdapter(BasePlatformAdapter):
    """KREUU Connect adapter for the Telegram Bot API."""

    platform = "telegram"
    max_message_length = 4096

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        bot_username: str | None = None,
        bot_id: str | None = None,
        webhook_secret: str | None = None,
        api_base_url: str = "https://api.telegram.org",
        http_client: HTTPClientProtocol | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        super().__init__(http_client=http_client, request_timeout=request_timeout)
        self._bot_token = bot_token if bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
        raw_username = (
            bot_username
            if bot_username is not None
            else os.getenv("TELEGRAM_BOT_USERNAME", "kreuu_bot")
        )
        self._bot_username = raw_username.lstrip("@").strip()
        self._bot_id = bot_id if bot_id is not None else os.getenv("TELEGRAM_BOT_ID")
        self._webhook_secret = (
            webhook_secret
            if webhook_secret is not None
            else os.getenv("TELEGRAM_WEBHOOK_SECRET")
        )
        self._api_base_url = api_base_url.rstrip("/")

    def verify_webhook(
        self,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> None:
        """Verify Telegram's `X-Telegram-Bot-Api-Secret-Token` header."""
        if not self._webhook_secret:
            raise WebhookVerificationError(
                "TELEGRAM_WEBHOOK_SECRET is not configured",
                platform=self.platform,
            )
        provided = get_header(headers, "X-Telegram-Bot-Api-Secret-Token")
        if not provided or not hmac.compare_digest(provided, self._webhook_secret):
            raise WebhookVerificationError(
                "Invalid or missing Telegram webhook secret token",
                platform=self.platform,
            )

    def parse_webhook(self, payload: Mapping[str, Any]) -> WebhookOutcome:
        """Normalise a Telegram Bot API `Update` payload."""
        # Telegram sends edits as `edited_message`; the Bot API never reports
        # deletions, so deleted Telegram messages stay in history until trimmed.
        is_edit = "message" not in payload and "edited_message" in payload
        message = payload.get("message") or payload.get("edited_message")
        if not isinstance(message, Mapping):
            return WebhookOutcome(ignored_reason="update has no message object")

        raw_text = message.get("text") or message.get("caption")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return WebhookOutcome(ignored_reason="message contains no text")

        chat = message.get("chat")
        sender = message.get("from")
        if not isinstance(chat, Mapping) or "id" not in chat:
            raise NormalisationError("Telegram message missing chat.id", platform=self.platform)
        if not isinstance(sender, Mapping) or "id" not in sender:
            raise NormalisationError("Telegram message missing from.id", platform=self.platform)

        chat_id = sanitise_group_segment(str(chat["id"]), platform=self.platform, field_name="chat.id")
        message_id = str(message.get("message_id", payload.get("update_id", "")))
        if not message_id:
            raise NormalisationError("Telegram message missing message_id", platform=self.platform)

        sender_id = str(sender["id"])
        first = str(sender.get("first_name") or "").strip()
        last = str(sender.get("last_name") or "").strip()
        full_name = " ".join(part for part in (first, last) if part)
        sender_name = full_name or str(sender.get("username") or sender_id)
        is_bot = bool(sender.get("is_bot", False))

        sent_at: datetime | None = None
        if isinstance(message.get("date"), (int, float)):
            sent_at = datetime.fromtimestamp(float(message["date"]), tz=timezone.utc)

        is_mention = self._is_triggered(message, raw_text, chat)
        # A bare "@kreuu_bot" or "/kreuu" leaves empty text: the router answers
        # with usage help instead of sending the trigger word to the AI.
        cleaned_text = self._strip_trigger(raw_text) if is_mention else raw_text.strip()

        inbound = InboundMessage(
            event_type="edit" if is_edit else "message",
            platform="telegram",
            group_id=chat_id,
            channel_id=chat_id,
            message_id=message_id,
            sender_id=sender_id,
            sender_name=sender_name,
            text=cleaned_text,
            raw_text=raw_text,
            sent_at=sent_at,
            is_bot=is_bot,
            # Editing an old message must not trigger a fresh AI reply.
            is_mention=is_mention and not is_edit,
            reply_to_message_id=message_id,
            metadata={
                "chat_type": str(chat.get("type", "")),
                "update_id": payload.get("update_id"),
            },
        )
        return WebhookOutcome(message=inbound)

    def _is_triggered(
        self,
        message: Mapping[str, Any],
        text: str,
        chat: Mapping[str, Any],
    ) -> bool:
        if chat.get("type") == "private":
            return True

        # Whole-handle match: "@kreuu" must not fire on "@kreuu_fans" or "me@kreuu.io".
        handles = {"kreuu"}
        if self._bot_username:
            handles.add(self._bot_username.lower())
        for handle in handles:
            if re.search(rf"(?<![\w.@])@{re.escape(handle)}(?![\w@])", text, re.IGNORECASE):
                return True

        if re.match(rf"^/kreuu(?:@{re.escape(self._bot_username)})?(?:\s|$)", text.strip(), re.IGNORECASE):
            return True

        reply_to = message.get("reply_to_message")
        if isinstance(reply_to, Mapping):
            reply_sender = reply_to.get("from")
            if isinstance(reply_sender, Mapping) and reply_sender.get("is_bot"):
                reply_username = str(reply_sender.get("username") or "").lstrip("@").lower()
                reply_id = str(reply_sender.get("id") or "")
                if self._bot_id and reply_id == str(self._bot_id):
                    return True
                if self._bot_username and reply_username == self._bot_username.lower():
                    return True

        return False

    def _strip_trigger(self, text: str) -> str:
        cleaned = re.sub(
            rf"^/kreuu(?:@{re.escape(self._bot_username)})?\s*",
            "",
            text.strip(),
            flags=re.IGNORECASE,
        )
        if self._bot_username:
            cleaned = re.sub(
                rf"@{re.escape(self._bot_username)}\b",
                "",
                cleaned,
                flags=re.IGNORECASE,
            )
        cleaned = re.sub(r"@kreuu\b", "", cleaned, flags=re.IGNORECASE)
        return re.sub(r"\s{2,}", " ", cleaned).strip()

    async def send_message(self, message: OutboundMessage) -> DeliveryReceipt:
        """Send a (chunked) reply back to Telegram via `sendMessage`."""
        if not self._bot_token:
            raise DeliveryError(
                "TELEGRAM_BOT_TOKEN is not configured",
                platform=self.platform,
                retryable=False,
            )

        chunks = chunk_message(message.text, self.max_message_length)
        if not chunks:
            return DeliveryReceipt(platform="telegram", group_id=message.group_id, chunks_sent=0)

        url = f"{self._api_base_url}/bot{self._bot_token}/sendMessage"

        async def send_chunk(index: int, chunk: str) -> str | None:
            body: dict[str, Any] = {
                "chat_id": message.channel_id or message.group_id,
                "text": chunk,
            }
            if index == 0 and message.reply_to_message_id:
                try:
                    body["reply_to_message_id"] = int(message.reply_to_message_id)
                except ValueError:
                    pass

            response = await self._post_json_checked(url, payload=body)
            if isinstance(response.body, dict):
                if response.body.get("ok") is False:
                    err_code = response.body.get("error_code")
                    desc = response.body.get("description", "Telegram API error")
                    if err_code == 429:
                        raise RateLimitError(
                            f"Telegram rate limit: {desc}",
                            platform=self.platform,
                            retry_after=parse_retry_after(response.headers, response.body),
                        )
                    raise DeliveryError(
                        f"Telegram API error ({err_code}): {desc}",
                        platform=self.platform,
                        status_code=err_code if isinstance(err_code, int) else None,
                        retryable=bool(isinstance(err_code, int) and err_code >= 500),
                    )
                result = response.body.get("result")
                if isinstance(result, dict) and "message_id" in result:
                    return str(result["message_id"])
            return None

        sent_ids = await self._deliver_chunks(message.delivery_id, chunks, send_chunk)

        return DeliveryReceipt(
            platform="telegram",
            group_id=message.group_id,
            chunks_sent=len(chunks),
            external_message_ids=sent_ids,
        )

    async def send_typing_action(self, chat_id: str) -> None:
        """Send a `typing` chat action indicator to Telegram while KREUU generates a reply."""
        if not self._bot_token:
            raise DeliveryError(
                "TELEGRAM_BOT_TOKEN is not configured",
                platform=self.platform,
                retryable=False,
            )
        url = f"{self._api_base_url}/bot{self._bot_token}/sendChatAction"
        await self._post_json_checked(url, payload={"chat_id": chat_id, "action": "typing"})

    async def set_webhook(self, webhook_url: str) -> dict[str, Any]:
        """Register the FastAPI webhook URL and optional secret token with Telegram."""
        if not self._bot_token:
            raise DeliveryError(
                "TELEGRAM_BOT_TOKEN is not configured",
                platform=self.platform,
                retryable=False,
            )
        url = f"{self._api_base_url}/bot{self._bot_token}/setWebhook"
        body: dict[str, Any] = {"url": webhook_url}
        if self._webhook_secret:
            body["secret_token"] = self._webhook_secret
        response = await self._post_json_checked(url, payload=body)
        return response.body if isinstance(response.body, dict) else {"ok": True}

    async def delete_webhook(self, *, drop_pending_updates: bool = False) -> dict[str, Any]:
        """Unregister the active Telegram webhook."""
        if not self._bot_token:
            raise DeliveryError(
                "TELEGRAM_BOT_TOKEN is not configured",
                platform=self.platform,
                retryable=False,
            )
        url = f"{self._api_base_url}/bot{self._bot_token}/deleteWebhook"
        response = await self._post_json_checked(
            url,
            payload={"drop_pending_updates": drop_pending_updates},
        )
        return response.body if isinstance(response.body, dict) else {"ok": True}
