"""FastAPI router exposing KREUU Connect webhooks (`POST /webhooks/{platform}`).

A thin wrapper around `WebhookHandler` so the API gateway (`app/api/`, Uncle T)
can mount every messaging webhook with one line:

    from app.integrations.http_routes import create_webhook_router
    app.include_router(create_webhook_router(webhook_handler))

Platform URLs to configure:
- Telegram `setWebhook`:            https://<host>/webhooks/telegram
- Slack Event Subscriptions:        https://<host>/webhooks/slack
- Discord Interactions Endpoint:    https://<host>/webhooks/discord
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from app.integrations.webhook_handler import WebhookHandler


def create_webhook_router(handler: WebhookHandler, *, prefix: str = "/webhooks") -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["webhooks"])

    @router.post("/{platform}")
    async def receive_webhook(platform: str, request: Request, background: BackgroundTasks) -> JSONResponse:
        result = await handler.handle(
            platform,
            headers=request.headers,
            # The raw bytes are needed for signature verification.
            raw_body=await request.body(),
            schedule_background=background.add_task,
        )
        return JSONResponse(status_code=result.status_code, content=result.body)

    return router
