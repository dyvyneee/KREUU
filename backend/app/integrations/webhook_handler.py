"""Unified Webhook Handler for KREUU Connect (PDF 2, Section 2.2).

Receives raw HTTP webhook requests from Telegram, Slack, and Discord, parses
JSON safely, enforces webhook signature verification, supports optional
background dispatch (e.g. Discord's 3-second deferred interaction requirement),
and maps every outcome/error to a clean HTTP status + JSON body so Uncle T's
FastAPI routes in `app/api/` stay thin and consistent.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from app.core.ai.contracts import Platform
from app.core.langgraph.isolation import InvalidGroupError
from app.services.exceptions import (
    DeliveryError,
    KreuuServiceError,
    NormalisationError,
    PermissionDeniedError,
    RateLimitError,
    UnsupportedPlatformError,
    UpstreamTimeoutError,
    WebhookVerificationError,
)
from app.services.interfaces import InboundMessage, OutboundMessage, RoutingResult
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

BackgroundJob = Callable[[], Awaitable[Any]]
"""A zero-argument async function, e.g. what FastAPI's `BackgroundTasks.add_task` accepts."""

BackgroundTaskScheduler = Callable[[BackgroundJob], None]

DISCORD_DEFERRED_FAILURE_TEXT = (
    "Sorry, KREUU couldn't finish that request. Please try again in a moment."
)


@dataclass(frozen=True)
class WebhookHTTPResult:
    """Framework-agnostic HTTP response produced by `WebhookHandler`."""

    status_code: int
    body: dict[str, Any]


class WebhookHandler:
    """Single KREUU Connect entry point for incoming external platform webhooks."""

    def __init__(
        self,
        router_service: MessageRouterService,
        *,
        verify_signatures: bool = True,
    ) -> None:
        self._router = router_service
        self._verify = verify_signatures
        # Strong references to fire-and-forget tasks so they aren't garbage collected.
        self._background_tasks: set[asyncio.Task[Any]] = set()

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

        Discord slash commands must be acknowledged within 3 seconds and the reply
        can only be posted as a followup *after* that acknowledgement, so they are
        always deferred (`{"type": 5}`) and answered in the background. Pass
        `schedule_background=background_tasks.add_task` from FastAPI to run the job
        after the response is sent; otherwise an `asyncio` task is used.
        `defer_discord_interactions=False` is only for tests that need the
        synchronous path.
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
            return WebhookHTTPResult(
                status_code=500,
                body={
                    "error": "internal_error",
                    "detail": "KREUU could not process this webhook",
                },
            )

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
            return WebhookHTTPResult(
                status_code=404,
                body={
                    "error": "unsupported_platform",
                    "detail": f"Unsupported messaging platform: {platform!r}",
                },
            )

        typed_platform: Platform = normalised_platform  # type: ignore[assignment]

        try:
            adapter = self._router.get_adapter(typed_platform)
        except UnsupportedPlatformError as exc:
            return WebhookHTTPResult(
                status_code=404,
                body={"error": exc.code, "detail": exc.message},
            )

        if self._verify:
            try:
                adapter.verify_webhook(headers=headers, raw_body=raw_body)
            except WebhookVerificationError as exc:
                return WebhookHTTPResult(
                    status_code=401,
                    body={"error": exc.code, "detail": exc.message},
                )

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return WebhookHTTPResult(
                status_code=400,
                body={"error": "invalid_json", "detail": f"Invalid JSON payload: {exc}"},
            )

        if not isinstance(payload, dict):
            return WebhookHTTPResult(
                status_code=400,
                body={"error": "invalid_payload", "detail": "Webhook JSON body must be an object"},
            )

        # Discord slash commands (`type == 2`): acknowledge within Discord's 3-second
        # window with `{"type": 5}` and post the answer as a followup in the background.
        if (
            typed_platform == "discord"
            and defer_discord_interactions
            and payload.get("type") == 2
        ):
            try:
                outcome = adapter.parse_webhook(payload)
            except NormalisationError as exc:
                return WebhookHTTPResult(
                    status_code=400,
                    body={"error": exc.code, "detail": exc.message},
                )

            if outcome.message is not None:
                inbound = outcome.message

                async def job() -> RoutingResult | None:
                    return await self._route_deferred_interaction(inbound)

                if schedule_background is not None:
                    schedule_background(job)
                else:
                    task = asyncio.create_task(job())
                    self._background_tasks.add(task)
                    task.add_done_callback(self._background_tasks.discard)
                return WebhookHTTPResult(
                    status_code=200,
                    body={"type": 5},  # DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE
                )

            # Nothing to answer (e.g. a command with no text): still acknowledge it.
            return WebhookHTTPResult(
                status_code=200,
                body={
                    "type": 4,  # CHANNEL_MESSAGE_WITH_SOURCE
                    "data": {
                        "content": "Ask me something, e.g. `/kreuu prompt: summarise today`.",
                        "flags": 64,  # EPHEMERAL
                        "allowed_mentions": {"parse": []},
                    },
                },
            )

        try:
            result = await self._router.handle_webhook(
                typed_platform,
                headers=headers,
                raw_body=raw_body,
                payload=payload,
                verify_signature=False,  # already verified above
            )
        except NormalisationError as exc:
            return WebhookHTTPResult(
                status_code=400,
                body={"error": exc.code, "detail": exc.message},
            )
        except PermissionDeniedError as exc:
            return WebhookHTTPResult(
                status_code=403,
                body={"error": exc.code, "detail": exc.message},
            )
        except RateLimitError as exc:
            return WebhookHTTPResult(
                status_code=429,
                body={
                    "error": exc.code,
                    "detail": exc.message,
                    "retry_after": exc.retry_after,
                },
            )
        except UpstreamTimeoutError as exc:
            return WebhookHTTPResult(
                status_code=504,
                body={"error": exc.code, "detail": exc.message},
            )
        except DeliveryError as exc:
            return WebhookHTTPResult(
                status_code=502,
                body={"error": exc.code, "detail": exc.message},
            )

        except InvalidGroupError as exc:
            return WebhookHTTPResult(
                status_code=400,
                body={"error": "invalid_group", "detail": str(exc)},
            )
        except KreuuServiceError as exc:
            status = 503 if exc.retryable else 500
            return WebhookHTTPResult(
                status_code=status,
                body={"error": exc.code, "detail": exc.message},
            )

        if result.status == "challenge" and result.immediate_response is not None:
            return WebhookHTTPResult(status_code=200, body=result.immediate_response)

        return WebhookHTTPResult(status_code=200, body=result.model_dump(mode="json"))

    async def _route_deferred_interaction(
        self,
        inbound: InboundMessage,
    ) -> RoutingResult | None:
        """Background job for a deferred Discord interaction.

        Never raises: on failure it logs the error and replaces Discord's
        "KREUU is thinking..." placeholder with a short apology so the user
        isn't left waiting.
        """
        try:
            return await self._router.route_message(inbound)
        except Exception:
            logger.exception(
                "Deferred Discord interaction failed for group=%s message=%s",
                inbound.group_id,
                inbound.message_id,
            )
            try:
                adapter = self._router.get_adapter(inbound.platform)
                await adapter.send_message(
                    OutboundMessage(
                        platform=inbound.platform,
                        group_id=inbound.group_id,
                        channel_id=inbound.channel_id or inbound.group_id,
                        text=DISCORD_DEFERRED_FAILURE_TEXT,
                        metadata=dict(inbound.metadata),
                    )
                )
            except Exception:
                logger.exception("Could not send Discord failure followup")
            return None
