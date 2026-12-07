"""Slack Events API / Bolt-compatible adapter for KREUU Connect.

Handles:
- Official Slack HMAC-SHA256 webhook signature verification (`X-Slack-Signature`
  + `X-Slack-Request-Timestamp` with replay-attack drift protection).
- `url_verification` handshake challenges.
- Normalisation of `app_mention` and `message` events into `InboundMessage` with
  `group_id = "<team_id>-<channel_id>"` (matching KREUU Core isolation rules).
- `message_changed` / `message_deleted` events as history edits/deletes.
- Slack markup clean-up and display-name lookup (`users.info`).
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

from app.core.ai.contracts import ChatMessage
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

# "@kreuu" typed as plain text; whole handle only (not "@kreuu_fans", "me@kreuu.io").
_KREUU_HANDLE_RE = re.compile(r"(?<![\w.@])@kreuu(?![\w@])", re.IGNORECASE)

# Unlabelled Slack user mentions, "<@U0123ABC>", which need a users.info lookup.
_USER_MENTION_RE = re.compile(r"<@([UW][A-Z0-9]+)>")

_SLACK_TOKEN_RE = re.compile(r"<([^<>]+)>")


def clean_slack_markup(text: str) -> str:
    """Turn Slack mrkdwn tokens into plain text for history and the AI.

    `<@U123>`/`<@U123|ada>` -> `@U123`/`@ada`, `<#C1|general>` -> `#general`,
    `<!here>` -> `@here`, `<https://x.io|docs>` -> `docs (https://x.io)`,
    `<mailto:a@b.c|a@b.c>` -> `a@b.c`, and `&amp; &lt; &gt;` are unescaped.
    """

    def _replace(match: re.Match[str]) -> str:
        body = match.group(1)
        target, _, label = body.partition("|")
        if target.startswith("@"):
            return f"@{label}" if label else target
        if target.startswith("#"):
            return f"#{label}" if label else target
        if target.startswith("!"):
            name = target[1:]
            if name.lower().startswith("subteam^"):
                return label or "@group"
            if name.lower().startswith("date"):
                return label or name
            return f"@{name.lower()}"
        if target.startswith("mailto:"):
            return label or target[len("mailto:"):]
        if label and label != target:
            return f"{label} ({target})"
        return target

    cleaned = _SLACK_TOKEN_RE.sub(_replace, text)
    cleaned = cleaned.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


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
        self._user_names: dict[str, str] = {}  # users.info cache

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
        if subtype == "message_changed":
            return self._parse_edit(payload, event)
        if subtype == "message_deleted":
            return self._parse_delete(payload, event)
        if subtype in _IGNORED_SUBTYPES:
            return WebhookOutcome(ignored_reason=f"ignored Slack message subtype: {subtype!r}")

        raw_text = event.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return WebhookOutcome(ignored_reason="Slack event contains no text")

        team_id, channel_id, group_id = self._group(payload, event)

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

        # `ts` identifies a Slack message everywhere (the `message` and
        # `app_mention` copies, and later `message_changed`/`message_deleted`).
        message_id = ts
        thread_ts = str(event.get("thread_ts") or ts)

        sent_at: datetime | None = None
        try:
            sent_at = datetime.fromtimestamp(float(ts.split(".")[0]), tz=timezone.utc)
        except (ValueError, IndexError):
            sent_at = None

        is_mention = self._is_triggered(event_type, raw_text, event)
        text = self._strip_trigger(raw_text) if is_mention else raw_text
        cleaned_text = clean_slack_markup(text)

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
                "mentioned_user_ids": sorted(set(_USER_MENTION_RE.findall(text))),
            },
        )
        return WebhookOutcome(message=inbound)

    def _group(self, payload: Mapping[str, Any], event: Mapping[str, Any]) -> tuple[str, str, str]:
        team_raw = payload.get("team_id") or event.get("team")
        channel_raw = event.get("channel")
        if not team_raw or not channel_raw:
            raise NormalisationError(
                "Slack event missing team_id or channel",
                platform=self.platform,
            )
        team_id = sanitise_group_segment(str(team_raw), platform=self.platform, field_name="team_id")
        channel_id = sanitise_group_segment(str(channel_raw), platform=self.platform, field_name="channel")
        return team_id, channel_id, f"{team_id}-{channel_id}"

    def _parse_edit(self, payload: Mapping[str, Any], event: Mapping[str, Any]) -> WebhookOutcome:
        edited = event.get("message")
        if not isinstance(edited, Mapping) or not edited.get("ts"):
            return WebhookOutcome(ignored_reason="message_changed event has no message")
        if edited.get("bot_id") or edited.get("subtype") == "bot_message":
            return WebhookOutcome(ignored_reason="ignored edit of a bot message")
        raw_text = edited.get("text")
        if not isinstance(raw_text, str):
            return WebhookOutcome(ignored_reason="edited Slack message has no text")
        team_id, channel_id, group_id = self._group(payload, event)
        user_id = str(edited.get("user") or "unknown")
        text = self._strip_trigger(raw_text) if self._mentions_bot(raw_text) else raw_text
        return WebhookOutcome(
            message=InboundMessage(
                platform="slack",
                event_type="edit",
                group_id=group_id,
                channel_id=channel_id,
                message_id=str(edited["ts"]),
                sender_id=user_id,
                sender_name=user_id,
                text=clean_slack_markup(text),
                raw_text=raw_text,
                metadata={"team_id": team_id},
            )
        )

    def _parse_delete(self, payload: Mapping[str, Any], event: Mapping[str, Any]) -> WebhookOutcome:
        deleted_ts = event.get("deleted_ts") or (
            event.get("previous_message", {}).get("ts")
            if isinstance(event.get("previous_message"), Mapping)
            else None
        )
        if not deleted_ts:
            return WebhookOutcome(ignored_reason="message_deleted event has no deleted_ts")
        team_id, channel_id, group_id = self._group(payload, event)
        previous = event.get("previous_message")
        user_id = str(previous.get("user") or "unknown") if isinstance(previous, Mapping) else "unknown"
        return WebhookOutcome(
            message=InboundMessage(
                platform="slack",
                event_type="delete",
                group_id=group_id,
                channel_id=channel_id,
                message_id=str(deleted_ts),
                sender_id=user_id,
                sender_name=user_id,
                text="",
                metadata={"team_id": team_id},
            )
        )

    def _mentions_bot(self, text: str) -> bool:
        if self._bot_user_id and re.search(rf"<@{re.escape(self._bot_user_id)}(\|[^>]*)?>", text):
            return True
        return bool(_KREUU_HANDLE_RE.search(text))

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
        return self._mentions_bot(text)

    def _strip_trigger(self, text: str) -> str:
        cleaned = text.strip()
        if self._bot_user_id:
            cleaned = re.sub(rf"<@{re.escape(self._bot_user_id)}(\|[^>]*)?>", "", cleaned)
        elif cleaned.startswith("<@"):
            # app_mention without a configured bot ID: the leading mention is KREUU.
            cleaned = re.sub(r"^<@[A-Z0-9]+(\|[^>]*)?>", "", cleaned)
        cleaned = _KREUU_HANDLE_RE.sub("", cleaned)
        return re.sub(r"\s{2,}", " ", cleaned).strip()

    # ------------------------------------------------------------ enrichment

    async def enrich_inbound(self, message: InboundMessage) -> InboundMessage:
        """Replace Slack user IDs with display names (sender and `@U123` mentions).

        Uses `users.info` (needs the `users:read` scope) with an in-memory cache.
        The router calls this with a timeout and keeps the message unchanged if
        it fails.
        """
        if message.event_type != "message" or not self._bot_token:
            return message
        ids = set(message.metadata.get("mentioned_user_ids") or [])
        if message.sender_name == message.sender_id:
            ids.add(message.sender_id)
        if not ids:
            return message

        names = {user_id: await self._lookup_user_name(user_id) for user_id in ids}
        text = message.text
        for user_id, name in names.items():
            if name:
                text = re.sub(rf"@{re.escape(user_id)}\b", f"@{name}", text)
        sender_name = names.get(message.sender_id) or message.sender_name
        return message.model_copy(update={"text": text, "sender_name": sender_name})

    async def _lookup_user_name(self, user_id: str) -> str | None:
        if user_id in self._user_names:
            return self._user_names[user_id]
        response = await self._http.get_json(
            f"{self._api_base_url}/users.info",
            params={"user": user_id},
            headers={"Authorization": f"Bearer {self._bot_token}"},
            timeout=self._request_timeout,
        )
        name: str | None = None
        body = response.body if isinstance(response.body, dict) else {}
        if response.is_success and body.get("ok"):
            user = body.get("user") or {}
            profile = user.get("profile") or {}
            name = (
                profile.get("display_name")
                or profile.get("real_name")
                or user.get("real_name")
                or user.get("name")
            ) or None
        if name is not None:
            self._user_names[user_id] = str(name)
        return name

    async def fetch_recent_history(
        self,
        inbound: InboundMessage,
        *,
        limit: int = 15,
    ) -> list[tuple[str, ChatMessage]]:
        """Backfill recent Slack channel (and active thread) history on cold start.

        Uses `conversations.history` (and `conversations.replies` when triggered
        inside a thread). Requires `channels:history`, `groups:history`, or
        `im:history`. Returns oldest-first `(message_ts, ChatMessage)` pairs,
        excluding the triggering message itself.
        """
        if not self._bot_token or not inbound.channel_id:
            return []

        headers = {"Authorization": f"Bearer {self._bot_token}"}
        fetch_limit = str(min(max(limit + 5, 10), 50))
        params: dict[str, str] = {
            "channel": inbound.channel_id,
            "limit": fetch_limit,
        }
        if inbound.message_id:
            params["latest"] = inbound.message_id
            params["inclusive"] = "false"

        raw_by_ts: dict[str, Mapping[str, Any]] = {}

        hist_resp = await self._http.get_json(
            f"{self._api_base_url}/conversations.history",
            params=params,
            headers=headers,
            timeout=self._request_timeout,
        )
        hist_body = hist_resp.body if isinstance(hist_resp.body, dict) else {}
        if hist_resp.is_success and hist_body.get("ok"):
            for item in hist_body.get("messages") or []:
                if isinstance(item, Mapping) and item.get("ts"):
                    raw_by_ts[str(item["ts"])] = item

        thread_ts = str(inbound.metadata.get("thread_ts") or "")
        if thread_ts and thread_ts != inbound.message_id:
            replies_resp = await self._http.get_json(
                f"{self._api_base_url}/conversations.replies",
                params={
                    "channel": inbound.channel_id,
                    "ts": thread_ts,
                    "limit": fetch_limit,
                },
                headers=headers,
                timeout=self._request_timeout,
            )
            replies_body = replies_resp.body if isinstance(replies_resp.body, dict) else {}
            if replies_resp.is_success and replies_body.get("ok"):
                for item in replies_body.get("messages") or []:
                    if isinstance(item, Mapping) and item.get("ts"):
                        raw_by_ts[str(item["ts"])] = item

        if not raw_by_ts:
            return []

        ignored_history_subtypes = _IGNORED_SUBTYPES - {"bot_message"} | {"tombstone"}

        def _ts_sort_key(ts_str: str) -> tuple[float, str]:
            try:
                return (float(ts_str), ts_str)
            except ValueError:
                return (0.0, ts_str)

        sorted_items = sorted(raw_by_ts.items(), key=lambda pair: _ts_sort_key(pair[0]))

        # Collect user IDs to resolve display names (capped via cache).
        results: list[tuple[str, ChatMessage]] = []
        for ts_str, item in sorted_items:
            if ts_str == inbound.message_id:
                continue
            subtype = str(item.get("subtype") or "")
            if subtype in ignored_history_subtypes:
                continue

            raw_text = str(item.get("text") or "")
            cleaned = clean_slack_markup(raw_text)
            if not cleaned:
                continue

            user_id = str(item.get("user") or item.get("bot_id") or "unknown")
            is_bot = bool(
                item.get("bot_id")
                or subtype == "bot_message"
                or (self._bot_user_id and user_id == self._bot_user_id)
            )
            if is_bot:
                sender_name = (
                    "KREUU"
                    if (self._bot_user_id and user_id == self._bot_user_id)
                    else str(item.get("username") or "KREUU")
                )
            else:
                try:
                    resolved = await self._lookup_user_name(user_id)
                except Exception:
                    resolved = None
                sender_name = resolved or user_id

            # Replace @U... mentions with cached display names when available.
            for mentioned_id in re.findall(r"@([UW][A-Z0-9]+)\b", cleaned):
                cached = self._user_names.get(mentioned_id)
                if cached:
                    cleaned = re.sub(rf"@{re.escape(mentioned_id)}\b", f"@{cached}", cleaned)

            sent_at: datetime | None = None
            try:
                sent_at = datetime.fromtimestamp(float(ts_str), tz=timezone.utc)
            except (ValueError, OSError):
                sent_at = None

            results.append(
                (
                    ts_str,
                    ChatMessage(
                        sender_id=user_id,
                        sender_name=sender_name,
                        text=cleaned,
                        sent_at=sent_at,
                        is_bot=is_bot,
                    ),
                )
            )

        return results[-limit:]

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
