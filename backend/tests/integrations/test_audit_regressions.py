"""Regression tests for defects found in the Express workstream audit.

Each test reproduces a confirmed bug and pins the fixed behaviour:
1. Discord slash commands are always deferred within Discord's 3-second window.
2. A message whose handling fails is retried on platform redelivery, not dropped.
3. A retried chunked delivery resumes instead of re-posting delivered chunks.
4. Slack `message` + `app_mention` copies of one post still produce a reply.
5. AI replies cannot mass-ping a Discord server or Slack channel.
6. Unexpected errors become a JSON 500, not an unhandled exception.
7. Discord Ed25519 verification works with the pinned integration dependencies.
"""

import asyncio
import json

import pytest

from app.core.ai.contracts import CoreRequest, CoreResponse
from app.core.langgraph.isolation import make_thread_id
from app.integrations import (
    DiscordAdapter,
    FakeHTTPClient,
    SlackAdapter,
    TelegramAdapter,
    WebhookHandler,
)
from app.integrations.slack.adapter import neutralise_broadcast_mentions
from app.integrations.webhook_handler import DISCORD_DEFERRED_FAILURE_TEXT
from app.services import (
    HTTPResponse,
    InMemoryConversationStore,
    MessageRouterService,
    RetryPolicy,
)

NO_WAIT = RetryPolicy(max_attempts=3, base_delay_seconds=0.0, jitter_ratio=0.0)
DISCORD_HEADERS = {"X-Signature-Ed25519": "aa" * 64, "X-Signature-Timestamp": "1700000000"}


def run(coro):
    return asyncio.run(coro)


class _StubCore:
    def __init__(self, reply: str = "ok", failures: int = 0, exc: Exception | None = None) -> None:
        self.reply = reply
        self.failures_left = failures
        self.exc = exc or ConnectionError("provider down")
        self.calls = 0

    async def handle(self, request: CoreRequest) -> CoreResponse:
        self.calls += 1
        if self.failures_left > 0:
            self.failures_left -= 1
            raise self.exc
        return CoreResponse(
            reply=self.reply,
            model="stub",
            thread_id=make_thread_id(request.platform, request.group_id),
        )


def _telegram(http=None):
    return TelegramAdapter(
        bot_token="tg",
        bot_username="kreuu_bot",
        webhook_secret="tg-secret",
        http_client=http or FakeHTTPClient(
            default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}})
        ),
    )


def _discord(http, *, bot_user_id="999"):
    return DiscordAdapter(
        bot_token="dc",
        bot_user_id=bot_user_id,
        public_key="00" * 32,
        application_id="app-1",
        signature_verifier=lambda *_: True,
        http_client=http,
    )


def _tg_update(message_id: int, text: str) -> dict:
    return {
        "update_id": message_id,
        "message": {
            "message_id": message_id,
            "chat": {"id": -1001, "type": "group"},
            "from": {"id": 9, "first_name": "Ada", "is_bot": False},
            "text": text,
        },
    }


def _interaction(text: str = "summarise") -> bytes:
    return json.dumps(
        {
            "id": "int-1",
            "type": 2,
            "application_id": "app-1",
            "token": "tok",
            "guild_id": "1",
            "channel_id": "2",
            "member": {"user": {"id": "u1", "username": "Ada"}},
            "data": {"name": "kreuu", "options": [{"name": "prompt", "value": text}]},
        }
    ).encode("utf-8")


# 1. Discord slash commands -------------------------------------------------


def test_discord_slash_command_is_deferred_by_default():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "x"}))
    handler = WebhookHandler(
        MessageRouterService(core=_StubCore(), adapters={"discord": _discord(http)})
    )
    jobs = []
    res = run(
        handler.handle(
            "discord", headers=DISCORD_HEADERS, raw_body=_interaction(), schedule_background=jobs.append
        )
    )
    assert res.status_code == 200
    assert res.body == {"type": 5}
    assert http.calls == []  # nothing posted before Discord has the acknowledgement

    result = run(jobs[0]())
    assert result.status == "replied"
    assert http.calls[0].url.endswith("/webhooks/app-1/tok")


def test_discord_deferred_failure_posts_apology_instead_of_hanging():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "x"}))
    core = _StubCore(failures=5, exc=ValueError("bad model output"))
    handler = WebhookHandler(
        MessageRouterService(core=core, adapters={"discord": _discord(http)}, core_retry_policy=NO_WAIT)
    )
    jobs = []
    run(handler.handle("discord", headers=DISCORD_HEADERS, raw_body=_interaction(), schedule_background=jobs.append))

    assert run(jobs[0]()) is None  # the background job never raises
    assert http.calls[-1].json["content"] == DISCORD_DEFERRED_FAILURE_TEXT


def test_discord_slash_command_without_text_is_acknowledged():
    http = FakeHTTPClient()
    handler = WebhookHandler(MessageRouterService(core=_StubCore(), adapters={"discord": _discord(http)}))
    body = json.loads(_interaction())
    body["data"] = {"name": ""}
    res = run(handler.handle("discord", headers=DISCORD_HEADERS, raw_body=json.dumps(body).encode()))
    assert res.status_code == 200
    assert res.body["type"] == 4


# 2. Failed messages are retried, not dropped -------------------------------


def test_failed_message_is_processed_again_on_platform_redelivery():
    store = InMemoryConversationStore()
    core = _StubCore(failures=3)
    tg = _telegram()
    router = MessageRouterService(
        core=core, adapters={"telegram": tg}, conversation_store=store, core_retry_policy=NO_WAIT
    )

    with pytest.raises(ConnectionError):
        run(router.route_message(tg.parse_webhook(_tg_update(1, "@kreuu_bot hi")).message))

    res = run(router.route_message(tg.parse_webhook(_tg_update(1, "@kreuu_bot hi")).message))
    assert res.status == "replied"
    # The trigger is stored once even though it was handled twice.
    texts = [m.text for m in run(store.get_all_messages("telegram", "-1001"))]
    assert texts == ["hi", "ok"]


