"""Tests for WebhookHandler, SlackBoltBridge, DiscordBotBridge, and Telegram bot ops."""

import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace

from app.core.ai.contracts import CoreRequest, CoreResponse
from app.core.langgraph.isolation import make_thread_id
from app.integrations import (
    AdapterRegistry,
    DiscordAdapter,
    DiscordBotBridge,
    FakeHTTPClient,
    SlackAdapter,
    SlackBoltBridge,
    TelegramAdapter,
    WebhookHandler,
)
from app.services import HTTPResponse, MessageRouterService, RetryPolicy


def run(coro):
    return asyncio.run(coro)


class _StubCore:
    def __init__(self) -> None:
        self.requests: list[CoreRequest] = []

    async def handle(self, request: CoreRequest) -> CoreResponse:
        self.requests.append(request)
        return CoreResponse(
            reply=f"Handled: {request.message.text}",
            model="stub-model",
            thread_id=make_thread_id(request.platform, request.group_id),
        )


def _make_handler():
    core = _StubCore()
    tg_http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
    sl_http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1700000099.000100"}))
    dc_http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "dc-99"}))

    telegram = TelegramAdapter(
        bot_token="tg-tok",
        bot_username="kreuu_bot",
        webhook_secret="tg-secret",
        http_client=tg_http,
    )
    slack = SlackAdapter(
        bot_token="xoxb-tok",
        signing_secret="slack-secret",
        bot_user_id="U_KREUU",
        clock=lambda: 1700000100.0,
        http_client=sl_http,
    )
    discord = DiscordAdapter(
        bot_token="dc-tok",
        bot_user_id="999000",
        public_key="00" * 32,
        application_id="app-1",
        signature_verifier=lambda _p, _s, _m: True,
        http_client=dc_http,
    )
    registry = AdapterRegistry(telegram, slack, discord)
    router = MessageRouterService(
        core=core,
        adapters=registry.as_mapping(),
        core_retry_policy=RetryPolicy(max_attempts=1, base_delay_seconds=0.0, jitter_ratio=0.0),
        delivery_retry_policy=RetryPolicy(max_attempts=1, base_delay_seconds=0.0, jitter_ratio=0.0),
    )
    handler = WebhookHandler(router)
    return {
        "core": core,
        "router": router,
        "handler": handler,
        "telegram": telegram,
        "slack": slack,
        "discord": discord,
        "tg_http": tg_http,
        "sl_http": sl_http,
        "dc_http": dc_http,
    }


def test_webhook_handler_maps_errors_and_challenges():
    env = _make_handler()
    handler = env["handler"]

    # Unsupported platform -> 404
    res_404 = run(handler.handle("whatsapp", headers={}, raw_body=b"{}"))
    assert res_404.status_code == 404

    # Invalid Telegram secret -> 401
    res_401 = run(
        handler.handle(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            raw_body=b"{}",
        )
    )
    assert res_401.status_code == 401

    # Malformed JSON -> 400
    res_400 = run(
        handler.handle(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
            raw_body=b"{not-json",
        )
    )
    assert res_400.status_code == 400

    # Slack url_verification -> 200 with challenge
    body = json.dumps({"type": "url_verification", "challenge": "xyz-999"}).encode("utf-8")
    ts = "1700000090"
    sig = hmac.new(b"slack-secret", f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    res_challenge = run(
        handler.handle(
            "slack",
            headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": f"v0={sig}"},
            raw_body=body,
        )
    )
    assert res_challenge.status_code == 200
    assert res_challenge.body == {"challenge": "xyz-999"}


def test_webhook_handler_defers_discord_slash_commands_within_3s():
    env = _make_handler()
    handler = env["handler"]
    scheduled = []

    interaction = {
        "id": "int-1",
        "type": 2,
        "application_id": "app-1",
        "token": "tok-abc",
        "guild_id": "555",
        "channel_id": "666",
        "member": {"user": {"id": "u1", "username": "Ada", "bot": False}},
        "data": {"name": "kreuu", "options": [{"name": "prompt", "value": "deep research"}]},
    }
    raw = json.dumps(interaction).encode("utf-8")
    res = run(
        handler.handle(
            "discord",
            headers={"X-Signature-Ed25519": "aa" * 64, "X-Signature-Timestamp": "1700000000"},
            raw_body=raw,
            schedule_background=scheduled.append,
        )
    )
    assert res.status_code == 200
    assert res.body == {"type": 5}
    assert len(scheduled) == 1

    # The scheduler receives a zero-argument async function (FastAPI's
    # BackgroundTasks.add_task contract); running it sends the followup reply.
    result = run(scheduled[0]())
    assert result.status == "replied"
    assert env["dc_http"].calls[0].url == "https://discord.com/api/v10/webhooks/app-1/tok-abc"


def test_slack_bolt_bridge_routes_bolt_events():
    env = _make_handler()
    bridge = SlackBoltBridge(adapter=env["slack"], router_service=env["router"])

    result = run(
        bridge.handle_bolt_event(
            body={"team_id": "T99", "event_id": "Ev99"},
            event={
                "type": "app_mention",
                "channel": "C77",
                "user": "U55",
                "text": "<@U_KREUU> hello via bolt",
                "ts": "1700000010.000100",
            },
        )
    )
    assert result is not None
    assert result.status == "replied"
    assert result.thread_id == "slack:T99-C77"
    assert env["sl_http"].calls[0].json["text"] == "Handled: hello via bolt"


def test_discord_bot_bridge_converts_discord_py_message():
    env = _make_handler()
    bridge = DiscordBotBridge(adapter=env["discord"], router_service=env["router"])

    fake_discord_msg = SimpleNamespace(
        id=12345,
        content="<@999000> hello from gateway",
        channel=SimpleNamespace(id=222),
        guild=SimpleNamespace(id=111),
        author=SimpleNamespace(id=777, name="express", display_name="Express", bot=False),
        mentions=[SimpleNamespace(id=999000)],
        reference=None,
        created_at=None,
    )
    result = run(bridge.handle_discord_message(fake_discord_msg))
    assert result is not None
    assert result.status == "replied"
    assert result.thread_id == "discord:111-222"
    assert env["dc_http"].calls[0].json["content"] == "Handled: hello from gateway"


def test_telegram_webhook_management_and_typing_action():
    env = _make_handler()
    tg = env["telegram"]

    run(tg.set_webhook("https://api.kreuu.dev/webhooks/telegram"))
    run(tg.send_typing_action("-100123"))
    run(tg.delete_webhook(drop_pending_updates=True))

    assert env["tg_http"].calls[0].url.endswith("/setWebhook")
    assert env["tg_http"].calls[0].json["secret_token"] == "tg-secret"
    assert env["tg_http"].calls[1].url.endswith("/sendChatAction")
    assert env["tg_http"].calls[1].json == {"chat_id": "-100123", "action": "typing"}
    assert env["tg_http"].calls[2].url.endswith("/deleteWebhook")
    assert env["tg_http"].calls[2].json == {"drop_pending_updates": True}
