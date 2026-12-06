"""Tests for KREUU Connect background processing, shared history, edits/deletes,
action permissions and platform trigger/markup handling."""

import asyncio
import json

import pytest

from app.core.ai.contracts import ChatMessage, CoreRequest, CoreResponse
from app.core.langgraph.isolation import make_thread_id
from app.integrations import DiscordAdapter, FakeHTTPClient, SlackAdapter, TelegramAdapter, WebhookHandler
from app.integrations.slack.adapter import clean_slack_markup
from app.services import HTTPResponse, InMemoryConversationStore, MessageRouterService, RetryPolicy
from app.services.actions import classify_action
from app.services.conversation_service import GroupPermissionService
from app.services.dispatch import CeleryDispatcher, InProcessDispatcher, ROUTE_TASK_NAME
from app.services.router_service import HELP_TEXT

NO_WAIT = RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0)
TG_HEADERS = {"X-Telegram-Bot-Api-Secret-Token": "tg-secret"}


def run(coro):
    return asyncio.run(coro)


class _Core:
    def __init__(self, reply: str = "ok") -> None:
        self.reply = reply
        self.requests: list[CoreRequest] = []
        self.gate: asyncio.Event | None = None
        self.started: asyncio.Event | None = None

    async def handle(self, request: CoreRequest) -> CoreResponse:
        self.requests.append(request)
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        return CoreResponse(reply=self.reply, model="stub", thread_id=make_thread_id(request.platform, request.group_id))


def _tg(http=None):
    return TelegramAdapter(
        bot_token="tg", bot_username="kreuu_bot", webhook_secret="tg-secret",
        http_client=http or FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}})),
    )


def _tg_update(message_id: int, text: str, *, edited: bool = False) -> dict:
    body = {
        "message_id": message_id,
        "chat": {"id": -1001, "type": "group"},
        "from": {"id": 9, "first_name": "Ada", "is_bot": False},
        "text": text,
    }
    return {"update_id": message_id, ("edited_message" if edited else "message"): body}


def _route_tg(router, tg, message_id, text, **kw):
    return run(router.route_message(tg.parse_webhook(_tg_update(message_id, text, **kw)).message))


# --- Locking: AI calls don't block context recording ---------------------------


def test_messages_are_recorded_while_ai_reply_is_in_progress():
    async def scenario():
        store = InMemoryConversationStore()
        core = _Core()
        core.gate, core.started = asyncio.Event(), asyncio.Event()
        tg = _tg()
        router = MessageRouterService(core=core, adapters={"telegram": tg}, conversation_store=store)

        reply_task = asyncio.create_task(router.route_message(tg.parse_webhook(_tg_update(1, "@kreuu_bot hi")).message))
        await core.started.wait()
        # The AI call is still running; a plain message must not wait for it.
        plain = await asyncio.wait_for(
            router.route_message(tg.parse_webhook(_tg_update(2, "meanwhile")).message), timeout=1
        )
        assert plain.status == "ignored_not_triggered"
        core.gate.set()
        assert (await reply_task).status == "replied"
        return [m.text for m in await store.get_all_messages("telegram", "-1001")]

    assert run(scenario()) == ["hi", "meanwhile", "ok"]


def test_replies_in_one_group_are_serialised():
    async def scenario():
        core = _Core()
        core.gate, core.started = asyncio.Event(), asyncio.Event()
        tg = _tg()
        router = MessageRouterService(core=core, adapters={"telegram": tg})
        first = asyncio.create_task(router.route_message(tg.parse_webhook(_tg_update(1, "@kreuu_bot a")).message))
        await core.started.wait()
        second = asyncio.create_task(router.route_message(tg.parse_webhook(_tg_update(2, "@kreuu_bot b")).message))
        await asyncio.sleep(0.05)
        assert len(core.requests) == 1  # second reply waits for the reply lock
        core.gate.set()
        await asyncio.gather(first, second)
        return len(core.requests)

    assert run(scenario()) == 2


# --- Edits and deletes ----------------------------------------------------------


def test_telegram_edit_updates_history_without_new_reply():
    store = InMemoryConversationStore()
    core = _Core()
    tg = _tg()
    router = MessageRouterService(core=core, adapters={"telegram": tg}, conversation_store=store)
    _route_tg(router, tg, 1, "deadline is Friday")
    res = _route_tg(router, tg, 1, "deadline is Monday", edited=True)
    assert res.status == "updated"
    assert [m.text for m in run(store.get_all_messages("telegram", "-1001"))] == ["deadline is Monday"]
    edited_mention = _route_tg(router, tg, 1, "@kreuu_bot deadline?", edited=True)
    assert edited_mention.status == "updated" and core.requests == []