def test_successful_message_is_still_deduplicated():
    tg = _telegram()
    router = MessageRouterService(core=_StubCore(), adapters={"telegram": tg})
    first = run(router.route_message(tg.parse_webhook(_tg_update(2, "@kreuu_bot hi")).message))
    again = run(router.route_message(tg.parse_webhook(_tg_update(2, "@kreuu_bot hi")).message))
    assert (first.status, again.status) == ("replied", "ignored_duplicate")


# 3. Chunked delivery resumes -----------------------------------------------


def test_retried_delivery_does_not_repost_delivered_chunks():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "later"}))
    http.responses = [HTTPResponse(200, {"id": "c1"}), HTTPResponse(503, {"message": "outage"})]
    reply = ("word " * 500).strip()  # ~2500 chars -> two Discord chunks
    router = MessageRouterService(
        core=_StubCore(reply=reply), adapters={"discord": _discord(http)}, delivery_retry_policy=NO_WAIT
    )
    msg = _discord(http).parse_webhook(
        {"id": "m1", "guild_id": "1", "channel_id": "2", "content": "<@999> hi", "author": {"id": "u", "username": "A"}}
    ).message

    res = run(router.route_message(msg))

    assert res.status == "replied"
    posted = [call.json["content"] for call in http.calls]
    assert len(http.calls) == 3  # chunk 1, chunk 2 (503), chunk 2 again
    assert posted[1] == posted[2] != posted[0]
    assert res.delivery.external_message_ids == ["c1", "later"]


# 4. Slack double events -----------------------------------------------------


def test_slack_mention_replies_even_without_bot_user_id_configured():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1"}))
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="", http_client=http)
    router = MessageRouterService(core=_StubCore(), adapters={"slack": slack})
    event = {"user": "U1", "text": "<@UBOT> summarise", "channel": "C1", "ts": "1700.1", "client_msg_id": "abc"}

    def envelope(event_type: str, **extra) -> dict:
        return {"type": "event_callback", "team_id": "T1", "event": {**event, "type": event_type, **extra}}

    first = run(router.route_message(slack.parse_webhook(envelope("message", channel_type="channel")).message))
    second = run(router.route_message(slack.parse_webhook(envelope("app_mention")).message))
    third = run(router.route_message(slack.parse_webhook(envelope("app_mention")).message))

    assert first.status == "ignored_not_triggered"
    assert second.status == "replied"
    assert third.status == "ignored_duplicate"  # only one reply per post


# 5. No mass pings -----------------------------------------------------------


def test_discord_replies_cannot_ping_everyone():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "x"}))
    router = MessageRouterService(core=_StubCore(reply="@everyone meeting now"), adapters={"discord": _discord(http)})
    msg = _discord(http).parse_webhook(
        {"id": "m9", "guild_id": "1", "channel_id": "2", "content": "<@999> hi", "author": {"id": "u", "username": "A"}}
    ).message
    run(router.route_message(msg))
    assert http.calls[-1].json["allowed_mentions"]["parse"] == []


def test_slack_replies_cannot_ping_channel():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1"}))
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="UBOT", http_client=http)
    router = MessageRouterService(core=_StubCore(reply="<!channel> and <!here> read this"), adapters={"slack": slack})
    inbound = slack.parse_webhook(
        {"type": "event_callback", "team_id": "T1",
         "event": {"type": "app_mention", "user": "U1", "text": "<@UBOT> hi", "channel": "C1", "ts": "1.1"}}
    ).message
    run(router.route_message(inbound))
    assert http.calls[-1].json["text"] == "@channel and @here read this"


def test_neutralise_broadcast_mentions_keeps_normal_text():
    assert neutralise_broadcast_mentions("<!subteam^S123|@devs> ping") == "@devs ping"
    assert neutralise_broadcast_mentions("see <https://x.io|docs> <@U1>") == "see <https://x.io|docs> <@U1>"


# 6. Unexpected errors -------------------------------------------------------


def test_unexpected_core_error_returns_json_500():
    tg = _telegram()
    handler = WebhookHandler(
        MessageRouterService(core=_StubCore(failures=1, exc=ValueError("bad output")), adapters={"telegram": tg}),
        process_in_background=False,
    )
    res = run(
        handler.handle(
            "telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
            raw_body=json.dumps(_tg_update(7, "@kreuu_bot hi")).encode(),
        )
    )
    assert res.status_code == 500
    assert res.body["error"] == "internal_error"


# 7. Discord signature verification with real dependencies -------------------


def test_discord_default_verifier_accepts_valid_and_rejects_forged_signatures():
    nacl_signing = pytest.importorskip("nacl.signing")
    from app.services.exceptions import WebhookVerificationError

    signing_key = nacl_signing.SigningKey.generate()
    adapter = DiscordAdapter(public_key=signing_key.verify_key.encode().hex())
    body, timestamp = b'{"type":1}', "1700000000"
    signature = signing_key.sign(timestamp.encode() + body).signature.hex()

    adapter.verify_webhook(
        headers={"X-Signature-Ed25519": signature, "X-Signature-Timestamp": timestamp}, raw_body=body
    )
    with pytest.raises(WebhookVerificationError):
        adapter.verify_webhook(
            headers={"X-Signature-Ed25519": signature, "X-Signature-Timestamp": timestamp},
            raw_body=b'{"type":2}',
        )
