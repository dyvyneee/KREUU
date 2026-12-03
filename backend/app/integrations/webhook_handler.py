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
from typing import Any, Callable, Mapping

from app.core.ai.contracts import Platform
from app.services.exceptions import (
    DeliveryError,
    NormalisationError,
    PermissionDeniedError,
    RateLimitError,
    UnsupportedPlatformError,
    UpstreamTimeoutError,
    WebhookVerificationError,
)
from app.services.router_service import MessageRouterService

logger = logging.getLogger(__name__)

BackgroundTaskScheduler = Callable[[Any], None]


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

    async def handle(
        self,
        platform: str,
        *,
        headers: Mapping[str, str],
        raw_body: bytes,
        defer_discord_interactions: bool = False,
        schedule_background: BackgroundTaskScheduler | None = None,
    ) -> WebhookHTTPResult:
        """Process one raw HTTP webhook from `platform` and return an HTTP status + JSON body."""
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

        # Optional Discord 3-second deferred ACK mode for slash commands (`type == 2`):
        # Returns `{"type": 5}` immediately while routing & posting the followup asynchronously.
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
                coro = self._router.route_message(outcome.message)
                if schedule_background is not None:
                    schedule_background(coro)
                else:
                    asyncio.create_task(coro)
                return WebhookHTTPResult(
                    status_code=200,
                    body={"type": 5},  # DEFERRED_CHANNEL_MESSAGE_WITH_SOURCE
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

        if result.status == "challenge" and result.immediate_response is not None:
            return WebhookHTTPResult(status_code=200, body=result.immediate_response)

        return WebhookHTTPResult(status_code=200, body=result.model_dump(mode="json"))
