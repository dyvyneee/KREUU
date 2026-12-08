"""End-to-end integration tests over real HTTP requests.

Each test posts a signed webhook to a FastAPI app that mounts
`create_webhook_router(WebhookHandler(...))`, exactly as the API gateway will,
and checks what KREUU sends back to the platform API. Signatures are real:
Telegram's secret-token header, Slack's v0 HMAC-SHA256, and Discord's Ed25519
(PyNaCl). Only the outbound platform HTTP calls and the AI model are faked.
"""

import asyncio
import hashlib
import hmac
import json
import time

import pytest

fastapi = pytest.importorskip("fastapi")
nacl_signing = pytest.importorskip("nacl.signing")
from fastapi.testclient import TestClient  # noqa: E402

from app.core.ai.contracts import CoreRequest, CoreResponse  # noqa: E402
from app.core.langgraph.isolation import make_thread_id  # noqa: E402
from app.integrations import DiscordAdapter, FakeHTTPClient, SlackAdapter, TelegramAdapter, WebhookHandler  # noqa: E402
from app.integrations.http_routes import create_webhook_router  # noqa: E402
from app.services import HTTPResponse, InMemoryConversationStore, MessageRouterService, RetryPolicy  # noqa: E402
from app.services.dispatch import FAILURE_REPLY_TEXT, TIMEOUT_REPLY_TEXT, JobRetryPolicy  # noqa: E402
from app.services.resilience import TimeoutConfig  # noqa: E402

TG_SECRET = "tg-secret"
SLACK_SECRET = "slack-signing-secret"
FAST = RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0)
FAST_JOBS = JobRetryPolicy(max_attempts=2, base_delay_seconds=0.0)


class Core:
    """Stand-in for KREUU Core: records requests, can fail or stall first."""

    def __init__(self, reply="Here is the summary.", *, failures=0, exc=None, delay=0.0):
        self.reply, self.failures, self.exc, self.delay = reply, failures, exc, delay
        self.requests: list[CoreRequest] = []

    async def handle(self, request: CoreRequest) -> CoreResponse:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.failures > 0:
            self.failures -= 1
            raise self.exc or ConnectionError("provider unavailable")
        return CoreResponse(reply=self.reply, model="stub", thread_id=make_thread_id(request.platform, request.group_id))


