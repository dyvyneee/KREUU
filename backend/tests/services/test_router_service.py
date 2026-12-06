"""End-to-end integration tests for MessageRouterService across Telegram, Slack, and Discord.

Wires all three KREUU Connect adapters into MessageRouterService and JPCE's real
KreuuCore(FakeProvider()), verifying normalisation, context recording, dedupe,
permissions, cross-group/cross-platform isolation, retries, and timeouts.
"""

import asyncio
import hashlib
import hmac
import json

import pytest

from app.core.ai.router import FakeProvider
from app.core.langgraph.engine import KreuuCore
from app.integrations import (
    AdapterRegistry,
    DiscordAdapter,
    FakeHTTPClient,
    SlackAdapter,
    TelegramAdapter,
)
from app.services import (
    GroupPermissionService,
    HTTPResponse,
    InMemoryConversationStore,
    MessageRouterService,
    RetryPolicy,
    TimeoutConfig,
    UpstreamTimeoutError,
)


def run(coro):
    return asyncio.run(coro)


def _slack_headers(secret: str, timestamp: int, raw_body: bytes) -> dict[str, str]:
    sig = hmac.new(
        secret.encode("utf-8"),
        f"v0:{timestamp}:".encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "X-Slack-Request-Timestamp": str(timestamp),
        "X-Slack-Signature": f"v0={sig}",
    }


def _make_stack(*, reply_text: str = "KREUU reporting in!", default_enabled: bool = True):
    provider = FakeProvider(reply_text=reply_text)
    core = KreuuCore(provider)

    tg_http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 9001}}))
    sl_http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1700000099.000100"}))
    dc_http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "777777"}))

    telegram = TelegramAdapter(
        bot_token="tg-token",
        bot_username="kreuu_bot",
        webhook_secret="tg-secret",
        http_client=tg_http,
    )
    slack = SlackAdapter(
        bot_token="xoxb-test",
        signing_secret="slack-secret",
        bot_user_id="U_KREUU",
        clock=lambda: 1700000100.0,
        http_client=sl_http,
    )
    discord = DiscordAdapter(
        bot_token="dc-token",
        bot_user_id="999000",
        public_key="00" * 32,
        application_id="123456",
        signature_verifier=lambda _pub, _sig, _msg: True,
        http_client=dc_http,
    )

    registry = AdapterRegistry(telegram, slack, discord)
    store = InMemoryConversationStore()
    permissions = GroupPermissionService(default_enabled=default_enabled)

    router = MessageRouterService(
        core=core,
        adapters=registry.as_mapping(),
        conversation_store=store,
        permission_service=permissions,
        core_retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0),
        delivery_retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.0, jitter_ratio=0.0),
    )
    return {
        "provider": provider,
        "core": core,
        "router": router,
        "store": store,
        "permissions": permissions,
        "tg_http": tg_http,
        "sl_http": sl_http,
        "dc_http": dc_http,
    }


def test_telegram_context_and_mention_end_to_end():
    env = _make_stack(reply_text="Postgres 17 is agreed!")
    router = env["router"]

    # 1. Ordinary group message (no mention) -> stored as context, no reply sent.
    msg1 = {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "date": 1700000000,
            "chat": {"id": -1001234567890, "type": "supergroup"},
            "from": {"id": 42, "first_name": "Tunde", "is_bot": False},
            "text": "Let us stick with PostgreSQL 17 for KREUU.",
        },
    }
    res1 = run(
        router.handle_webhook(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
            raw_body=b"{}",
            payload=msg1,
        )
    )
    assert res1.status == "ignored_not_triggered"
    assert len(env["tg_http"].calls) == 0

    # 2. Mention triggers KreuuCore with the earlier message as context.
    msg2 = {
        "update_id": 2,
        "message": {
            "message_id": 11,
            "date": 1700000005,
            "chat": {"id": -1001234567890, "type": "supergroup"},
            "from": {"id": 43, "first_name": "Ada", "is_bot": False},
            "text": "@kreuu_bot summarise our DB choice",
        },
    }
    res2 = run(
        router.handle_webhook(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
            raw_body=b"{}",
            payload=msg2,
        )
    )
    assert res2.status == "replied"
    assert res2.thread_id == "telegram:-1001234567890"
    assert res2.reply == "Postgres 17 is agreed!"
    assert len(env["tg_http"].calls) == 1
    assert env["tg_http"].calls[0].json["chat_id"] == "-1001234567890"
    assert env["tg_http"].calls[0].json["reply_to_message_id"] == 11

    prompt = env["provider"].prompts[-1]
    assert "[Tunde]: Let us stick with PostgreSQL 17 for KREUU." in prompt
    assert "[Ada]: summarise our DB choice" in prompt


