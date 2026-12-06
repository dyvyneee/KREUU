# KREUU Connect (`app/integrations/`)

**Owner:** Express. Implements the full KREUU Connect integration layer connecting **Telegram**, **Slack**, and **Discord** to `MessageRouterService` and `KREUU Core`.

## Components

| Component | Path | Responsibility |
|---|---|---|
| **Webhook Handler** | `webhook_handler.py` | Framework-agnostic HTTP entry point (`WebhookHandler.handle()`): signature verification, JSON parsing, challenge/PING handshakes, then an immediate `200 {"status": "accepted"}` (Discord slash commands: `{"type": 5}`) while the reply is produced in the background by a dispatcher. Ignored events return `200 {"status": "ignored"}`; a dispatcher outage returns `503` so the platform retries. Unexpected errors are logged and returned as a JSON `500`. |
| **Runtime factory** | `runtime.py` | `build_router_service()`: router wired to KREUU Core, `RedisConversationStore` and adapters configured from the environment. Used by the Celery worker. |
| **Adapter Registry** | `registry.py` | `AdapterRegistry` mapping `"telegram"`, `"slack"`, `"discord"` to configured adapters. |
| **Telegram Adapter** | `telegram/adapter.py` | Bot API webhook verification, negative supergroup chat IDs, `@mention` / `/kreuu` / reply triggers (whole-handle match), `edited_message` as history edits, `sendMessage` (4096-char chunking), `send_typing_action`, `set_webhook`, `delete_webhook`. |
| **Slack Adapter + Bolt Bridge** | `slack/adapter.py`, `slack/bolt.py` | HMAC-SHA256 verification (5-min replay guard), `url_verification`, `<team_id>-<channel_id>` group IDs, `message_changed`/`message_deleted` as history edits/deletes, mrkdwn clean-up, display names via `users.info` (needs the `users:read` scope), `chat.postMessage` threading (4000-char chunking), plus `SlackBoltBridge` / `create_slack_bolt_app()` for **Slack Bolt for Python**. |
| **Discord Adapter + Bot Bridge** | `discord/adapter.py`, `discord/bot.py` | Ed25519 verification, `PING`/`PONG`, slash command interactions + followup webhook, `MESSAGE_CREATE` (`<guild_id>-<channel_id>` / `dm-<channel_id>`), `MESSAGE_UPDATE`/`MESSAGE_DELETE` as history edits/deletes, 2000-char chunking, plus `DiscordBotBridge` / `create_discord_client()` for `discord.py`. |

## Dependencies

Install `backend/requirements-integrations.txt` alongside `requirements.txt`. Without
`PyNaCl`, every Discord interaction fails signature verification and is rejected
with HTTP 401. `fakeredis[lua]` is only needed to run the Redis store tests.

## Background processing, shared history and permissions

- **Dispatch** (`app/services/dispatch.py`): without a `dispatcher`, `WebhookHandler`
  runs routing in-process after the response (FastAPI `BackgroundTasks`). For
  production pass `dispatcher=CeleryDispatcher()`; it queues
  `app.services.messaging_tasks.route_inbound_message`, and a worker runs
  `celery -A app.services.celery_app worker --loglevel=info`. If routing fails in
  the background, KREUU posts a short apology to the requester.
- **History** (`app/services/redis_conversation_store.py`): `RedisConversationStore`
  keeps per-group history (default 500 messages, 30-day TTL), dedupe markers and
  locks in Redis so every API process and worker sees the same state. The
  in-memory store is for tests and single-process development only.
- **Locks**: a short `state` lock per group guards history writes; a separate
  `reply` lock lets one AI reply run per group at a time, so messages keep being
  recorded while KREUU is answering.
- **Edits/deletes** update or remove the stored message so the AI never sees
  stale or deleted text. Telegram does not report deletions to bots.
- **Actions**: each request is classified (`app/services/actions.py`: chat,
  summarise, research, brainstorm, extract_actions) and checked with
  `GroupPermissionService.can_perform_action`; a disallowed action returns
  `denied_action` without calling the AI. A bare mention gets a usage hint.

## Retries and timeouts

| Layer | What is retried | Limits |
|---|---|---|
| AI call (`MessageRouterService`) | Timeouts, connection errors, retryable provider errors | 3 attempts, `KREUU_AI_TIMEOUT_SECONDS` each (default 30), all within `KREUU_REPLY_DEADLINE_SECONDS` (default 90) |
| Delivery (adapters) | Platform 5xx, timeouts, 429 rate limits | 3 attempts, `KREUU_DELIVERY_TIMEOUT_SECONDS` each (default 10); a `Retry-After` up to 30 s is waited out in full; chunks already posted are not re-sent |
| Whole job (`route_safely`, Celery task) | Transient failures before delivery (provider outage, busy Redis lock, long rate limit) | 3 runs, 5 s then 10 s apart (or the platform's `Retry-After`, up to 5 min); Celery retries survive worker restarts (`acks_late`) and each run has soft/hard time limits derived from the reply deadline |

Never retried: non-transient errors (bad AI output, invalid config) and
failures during delivery (`ReplyDeliveryError`), since part of the reply may
already be posted. When KREUU gives up on a request, the requester gets a short
apology ("took too long" for timeouts) instead of silence.

## Wiring Into FastAPI (`app/api/`, Uncle T)

`create_webhook_router()` (`http_routes.py`) mounts `POST /webhooks/{platform}`
for all three platforms. Point Telegram `setWebhook`, Slack Event Subscriptions
and the Discord Interactions Endpoint at `https://<host>/webhooks/<platform>`.

```python
from app.core.ai.router import get_provider
from app.core.langgraph.engine import KreuuCore
from app.integrations import AdapterRegistry, DiscordAdapter, SlackAdapter, TelegramAdapter, WebhookHandler
from app.integrations.http_routes import create_webhook_router
from app.integrations.runtime import build_redis_store
from app.services import MessageRouterService
from app.services.dispatch import CeleryDispatcher
from app.services.resilience import TimeoutConfig

registry = AdapterRegistry(TelegramAdapter(), SlackAdapter(), DiscordAdapter())
router_service = MessageRouterService(
    core=KreuuCore(provider=get_provider()),
    adapters=registry.as_mapping(),
    conversation_store=build_redis_store(),
    timeouts=TimeoutConfig.from_env(),
)
# Omit `dispatcher` to process in the API process instead of a Celery worker.
webhook_handler = WebhookHandler(router_service, dispatcher=CeleryDispatcher())

app.include_router(create_webhook_router(webhook_handler))
```

## Tests

- `tests/integrations/test_http_end_to_end.py`: signed HTTP webhooks through
  FastAPI for Telegram, Slack and Discord (verification, handshakes, replies,
  Slack retries and rate limits, job retries, timeouts, group isolation, Redis).
- `tests/services/test_retry_and_timeouts.py`: retry/deadline rules, env
  configuration, in-process and Celery job retries.