class Env:
    def __init__(self, core=None, *, store=None, timeouts=None, job_retry=FAST_JOBS, slack_http=None):
        self.core = core or Core()
        self.store = store or InMemoryConversationStore()
        self.tg_http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 77}}))
        self.slack_http = slack_http or FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "9.9"}))
        self.dc_http = FakeHTTPClient(default_response=HTTPResponse(200, {"id": "f1"}))
        self.discord_key = nacl_signing.SigningKey.generate()
        adapters = {
            "telegram": TelegramAdapter(bot_token="tg", bot_username="kreuu_bot", webhook_secret=TG_SECRET,
                                        http_client=self.tg_http),
            "slack": SlackAdapter(bot_token="xoxb", signing_secret=SLACK_SECRET, bot_user_id="UBOT",
                                  http_client=self.slack_http),
            "discord": DiscordAdapter(bot_token="dc", bot_user_id="999", application_id="app-1",
                                      public_key=self.discord_key.verify_key.encode().hex(), http_client=self.dc_http),
        }
        router = MessageRouterService(core=self.core, adapters=adapters, conversation_store=self.store,
                                      core_retry_policy=FAST, delivery_retry_policy=FAST,
                                      timeouts=timeouts or TimeoutConfig())
        app = fastapi.FastAPI()
        app.include_router(create_webhook_router(WebhookHandler(router, job_retry_policy=job_retry)))
        self.client = TestClient(app)

    # --- signed requests ---------------------------------------------------

    def telegram(self, update, secret=TG_SECRET):
        return self.client.post("/webhooks/telegram", content=json.dumps(update),
                                headers={"X-Telegram-Bot-Api-Secret-Token": secret, "Content-Type": "application/json"})

    def slack(self, body, *, timestamp=None, secret=SLACK_SECRET, extra_headers=None):
        raw = json.dumps(body).encode()
        ts = str(int(time.time()) if timestamp is None else timestamp)
        sig = "v0=" + hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + raw, hashlib.sha256).hexdigest()
        headers = {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig, "Content-Type": "application/json"}
        return self.client.post("/webhooks/slack", content=raw, headers={**headers, **(extra_headers or {})})

    def discord(self, body, *, key=None):
        raw = json.dumps(body).encode()
        ts = str(int(time.time()))
        sig = (key or self.discord_key).sign(ts.encode() + raw).signature.hex()
        return self.client.post("/webhooks/discord", content=raw, headers={
            "X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts, "Content-Type": "application/json"})


def tg_update(message_id, text, chat_id=-1001):
    return {"update_id": message_id, "message": {
        "message_id": message_id, "date": 1700000000, "chat": {"id": chat_id, "type": "supergroup"},
        "from": {"id": 42, "first_name": "Ada", "is_bot": False}, "text": text}}


def slack_event(text, ts="1700000000.000100", event_type="app_mention"):
    return {"type": "event_callback", "team_id": "T1", "event_id": f"Ev{ts}",
            "event": {"type": event_type, "user": "U1", "text": text, "channel": "C1", "ts": ts}}


def discord_command(prompt="summarise the week"):
    return {"id": "int-1", "type": 2, "application_id": "app-1", "token": "itok", "guild_id": "10", "channel_id": "20",
            "member": {"user": {"id": "u1", "username": "ada"}},
            "data": {"name": "kreuu", "options": [{"name": "prompt", "value": prompt}]}}


# --- Telegram --------------------------------------------------------------------


def test_telegram_mention_is_acknowledged_and_answered():
    env = Env()
    env.telegram(tg_update(1, "We ship the beta on Friday"))
    res = env.telegram(tg_update(2, "@kreuu_bot summarise"))

    assert res.status_code == 200 and res.json()["status"] == "accepted"
    sent = env.tg_http.calls[-1]
    assert sent.url == "https://api.telegram.org/bottg/sendMessage"
    assert sent.json["chat_id"] == "-1001" and sent.json["text"] == "Here is the summary."
    assert [m.text for m in env.core.requests[0].recent_messages] == ["We ship the beta on Friday"]


def test_telegram_rejects_wrong_secret():
    env = Env()
    assert env.telegram(tg_update(1, "@kreuu_bot hi"), secret="nope").status_code == 401
    assert env.core.requests == [] and env.tg_http.calls == []


# --- Slack -------------------------------------------------------------------------


def test_slack_url_verification_handshake():
    res = Env().slack({"type": "url_verification", "challenge": "abc123"})
    assert res.status_code == 200 and res.json() == {"challenge": "abc123"}


def test_slack_mention_replies_in_thread():
    env = Env()
    res = env.slack(slack_event("<@UBOT> what did we decide?"))
    assert res.status_code == 200 and res.json()["status"] == "accepted"
    sent = env.slack_http.calls[-1]
    assert sent.url == "https://slack.com/api/chat.postMessage"
    assert sent.json == {"channel": "C1", "text": "Here is the summary.", "thread_ts": "1700000000.000100"}
    assert sent.headers["Authorization"] == "Bearer xoxb"
    assert env.core.requests[0].message.text == "what did we decide?"


@pytest.mark.parametrize("problem", ["bad_secret", "stale_timestamp"])
def test_slack_rejects_forged_or_replayed_requests(problem):
    env = Env()
    kwargs = {"secret": "wrong"} if problem == "bad_secret" else {"timestamp": int(time.time()) - 3600}
    assert env.slack(slack_event("<@UBOT> hi"), **kwargs).status_code == 401
    assert env.core.requests == []


def test_slack_retry_delivery_does_not_reply_twice():
    env = Env()
    env.slack(slack_event("<@UBOT> hi"))
    retry = env.slack(slack_event("<@UBOT> hi"), extra_headers={"X-Slack-Retry-Num": "1", "X-Slack-Retry-Reason": "http_timeout"})
    assert retry.status_code == 200
    assert len(env.core.requests) == 1 and len(env.slack_http.calls) == 1


def test_slack_rate_limit_is_waited_out_then_delivered():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "9.9"}))
    http.responses = [HTTPResponse(200, {"ok": False, "error": "ratelimited"}, headers={"Retry-After": "0"})]
    env = Env(slack_http=http)
    env.slack(slack_event("<@UBOT> hi"))
    assert len(http.calls) == 2 and http.calls[0].json == http.calls[1].json
    assert len(env.core.requests) == 1  # delivery retried without regenerating the reply


