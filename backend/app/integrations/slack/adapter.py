"""Slack Events API / Bolt-compatible adapter for KREUU Connect.

Handles:
- Official Slack HMAC-SHA256 webhook signature verification (`X-Slack-Signature`
  + `X-Slack-Request-Timestamp` with replay-attack drift protection).
- `url_verification` handshake challenges.
- Normalisation of `app_mention` and `message` events into `InboundMessage` with
  `group_id = "<team_id>-<channel_id>"` (matching KREUU Core isolation rules).
- Outbound `chat.postMessage` delivery with `thread_ts` threading and 4000-char chunking.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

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

_IGNORED_SUBTYPES = frozenset(
    {
        "bot_message",
        "message_changed",
        "message_deleted",
        "channel_join",
        "channel_leave",
        "channel_topic",
        "channel_purpose",
        "channel_name",
    }
)


_BROADCAST_MENTION_RE = re.compile(r"<!(channel|here|everyone|subteam\^[^>|]*)(\|[^>]*)?>", re.IGNORECASE)


def neutralise_broadcast_mentions(text: str) -> str:
    """Stop AI-generated text from notifying a whole channel or user group.

    Slack only notifies for the special `<!channel>`, `<!here>`, `<!everyone>` and
    `<!subteam^ID>` tokens; this rewrites them to plain `@channel`-style text so a
    prompt-injected reply cannot mass-ping a workspace.
    """

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name.lower().startswith("subteam^"):
            label = (match.group(2) or "").lstrip("|")
            return label or "@group"
        return f"@{name.lower()}"

    return _BROADCAST_MENTION_RE.sub(_replace, text)


class SlackAdapter(BasePlatformAdapter):
    """KREUU Connect adapter for Slack Events API & Web API."""

    platform = "slack"
    max_message_length = 4000

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        signing_secret: str | None = None,
        bot_user_id: str | None = None,
        api_base_url: str = "https://slack.com/api",
        max_timestamp_drift_seconds: int = 300,
        clock: Callable[[], float] = time.time,
        http_client: HTTPClientProtocol | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        super().__init__(http_client=http_client, request_timeout=request_timeout)
        self._bot_token = bot_token if bot_token is not None else os.getenv("SLACK_BOT_TOKEN", "")
        self._signing_secret = (
            signing_secret
            if signing_secret is not None
            else os.getenv("SLACK_SIGNING_SECRET", "")
        )
        self._bot_user_id = (
            bot_user_id if bot_user_id is not None else os.getenv("SLACK_BOT_USER_ID", "")
        )
        self._api_base_url = api_base_url.rstrip("/")
        self._max_drift = max_timestamp_drift_seconds
        self._clock = clock

    def verify_webhook(
        self,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> None:
        """Verify Slack's `v0=` HMAC-SHA256 signature and timestamp freshness."""
        if not self._signing_secret:
            raise WebhookVerificationError(
                "SLACK_SIGNING_SECRET is not configured",
                platform=self.platform,
            )

        timestamp_raw = get_header(headers, "X-Slack-Request-Timestamp")
        signature = get_header(headers, "X-Slack-Signature")
        if not timestamp_raw or not signature:
            raise WebhookVerificationError(
                "Missing X-Slack-Request-Timestamp or X-Slack-Signature header",
                platform=self.platform,
            )

        try:
            timestamp = int(timestamp_raw)
        except ValueError as exc:
            raise WebhookVerificationError(
                "Invalid X-Slack-Request-Timestamp header",
                platform=self.platform,
            ) from exc

        if abs(self._clock() - timestamp) > self._max_drift:
            raise WebhookVerificationError(
                "Slack webhook timestamp outside allowed replay window",
                platform=self.platform,
            )

        basestring = b"v0:" + timestamp_raw.encode("utf-8") + b":" + raw_body
        digest = hmac.new(
            self._signing_secret.encode("utf-8"),
            basestring,
            hashlib.sha256,
        ).hexdigest()
        expected = f"v0={digest}"

        if not hmac.compare_digest(expected, signature):
            raise WebhookVerificationError(
                "Slack webhook signature mismatch",
                platform=self.platform,
            )

    def parse_webhook(self, payload: Mapping[str, Any]) -> WebhookOutcome:
        """Normalise a Slack Events API webhook payload."""
        event_envelope_type = payload.get("type")

        if event_envelope_type == "url_verification":
            challenge = payload.get("challenge")
            if not isinstance(challenge, str):
                raise NormalisationError(
                    "Slack url_verification payload missing challenge",
                    platform=self.platform,
                )
            return WebhookOutcome(
                immediate_response={"challenge": challenge},
                ignored_reason="slack url_verification handshake",
            )

        if event_envelope_type != "event_callback":
            return WebhookOutcome(ignored_reason=f"unsupported Slack payload type: {event_envelope_type!r}")

        event = payload.get("event")
        if not isinstance(event, Mapping):
            return WebhookOutcome(ignored_reason="event_callback missing event object")

        event_type = str(event.get("type") or "")
        if event_type not in {"app_mention", "message"}:
            return WebhookOutcome(ignored_reason=f"ignored Slack event type: {event_type!r}")

        subtype = event.get("subtype")
        if subtype in _IGNORED_SUBTYPES:
            return WebhookOutcome(ignored_reason=f"ignored Slack message subtype: {subtype!r}")

        raw_text = event.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return WebhookOutcome(ignored_reason="Slack event contains no text")

        team_raw = payload.get("team_id") or event.get("team")
        channel_raw = event.get("channel")
        if not team_raw or not channel_raw:
            raise NormalisationError(
                "Slack event missing team_id or channel",
                platform=self.platform,
            )

        team_id = sanitise_group_segment(str(team_raw), platform=self.platform, field_name="team_id")
        channel_id = sanitise_group_segment(str(channel_raw), platform=self.platform, field_name="channel")
        group_id = f"{team_id}-{channel_id}"

        user_id = str(event.get("user") or event.get("bot_id") or "")
        if not user_id:
            raise NormalisationError("Slack event missing user identifier", platform=self.platform)

        is_bot = bool(
            event.get("bot_id")
            or subtype == "bot_message"
            or (self._bot_user_id and user_id == self._bot_user_id)
        )

        ts = str(event.get("ts") or event.get("event_ts") or payload.get("event_id") or "")
        if not ts:
            raise NormalisationError("Slack event missing ts/event_id", platform=self.platform)

        message_id = str(event.get("client_msg_id") or ts)
        thread_ts = str(event.get("thread_ts") or ts)

        sent_at: datetime | None = None
        try:
            sent_at = datetime.fromtimestamp(float(ts.split(".")[0]), tz=timezone.utc)
        except (ValueError, IndexError):
            sent_at = None

        is_mention = self._is_triggered(event_type, raw_text, event)
        cleaned_text = self._strip_trigger(raw_text) if is_mention else raw_text.strip()
        if not cleaned_text:
            cleaned_text = raw_text.strip()

        sender_name = str(event.get("username") or user_id)

        inbound = InboundMessage(
            platform="slack",
            group_id=group_id,
            channel_id=channel_id,
            message_id=message_id,
            sender_id=user_id,
            sender_name=sender_name,
            text=cleaned_text,
            raw_text=raw_text,
            sent_at=sent_at,
            is_bot=is_bot,
            is_mention=is_mention,
            reply_to_message_id=thread_ts,
            metadata={
                "team_id": team_id,
                "thread_ts": thread_ts,
                "event_id": payload.get("event_id"),
                "channel_type": event.get("channel_type"),
            },
        )
        return WebhookOutcome(message=inbound)

    def _is_triggered(
        self,
        event_type: str,
        text: str,
        event: Mapping[str, Any],
    ) -> bool:
        if event_type == "app_mention":
            return True
        if event.get("channel_type") == "im":
            return True
        if self._bot_user_id and f"<@{self._bot_user_id}>" in text:
            return True
        if "@kreuu" in text.lower():
            return True
        return False

    def _strip_trigger(self, text: str) -> str:
        cleaned = text.strip()
        if self._bot_user_id:
            cleaned = re.sub(rf"<@{re.escape(self._bot_user_id)}>", "", cleaned)
        cleaned = re.sub(r"@kreuu\b", "", cleaned, flags=re.IGNORECASE)
        return re.sub(r"\s{2,}", " ", cleaned).strip()

    async def send_message(self, message: OutboundMessage) -> DeliveryReceipt:
        """Deliver a (chunked) reply via Slack `chat.postMessage`."""
        if not self._bot_token:
            raise DeliveryError(
                "SLACK_BOT_TOKEN is not configured",
                platform=self.platform,
                retryable=False,
            )

        chunks = chunk_message(neutralise_broadcast_mentions(message.text), self.max_message_length)
        if not chunks:
            return DeliveryReceipt(platform="slack", group_id=message.group_id, chunks_sent=0)

        url = f"{self._api_base_url}/chat.postMessage"
        headers = {"Authorization": f"Bearer {self._bot_token}"}
        thread_ts = message.metadata.get("thread_ts") or message.reply_to_message_id

        async def send_chunk(_index: int, chunk: str) -> str | None:
            body: dict[str, Any] = {
                "channel": message.channel_id,
                "text": chunk,
            }
            if thread_ts:
                body["thread_ts"] = str(thread_ts)

            response = await self._post_json_checked(url, payload=body, headers=headers)
            if isinstance(response.body, dict):
                if response.body.get("ok") is False:
                    err = str(response.body.get("error") or "unknown_error")
                    if err == "ratelimited":
                        raise RateLimitError(
                            "Slack API returned ratelimited",
                            platform=self.platform,
                            retry_after=parse_retry_after(response.headers, response.body),
                        )
                    retryable = err in {"internal_error", "service_unavailable", "request_timeout"}
                    raise DeliveryError(
                        f"Slack chat.postMessage failed: {err}",
                        platform=self.platform,
                        retryable=retryable,
                    )
                if "ts" in response.body:
                    return str(response.body["ts"])
            return None

        sent_ids = await self._deliver_chunks(message.delivery_id, chunks, send_chunk)

        return DeliveryReceipt(
            platform="slack",
            group_id=message.group_id,
            chunks_sent=len(chunks),
            external_message_ids=sent_ids,
        )