def test_duplicate_webhook_delivery_is_ignored():
    env = _make_stack()
    router = env["router"]

    payload = {
        "t": "MESSAGE_CREATE",
        "d": {
            "id": "msg-555",
            "guild_id": "111",
            "channel_id": "222",
            "content": "<@999000> hello team",
            "author": {"id": "u1", "username": "Express", "bot": False},
        },
    }

    first = run(
        router.handle_webhook(
            "discord",
            headers={"X-Signature-Ed25519": "aa" * 64, "X-Signature-Timestamp": "1700000000"},
            raw_body=b"{}",
            payload=payload,
        )
    )
    second = run(
        router.handle_webhook(
            "discord",
            headers={"X-Signature-Ed25519": "aa" * 64, "X-Signature-Timestamp": "1700000000"},
            raw_body=b"{}",
            payload=payload,
        )
    )

    assert first.status == "replied"
    assert second.status == "ignored_duplicate"
    assert len(env["dc_http"].calls) == 1


def test_permission_denied_blocks_ai_and_delivery():
    env = _make_stack(default_enabled=False)
    router = env["router"]

    payload = {
        "type": "event_callback",
        "team_id": "T123",
        "event": {
            "type": "app_mention",
            "channel": "C456",
            "user": "U789",
            "text": "<@U_KREUU> status?",
            "ts": "1700000010.000100",
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    headers = _slack_headers("slack-secret", 1700000090, raw)

    res = run(router.handle_webhook("slack", headers=headers, raw_body=raw, payload=payload))
    assert res.status == "denied_permission"
    assert len(env["provider"].prompts) == 0
    assert len(env["sl_http"].calls) == 0


def test_cross_platform_and_cross_group_isolation_end_to_end():
    env = _make_stack()
    router = env["router"]

    # Group A on Telegram shares a secret
    tg_payload = {
        "update_id": 100,
        "message": {
            "message_id": 100,
            "chat": {"id": -100777, "type": "supergroup"},
            "from": {"id": 1, "first_name": "Tee", "is_bot": False},
            "text": "@kreuu_bot Remember launch codename ORION",
        },
    }
    run(
        router.handle_webhook(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
            raw_body=b"{}",
            payload=tg_payload,
        )
    )

    # Group B on Slack asks about codenames -> must NEVER see ORION
    sl_payload = {
        "type": "event_callback",
        "team_id": "T1",
        "event": {
            "type": "app_mention",
            "channel": "C1",
            "user": "U2",
            "text": "<@U_KREUU> What is the launch codename?",
            "ts": "1700000020.000100",
        },
    }
    raw = json.dumps(sl_payload).encode("utf-8")
    res = run(
        router.handle_webhook(
            "slack",
            headers=_slack_headers("slack-secret", 1700000095, raw),
            raw_body=raw,
            payload=sl_payload,
        )
    )
    assert res.status == "replied"
    assert res.thread_id == "slack:T1-C1"
    assert "ORION" not in env["provider"].prompts[-1]


def test_delivery_retries_on_http_429_and_succeeds():
    env = _make_stack()
    router = env["router"]
    env["dc_http"].responses = [
        HTTPResponse(429, {"retry_after": 0.0}, headers={"Retry-After": "0"}),
        HTTPResponse(503, {"message": "temporary outage"}),
        HTTPResponse(200, {"id": "888888"}),
    ]

    payload = {
        "t": "MESSAGE_CREATE",
        "d": {
            "id": "msg-retry",
            "guild_id": "111",
            "channel_id": "222",
            "content": "<@999000> test retries",
            "author": {"id": "u1", "username": "Ada", "bot": False},
        },
    }

    res = run(
        router.handle_webhook(
            "discord",
            headers={"X-Signature-Ed25519": "aa" * 64, "X-Signature-Timestamp": "1700000000"},
            raw_body=b"{}",
            payload=payload,
        )
    )
    assert res.status == "replied"
    assert len(env["dc_http"].calls) == 3
    assert res.delivery is not None
    assert res.delivery.external_message_ids == ["888888"]


def test_core_timeout_raises_upstream_timeout():
    class SlowCore:
        async def handle(self, request):
            await asyncio.sleep(0.5)
            raise AssertionError("should have timed out")

    tg_http = FakeHTTPClient()
    telegram = TelegramAdapter(
        bot_token="tg-token",
        webhook_secret="tg-secret",
        http_client=tg_http,
    )
    router = MessageRouterService(
        core=SlowCore(),
        adapters={"telegram": telegram},
        core_retry_policy=RetryPolicy(max_attempts=1, base_delay_seconds=0.0, jitter_ratio=0.0),
        timeouts=TimeoutConfig(ai_core_seconds=0.02, adapter_delivery_seconds=1.0),
    )

    payload = {
        "update_id": 1,
        "message": {
            "message_id": 1,
            "chat": {"id": -1001, "type": "group"},
            "from": {"id": 9, "first_name": "Ada", "is_bot": False},
            "text": "@kreuu_bot hi",
        },
    }

    with pytest.raises(UpstreamTimeoutError):
        run(
            router.handle_webhook(
                "telegram",
                headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
                raw_body=b"{}",
                payload=payload,
            )
        )
