"""FastAPI webhook routes wired to the app's lifespan-managed `WebhookHandler`."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from app.integrations.webhook_handler import WebhookHandler

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@router.post("/{platform}")
async def receive_webhook(
    platform: str,
    request: Request,
    background: BackgroundTasks,
) -> JSONResponse:
    """Receive an inbound Telegram, Slack, or Discord webhook request."""
    handler: WebhookHandler | None = getattr(request.app.state, "webhook_handler", None)
    if handler is None:
        detail = getattr(
            request.app.state,
            "webhook_startup_error",
            "KREUU Connect webhook handler is not configured.",
        )
        return JSONResponse(
            status_code=503,
            content={"error": "webhook_handler_unavailable", "detail": detail},
        )

    result = await handler.handle(
        platform,
        headers=request.headers,
        raw_body=await request.body(),
        schedule_background=background.add_task,
    )
    return JSONResponse(status_code=result.status_code, content=result.body)