# --- Discord -----------------------------------------------------------------------


def test_discord_ping_is_answered():
    res = Env().discord({"id": "p", "type": 1, "application_id": "app-1", "token": "t"})
    assert res.status_code == 200 and res.json() == {"type": 1}


def test_discord_slash_command_is_deferred_then_followed_up():
    env = Env()
    res = env.discord(discord_command())
    assert res.status_code == 200 and res.json() == {"type": 5}
    sent = env.dc_http.calls[-1]
    assert sent.url == "https://discord.com/api/v10/webhooks/app-1/itok"
    assert sent.json["content"] == "Here is the summary."
    assert sent.json["allowed_mentions"]["parse"] == []


def test_discord_rejects_signature_from_another_key():
    env = Env()
    assert env.discord(discord_command(), key=nacl_signing.SigningKey.generate()).status_code == 401
    assert env.core.requests == []


# --- Retries, timeouts and isolation across the whole pipeline ----------------------


def test_provider_outage_is_retried_as_a_job_and_succeeds():
    # 2 router attempts fail, the job is re-run, the 3rd call succeeds.
    env = Env(Core(failures=2))
    env.telegram(tg_update(1, "@kreuu_bot hi"))
    assert len(env.core.requests) == 3
    assert [c.json["text"] for c in env.tg_http.calls] == ["Here is the summary."]


def test_persistent_outage_ends_with_an_apology():
    env = Env(Core(failures=10))
    env.telegram(tg_update(1, "@kreuu_bot hi"))
    assert len(env.core.requests) == 4  # 2 router attempts x 2 job attempts
    assert [c.json["text"] for c in env.tg_http.calls] == [FAILURE_REPLY_TEXT]


def test_slow_ai_hits_timeout_and_user_is_told():
    env = Env(Core(delay=1.0), timeouts=TimeoutConfig(ai_core_seconds=0.05, reply_deadline_seconds=0.2),
              job_retry=JobRetryPolicy(max_attempts=1))
    started = time.monotonic()
    env.telegram(tg_update(1, "@kreuu_bot hi"))
    assert time.monotonic() - started < 1.0  # stopped by the timeouts, not the slow model
    assert [c.json["text"] for c in env.tg_http.calls] == [TIMEOUT_REPLY_TEXT]


def test_non_retryable_ai_error_is_not_retried():
    env = Env(Core(failures=1, exc=ValueError("malformed model output")))
    env.telegram(tg_update(1, "@kreuu_bot hi"))
    assert len(env.core.requests) == 1
    assert [c.json["text"] for c in env.tg_http.calls] == [FAILURE_REPLY_TEXT]


def test_groups_and_platforms_stay_isolated_end_to_end():
    env = Env()
    env.telegram(tg_update(1, "Telegram-only secret: PINEAPPLE", chat_id=-1001))
    env.telegram(tg_update(2, "Other group note", chat_id=-2002))
    env.slack(slack_event("Slack note about budget", ts="1.1", event_type="message"))
    env.telegram(tg_update(3, "@kreuu_bot anything secret?", chat_id=-2002))
    env.slack(slack_event("<@UBOT> what about the secret?", ts="1.2"))

    tg_context = [m.text for m in env.core.requests[0].recent_messages]
    slack_context = [m.text for m in env.core.requests[1].recent_messages]
    assert tg_context == ["Other group note"]
    assert slack_context == ["Slack note about budget"]


def test_full_pipeline_on_redis_store():
    fakeredis = pytest.importorskip("fakeredis")
    pytest.importorskip("lupa")
    from app.services.redis_conversation_store import RedisConversationStore

    env = Env(store=RedisConversationStore(fakeredis.FakeAsyncRedis(decode_responses=True)))
    env.telegram(tg_update(1, "Launch is on 12 December"))
    env.telegram(tg_update(2, "@kreuu_bot when is launch?"))
    env.telegram(tg_update(2, "@kreuu_bot when is launch?"))  # redelivery

    assert [m.text for m in env.core.requests[0].recent_messages] == ["Launch is on 12 December"]
    assert len(env.core.requests) == 1 and len(env.tg_http.calls) == 1