def test_slack_edit_and_delete_reach_history():
    store = InMemoryConversationStore()
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="UBOT", http_client=FakeHTTPClient())
    router = MessageRouterService(core=_Core(), adapters={"slack": slack}, conversation_store=store)

    def send(event):
        return run(router.route_message(slack.parse_webhook({"type": "event_callback", "team_id": "T1", "event": event}).message))

    send({"type": "message", "user": "U1", "text": "budget is 5k", "channel": "C1", "ts": "1.1", "client_msg_id": "c-1"})
    assert send({"type": "message", "subtype": "message_changed", "channel": "C1",
                 "message": {"user": "U1", "text": "budget is 7k", "ts": "1.1"}}).status == "updated"
    assert [m.text for m in run(store.get_all_messages("slack", "T1-C1"))] == ["budget is 7k"]
    assert send({"type": "message", "subtype": "message_deleted", "channel": "C1", "deleted_ts": "1.1"}).status == "deleted"
    assert run(store.get_all_messages("slack", "T1-C1")) == []
    assert send({"type": "message", "subtype": "message_deleted", "channel": "C1", "deleted_ts": "9.9"}).status == "ignored_unknown_message"


def test_discord_gateway_update_and_delete():
    store = InMemoryConversationStore()
    dc = DiscordAdapter(bot_token="d", bot_user_id="999", public_key="00" * 32, application_id="a",
                        signature_verifier=lambda *_: True, http_client=FakeHTTPClient())
    router = MessageRouterService(core=_Core(), adapters={"discord": dc}, conversation_store=store)
    create = {"id": "m1", "guild_id": "1", "channel_id": "2", "content": "ship on 5th", "author": {"id": "u", "username": "A"}}
    run(router.route_message(dc.parse_webhook(create).message))
    upd = dc.parse_webhook({"t": "MESSAGE_UPDATE", "d": {**create, "content": "ship on 9th"}}).message
    assert run(router.route_message(upd)).status == "updated"
    assert [m.text for m in run(store.get_all_messages("discord", "1-2"))] == ["ship on 9th"]
    dele = dc.parse_webhook({"t": "MESSAGE_DELETE", "d": {"id": "m1", "guild_id": "1", "channel_id": "2"}}).message
    assert run(router.route_message(dele)).status == "deleted"
    assert run(store.get_all_messages("discord", "1-2")) == []


# --- Actions and permissions -------------------------------------------------------


@pytest.mark.parametrize(
    "text,action",
    [
        ("summarise today", "summarise"),
        ("give me a tl;dr", "summarise"),
        ("list the action items", "extract_actions"),
        ("brainstorm launch names", "brainstorm"),
        ("research competitor pricing", "research"),
        ("hello there", "chat"),
    ],
)
def test_classify_action(text, action):
    assert classify_action(text) == action


def test_disallowed_action_is_denied_before_calling_ai():
    perms = GroupPermissionService()
    perms.set_allowed_actions("telegram", "-1001", {"chat"})
    core = _Core()
    tg = _tg()
    router = MessageRouterService(core=core, adapters={"telegram": tg}, permission_service=perms)
    assert _route_tg(router, tg, 1, "@kreuu_bot summarise this").status == "denied_action"
    assert _route_tg(router, tg, 2, "@kreuu_bot hello").status == "replied"
    assert len(core.requests) == 1


def test_admins_recorded_in_conversation_manager_count_for_permissions():
    store = InMemoryConversationStore()
    run(store.add_member("slack", "T1-C1", "u_admin", is_admin=True))
    perms = GroupPermissionService(group_registry=store)
    assert run(perms.can_perform_action("slack", "T1-C1", "u_admin", "admin")) is True
    assert run(perms.can_perform_action("slack", "T1-C1", "u_other", "admin")) is False


def test_bare_mention_gets_help_without_ai_call():
    core = _Core()
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
    tg = _tg(http)
    router = MessageRouterService(core=core, adapters={"telegram": tg})
    res = _route_tg(router, tg, 1, "@kreuu_bot")
    assert res.status == "replied" and res.reply == HELP_TEXT
    assert core.requests == []
    assert http.calls[-1].json["text"] == HELP_TEXT


# --- Triggers and Slack markup -------------------------------------------------------


