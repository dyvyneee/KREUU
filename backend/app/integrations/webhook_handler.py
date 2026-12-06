"""Unified Webhook Handler for KREUU Connect (PDF 2, Section 2.2).

Receives raw HTTP webhook requests from Telegram, Slack, and Discord, parses
JSON safely, enforces webhook signature verification, answers platform
handshakes, and acknowledges real messages immediately while the AI reply is
produced in the background (in-process or by a Celery worker, see
`app.services.dispatch`). Every outcome/error maps to a clean HTTP status + JSON
body so Uncle T's FastAPI routes in `app/api/` stay thin and consistent.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Mapping

from app.core.ai.contracts import Platform
from app.core.langgraph.isolation import InvalidGroupError, make_thread_id
from app.services.dispatch import (
    FAILURE_REPLY_TEXT,
    BackgroundJob,
    BackgroundTaskScheduler,
    InProcessDispatcher,
    JobRetryPolicy,
)
from app.services.exceptions import (
    DeliveryError,
    KreuuServiceError,
    NormalisationError,
    PermissionDeniedError,
    RateLimitError,
    ReplyDeliveryError,
    UnsupportedPlatformError,
    UpstreamTimeoutError,
    WebhookVerificationError,
)
from app.services.interfaces import InboundMessage, MessageDispatcherProtocol
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

__all__ = [
    "BackgroundJob",
    "BackgroundTaskScheduler",
    "DISCORD_DEFERRED_FAILURE_TEXT",
    "WebhookHTTPResult",
    "WebhookHandler",
]

DISCORD_DEFERRED_FAILURE_TEXT = FAILURE_REPLY_TEXT

DISCORD_EMPTY_COMMAND_RESPONSE: dict[str, Any] = {
    "type": 4,  # CHANNEL_MESSAGE_WITH_SOURCE
    "data": {
        "content": "Ask me something, e.g. `/kreuu prompt: summarise today`.",
        "flags": 64,  # EPHEMERAL
        "allowed_mentions": {"parse": []},
    },
}


@dataclass(frozen=True)
class WebhookHTTPResult:
    """Framework-agnostic HTTP response produced by `WebhookHandler`."""

    status_code: int
    body: dict[str, Any]


def _error(status_code: int, code: str, detail: str, **extra: Any) -> WebhookHTTPResult:
    return WebhookHTTPResult(status_code=status_code, body={"error": code, "detail": detail, **extra})


class WebhookHandler:
    """Single KREUU Connect entry point for incoming external platform webhooks.

    By default every routable message is acknowledged at once
    (`{"status": "accepted"}`, or `{"type": 5}` for Discord slash commands) and
    handed to `dispatcher`. Without a dispatcher, an `InProcessDispatcher` runs
    the work in this process, using `schedule_background` (FastAPI's
    `BackgroundTasks.add_task`) when given, else an asyncio task. Pass
    `dispatcher=CeleryDispatcher()` to queue work for Celery workers.

    `process_in_background=False` routes inline and returns the full
    `RoutingResult`; use it only in tests or local debugging, because slow AI
    replies would then exceed the platforms' webhook timeouts.
    """

    def __init__(
        self,
        router_service: MessageRouterService,
        *,
        verify_signatures: bool = True,
        dispatcher: MessageDispatcherProtocol | None = None,
        process_in_background: bool = True,
        job_retry_policy: JobRetryPolicy | None = None,
    ) -> None:
        self._router = router_service
        self._verify = verify_signatures
        self._dispatcher = dispatcher
        self._in_process = InProcessDispatcher(router_service, retry_policy=job_retry_policy)
        self._background = process_in_background

    async def handle(
        self,
        platform: str,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
        defer_discord_interactions: bool = True,
        schedule_background: BackgroundTaskScheduler | None = None,
    ) -> WebhookHTTPResult:
        """Process one raw HTTP webhook from `platform` and return an HTTP status + JSON body.

        `defer_discord_interactions=False` routes Discord slash commands inline
        (tests only); other messages follow `process_in_background`.
        """
        try:
            return await self._handle(
                platform,
                headers=headers,
                raw_body=raw_body,
                defer_discord_interactions=defer_discord_interactions,
                schedule_background=schedule_background,
            )
        except Exception:
            logger.exception("Unhandled error while processing %s webhook", platform)
            return _error(500, "internal_error", "KREUU could not process this webhook")

    async def _handle(
        self,
        platform: str,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
        defer_discord_interactions: bool,
        schedule_background: BackgroundTaskScheduler | None,
    ) -> WebhookHTTPResult:
        normalised_platform = platform.strip().lower()
        if normalised_platform not in {"telegram", "slack", "discord"}:
            return _error(404, "unsupported_platform", f"Unsupported messaging platform: {platform!r}")

        typed_platform: Platform = normalised_platform  # type: ignore[assignment]

        try:
            adapter = self._router.get_adapter(typed_platform)
        except UnsupportedPlatformError as exc:
            return _error(404, exc.code, exc.message)

        if self._verify:
            try:
                adapter.verify_webhook(headers=headers, raw_body=raw_body)
            except WebhookVerificationError as exc:
                return _error(401, exc.code, exc.message)

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error(400, "invalid_json", f"Invalid JSON payload: {exc}")

        if not isinstance(payload, dict):
            return _error(400, "invalid_payload", "Webhook JSON body must be an object")

        try:
            outcome = adapter.parse_webhook(payload)
        except NormalisationError as exc:
            return _error(400, exc.code, exc.message)

        if outcome.immediate_response is not None:
            # Handshakes: Slack `url_verification`, Discord `PING`.
            return WebhookHTTPResult(status_code=200, body=outcome.immediate_response)

        is_discord_command = typed_platform == "discord" and payload.get("type") == 2

        if outcome.message is None:
            if is_discord_command:
                # Nothing to answer (a command with no text): still acknowledge it.
                return WebhookHTTPResult(status_code=200, body=DISCORD_EMPTY_COMMAND_RESPONSE)
            return WebhookHTTPResult(
                status_code=200,
                body={"status": "ignored", "reason": outcome.ignored_reason or "no routable message"},
            )

        inbound = outcome.message
        try:
            # Reject malformed group IDs now, while the platform can still see an error.
            make_thread_id(inbound.platform, inbound.group_id)
        except InvalidGroupError as exc:
            return _error(400, "invalid_group", str(exc))

        inline = not self._background or (is_discord_command and not defer_discord_interactions)
        if inline:
            return await self._route_inline(inbound)

        dispatcher = self._dispatcher
        if dispatcher is None:
            dispatcher = (
                self._in_process.with_scheduler(schedule_background)
                if schedule_background is not None
                else self._in_process
            )
        try:
            await dispatcher.dispatch(inbound)
        except Exception:
            # e.g. the Celery broker is unreachable: ask the platform to retry.
            logger.exception("Could not dispatch %s message %s", typed_platform, inbound.message_id)
            return _error(503, "dispatch_unavailable", "KREUU is temporarily unavailable")

        if is_discord_command:
            return WebhookHTTPResult(status_code=200, body={"type": 5})  # DEFERRED_CHANNEL_MESSAGE
        return WebhookHTTPResult(
            status_code=200,
            body={
                "status": "accepted",
                "platform": inbound.platform,
                "group_id": inbound.group_id,
                "message_id": inbound.message_id,
            },
        )

    async def drain_background(self) -> None:
        """Wait for in-process background work started without a scheduler."""
        await self._in_process.drain()

    async def _route_inline(self, inbound: InboundMessage) -> WebhookHTTPResult:
        try:
            result = await self._router.route_message(inbound)
        except ReplyDeliveryError as wrapper:
            # Report the platform error that stopped delivery (429, 502, ...).
            cause = wrapper.__cause__
            return self._error_for(cause if isinstance(cause, Exception) else wrapper)
        except Exception as exc:
            return self._error_for(exc)
        return WebhookHTTPResult(status_code=200, body=result.model_dump(mode="json"))

    @staticmethod
    def _error_for(exc: Exception) -> WebhookHTTPResult:
        try:
            raise exc
        except NormalisationError as exc:
            return _error(400, exc.code, exc.message)
        except PermissionDeniedError as exc:
            return _error(403, exc.code, exc.message)
        except RateLimitError as exc:
            return _error(429, exc.code, exc.message, retry_after=exc.retry_after)
        except UpstreamTimeoutError as exc:
            return _error(504, exc.code, exc.message)
        except DeliveryError as exc:
            return _error(502, exc.code, exc.message)
        except InvalidGroupError as exc:
            return _error(400, "invalid_group", str(exc))
        except KreuuServiceError as exc:
            return _error(503 if exc.retryable else 500, exc.code, exc.message)
        # Anything else propagates to `handle()`, which logs it and returns a JSON 500.
