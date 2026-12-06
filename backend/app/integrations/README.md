# KREUU Connect (`app/integrations/`)

**Owner:** Express. Implements the full KREUU Connect integration layer connecting **Telegram**, **Slack**, and **Discord** to `MessageRouterService` and `KREUU Core`.

## Components

| Component | Path | Responsibility |
|---|---|---|
| **Webhook Handler** | `webhook_handler.py` | Framework-agnostic HTTP entry point (`WebhookHandler.handle()`) handling signature verification, JSON parsing, challenge/PING handshakes, Discord 3-second deferred ACK (`type: 5`, always on for slash commands), and HTTP status mapping (`200/400/401/403/404/429/500/502/503/504`). Unexpected errors are logged and returned as a JSON `500`, never an unhandled exception. |
| **Adapter Registry** | `registry.py` | `AdapterRegistry` mapping `"telegram"`, `"slack"`, `"discord"` to configured adapters. |
| **Telegram Adapter** | `telegram/adapter.py` | Bot API webhook verification, negative supergroup chat IDs, `@mention` / `/kreuu` / reply triggers, `sendMessage` (4096-char chunking), `send_typing_action`, `set_webhook`, `delete_webhook`. |
| **Slack Adapter + Bolt Bridge** | `slack/adapter.py`, `slack/bolt.py` | HMAC-SHA256 verification (5-min replay guard), `url_verification`, `<team_id>-<channel_id>` group IDs, `chat.postMessage` threading (4000-char chunking), plus `SlackBoltBridge` / `create_slack_bolt_app()` for **Slack Bolt for Python**. |
| **Discord Adapter + Bot Bridge** | `discord/adapter.py`, `discord/bot.py` | Ed25519 verification, `PING`/`PONG`, slash command interactions + followup webhook, `MESSAGE_CREATE` (`<guild_id>-<channel_id>` / `dm-<channel_id>`), 2000-char chunking, plus `DiscordBotBridge` / `create_discord_client()` for `discord.py`. |

## Dependencies

Install `backend/requirements-integrations.txt` alongside `requirements.txt`. Without
`PyNaCl`, every Discord interaction fails signature verification and is rejected
with HTTP 401.

## Wiring Into FastAPI (`app/api/`, Uncle T)

```python
from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from app.core.ai.router import get_provider
from app.core.langgraph.engine import KreuuCore
from app.integrations import (
    AdapterRegistry,
    DiscordAdapter,
    SlackAdapter,
    TelegramAdapter,
    WebhookHandler,
)
from app.services import MessageRouterService

registry = AdapterRegistry(TelegramAdapter(), SlackAdapter(), DiscordAdapter())
router_service = MessageRouterService(
    core=KreuuCore(provider=get_provider()),
    adapters=registry.as_mapping(),
)
webhook_handler = WebhookHandler(router_service)

api_router = APIRouter(prefix="/webhooks", tags=["webhooks"])

@api_router.post("/{platform}")
async def receive_webhook(platform: str, request: Request, bg: BackgroundTasks):
    res = await webhook_handler.handle(
        platform,
        headers=request.headers,
        raw_body=await request.body(),
        # Discord slash commands are acknowledged at once and answered after the
        # response is sent; pass the bound method itself, not a coroutine.
        schedule_background=bg.add_task,
    )
    return JSONResponse(status_code=res.status_code, content=res.body)
```