def test_kreuu_handle_must_match_whole_word():
    tg = _tg()
    assert tg.parse_webhook(_tg_update(1, "ping @kreuu_fans please")).message.is_mention is False
    assert tg.parse_webhook(_tg_update(2, "mail me@kreuu.io")).message.is_mention is False
    assert tg.parse_webhook(_tg_update(3, "@KREUU summarise")).message.is_mention is True
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="UBOT")
    ev = {"type": "event_callback", "team_id": "T1",
          "event": {"type": "message", "user": "U1", "text": "join @kreuu_team", "channel": "C1", "ts": "1.1"}}
    assert slack.parse_webhook(ev).message.is_mention is False


def test_clean_slack_markup():
    assert clean_slack_markup("see <https://x.io|docs>, <#C1|general> &amp; <!here> <mailto:a@b.c|a@b.c>") == (
        "see docs (https://x.io), #general & @here a@b.c"
    )


def test_slack_enrich_resolves_display_names():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1"}))
    http.get_responses = [
        HTTPResponse(200, {"ok": True, "user": {"name": "ada", "profile": {"display_name": "Ada L"}}}),
        HTTPResponse(200, {"ok": True, "user": {"name": "tee", "profile": {"display_name": ""}, "real_name": "Tee O"}}),
    ]
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="UBOT", http_client=http)
    store = InMemoryConversationStore()
    router = MessageRouterService(core=_Core(), adapters={"slack": slack}, conversation_store=store)
    ev = {"type": "event_callback", "team_id": "T1",
          "event": {"type": "message", "user": "U1", "text": "ask <@U2> about it", "channel": "C1", "ts": "1.1"}}
    inbound = slack.parse_webhook(ev).message
    run(router.route_message(inbound))
    stored = run(store.get_all_messages("slack", "T1-C1"))[0]
    names = {"U1": "Ada L", "U2": "Tee O"} if http.get_calls[0].json["user"] == "U1" else {"U2": "Ada L", "U1": "Tee O"}
    assert stored.sender_name == names["U1"]
    assert stored.text == f"ask @{names['U2']} about it"


def test_slack_enrich_failure_keeps_message():
    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "ts": "1"}))
    http.get_responses = [ConnectionError("slack down")]
    slack = SlackAdapter(bot_token="x", signing_secret="s", bot_user_id="UBOT", http_client=http)
    store = InMemoryConversationStore()
    router = MessageRouterService(core=_Core(), adapters={"slack": slack}, conversation_store=store)
    ev = {"type": "event_callback", "team_id": "T1",
          "event": {"type": "message", "user": "U1", "text": "hello", "channel": "C1", "ts": "1.1"}}
    assert run(router.route_message(slack.parse_webhook(ev).message)).status == "ignored_not_triggered"
    assert run(store.get_all_messages("slack", "T1-C1"))[0].sender_name == "U1"


# --- Background dispatch -------------------------------------------------------------


def test_webhook_is_acknowledged_before_reply_and_processed_in_background():
    async def scenario():
        http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
        handler = WebhookHandler(MessageRouterService(core=_Core(), adapters={"telegram": _tg(http)}))
        res = await handler.handle("telegram", headers=TG_HEADERS,
                                   raw_body=json.dumps(_tg_update(1, "@kreuu_bot hi")).encode())
        assert res.status_code == 200 and res.body["status"] == "accepted"
        await handler.drain_background()
        return http.calls

    calls = run(scenario())
    assert calls and calls[-1].json["text"] == "ok"


def test_background_failure_posts_apology():
    class _Broken:
        async def handle(self, request):
            raise ValueError("boom")

    async def scenario():
        http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
        router = MessageRouterService(core=_Broken(), adapters={"telegram": _tg(http)}, core_retry_policy=NO_WAIT)
        jobs = []
        handler = WebhookHandler(router)
        await handler.handle("telegram", headers=TG_HEADERS,
                             raw_body=json.dumps(_tg_update(1, "@kreuu_bot hi")).encode(),
                             schedule_background=jobs.append)
        assert await jobs[0]() is None
        return http.calls

    assert "couldn't finish" in run(scenario())[-1].json["text"]


def test_ignored_events_return_200_without_dispatch():
    class _Recorder:
        def __init__(self):
            self.sent = []

        async def dispatch(self, message):
            self.sent.append(message)

    rec = _Recorder()
    handler = WebhookHandler(MessageRouterService(core=_Core(), adapters={"telegram": _tg()}), dispatcher=rec)
    res = run(handler.handle("telegram", headers=TG_HEADERS, raw_body=json.dumps({"update_id": 5}).encode()))
    assert res.status_code == 200 and res.body["status"] == "ignored" and rec.sent == []


def test_dispatch_failure_returns_503_so_platform_retries():
    class _Down:
        async def dispatch(self, message):
            raise ConnectionError("broker unreachable")

    handler = WebhookHandler(MessageRouterService(core=_Core(), adapters={"telegram": _tg()}), dispatcher=_Down())
    res = run(handler.handle("telegram", headers=TG_HEADERS, raw_body=json.dumps(_tg_update(1, "hi")).encode()))
    assert res.status_code == 503


def test_celery_dispatcher_queues_serialised_message():
    class _FakeCelery:
        def __init__(self):
            self.sent = []

        def send_task(self, name, args):
            self.sent.append((name, args))

    app = _FakeCelery()
    inbound = _tg().parse_webhook(_tg_update(1, "@kreuu_bot hi")).message
    run(CeleryDispatcher(app).dispatch(inbound))
    name, args = app.sent[0]
    assert name == ROUTE_TASK_NAME and args[0]["message_id"] == "1" and args[0]["is_mention"] is True


def test_celery_task_routes_message_with_router_factory(monkeypatch):
    pytest.importorskip("celery")
    from app.services import messaging_tasks

    http = FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
    tg = _tg(http)
    monkeypatch.setattr(messaging_tasks, "router_factory", lambda: MessageRouterService(core=_Core(), adapters={"telegram": tg}))
    payload = tg.parse_webhook(_tg_update(1, "@kreuu_bot hi")).message.model_dump(mode="json")
    result = messaging_tasks.route_inbound_message.run(payload)
    assert result["status"] == "replied" and http.calls[-1].json["text"] == "ok"


# --- Redis-backed store -------------------------------------------------------------


@pytest.fixture
def redis_store():
    fakeredis = pytest.importorskip("fakeredis")
    pytest.importorskip("lupa")  # Redis locks use Lua scripts
    from app.services.redis_conversation_store import RedisConversationStore

    def make(**kw):
        return RedisConversationStore(fakeredis.FakeAsyncRedis(decode_responses=True), **kw)

    return make


def test_redis_store_dedupe_history_edit_delete_and_trim(redis_store):
    async def scenario():
        store = redis_store(max_messages_per_group=3)
        assert await store.mark_processed_if_new("slack", "T1-C1", "m1") is True
        assert await store.mark_processed_if_new("slack", "T1-C1", "m1") is False
        await store.forget_processed("slack", "T1-C1", "m1")
        assert await store.mark_processed_if_new("slack", "T1-C1", "m1") is True

        for i in range(4):
            msg = ChatMessage(sender_id="u", sender_name="U", text=f"t{i}")
            await store.append_message("slack", "T1-C1", msg, message_id=f"m{i}")
        await store.append_message("slack", "T1-C1", ChatMessage(sender_id="u", sender_name="U", text="dup"), message_id="m3")
        assert [m.text for m in await store.get_all_messages("slack", "T1-C1")] == ["t1", "t2", "t3"]

        assert await store.edit_message("slack", "T1-C1", "m2", "edited") is True
        assert await store.delete_message("slack", "T1-C1", "m1") is True
        assert await store.edit_message("slack", "T1-C1", "m1", "x") is False
        assert [m.text for m in await store.get_recent_messages("slack", "T1-C1", limit=5)] == ["edited", "t3"]
        # Groups stay isolated.
        assert await store.get_all_messages("slack", "T1-C2") == []

        assert await store.consume_untriggered("slack", "T1-C1", "m9") is False
        await store.remember_untriggered("slack", "T1-C1", "m9")
        assert await store.consume_untriggered("slack", "T1-C1", "m9") is True

    run(scenario())


def test_router_end_to_end_on_redis_store(redis_store):
    async def scenario():
        store = redis_store()
        tg = _tg()
        core = _Core()
        router = MessageRouterService(core=core, adapters={"telegram": tg}, conversation_store=store)
        await router.route_message(tg.parse_webhook(_tg_update(1, "our launch is in May")).message)
        res = await router.route_message(tg.parse_webhook(_tg_update(2, "@kreuu_bot when is launch?")).message)
        dup = await router.route_message(tg.parse_webhook(_tg_update(2, "@kreuu_bot when is launch?")).message)
        texts = [m.text for m in await store.get_all_messages("telegram", "-1001")]
        return res.status, dup.status, texts, [m.text for m in core.requests[0].recent_messages]

    status, dup, texts, context = run(scenario())
    assert (status, dup) == ("replied", "ignored_duplicate")
    assert texts == ["our launch is in May", "when is launch?", "ok"]
    assert context == ["our launch is in May"]
