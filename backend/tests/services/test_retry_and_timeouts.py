"""Retry and timeout rules: Retry-After handling, reply deadlines, env config,
background job retries (in-process and Celery)."""

import asyncio

import pytest

from app.core.ai.contracts import CoreRequest, CoreResponse
from app.core.langgraph.isolation import make_thread_id
from app.integrations import FakeHTTPClient, TelegramAdapter
from app.services import HTTPResponse, MessageRouterService, RetryPolicy
from app.services.dispatch import FAILURE_REPLY_TEXT, JobRetryPolicy, route_safely
from app.services.exceptions import DeliveryError, RateLimitError, ReplyDeliveryError, UpstreamTimeoutError
from app.services.resilience import TimeoutConfig, execute_with_retry


def run(coro):
    return asyncio.run(coro)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


def _rate_limited(retry_after, then="ok"):
    calls = {"n": 0}

    async def func():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RateLimitError("slow down", platform="slack", retry_after=retry_after)
        return then

    return func, calls


def test_retry_after_is_honoured_in_full_not_capped():
    clock = _Clock()
    func, _ = _rate_limited(20.0)
    policy = RetryPolicy(max_attempts=2, max_delay_seconds=8.0, max_retry_after_seconds=30.0)
    assert run(execute_with_retry("x", func, policy=policy, sleep_func=clock.sleep, clock=clock)) == "ok"
    assert clock.now == 20.0


def test_retry_after_longer_than_limit_is_raised_for_the_job_layer():
    func, calls = _rate_limited(120.0)
    with pytest.raises(RateLimitError):
        run(execute_with_retry("x", func, policy=RetryPolicy(max_attempts=3, max_retry_after_seconds=30.0)))
    assert calls["n"] == 1


def test_deadline_stops_retries_that_would_run_past_it():
    clock = _Clock()
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        clock.now += 4.0  # each attempt takes 4s
        raise ConnectionError("down")

    policy = RetryPolicy(max_attempts=10, base_delay_seconds=2.0, max_delay_seconds=2.0, jitter_ratio=0.0)
    with pytest.raises(ConnectionError):
        run(execute_with_retry("x", flaky, policy=policy, deadline_seconds=10.0, sleep_func=clock.sleep, clock=clock))
    assert calls["n"] == 2  # 4s + 2s wait + 4s = 10s; no time for a third


def test_deadline_shortens_the_attempt_timeout():
    async def slow():
        await asyncio.sleep(5)

    with pytest.raises(UpstreamTimeoutError):
        run(execute_with_retry("x", slow, policy=RetryPolicy(max_attempts=1), timeout_seconds=30.0, deadline_seconds=0.05))


def test_timeout_config_from_env(monkeypatch):
    monkeypatch.setenv("KREUU_AI_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("KREUU_REPLY_DEADLINE_SECONDS", "40")
    monkeypatch.delenv("KREUU_DELIVERY_TIMEOUT_SECONDS", raising=False)
    cfg = TimeoutConfig.from_env()
    assert (cfg.ai_core_seconds, cfg.adapter_delivery_seconds, cfg.reply_deadline_seconds) == (12.5, 10.0, 40.0)
    monkeypatch.setenv("KREUU_AI_TIMEOUT_SECONDS", "soon")
    with pytest.raises(ValueError):
        TimeoutConfig.from_env()


@pytest.mark.parametrize(
    "exc,attempt,expected",
    [
        (ConnectionError("x"), 1, 5.0),
        (ConnectionError("x"), 2, 10.0),
        (ConnectionError("x"), 3, None),  # out of attempts
        (ValueError("bad output"), 1, None),  # not transient
        (RateLimitError("x", platform="slack", retry_after=45), 1, 45),
        (RateLimitError("x", platform="slack", retry_after=900), 1, None),
        (ReplyDeliveryError("x", platform="slack", group_id="T-C"), 1, None),
    ],
)
def test_job_retry_policy(exc, attempt, expected):
    assert JobRetryPolicy().delay_for(exc, attempt) == expected


class _Core:
    def __init__(self, failures=0):
        self.failures = failures
        self.calls = 0

    async def handle(self, request: CoreRequest) -> CoreResponse:
        self.calls += 1
        if self.failures:
            self.failures -= 1
            raise ConnectionError("provider down")
        return CoreResponse(reply="ok", model="m", thread_id=make_thread_id(request.platform, request.group_id))


def _setup(core, http=None):
    http = http or FakeHTTPClient(default_response=HTTPResponse(200, {"ok": True, "result": {"message_id": 1}}))
    tg = TelegramAdapter(bot_token="t", bot_username="kreuu_bot", webhook_secret="s", http_client=http)
    router = MessageRouterService(
        core=core, adapters={"telegram": tg},
        core_retry_policy=RetryPolicy(max_attempts=1), delivery_retry_policy=RetryPolicy(max_attempts=1),
    )
    update = {"update_id": 1, "message": {"message_id": 1, "chat": {"id": -5, "type": "group"},
                                          "from": {"id": 2, "first_name": "A"}, "text": "@kreuu_bot hi"}}
    return router, tg.parse_webhook(update).message, http


def test_delivery_failure_is_not_regenerated_or_released():
    http = FakeHTTPClient(responses=[HTTPResponse(400, {"ok": False, "description": "chat not found"})])
    core = _Core()
    router, inbound, _ = _setup(core, http)
    with pytest.raises(ReplyDeliveryError) as info:
        run(router.route_message(inbound))
    assert isinstance(info.value.__cause__, DeliveryError)
    # Still marked as handled: a redelivery must not produce a second answer.
    assert run(router.route_message(inbound)).status == "ignored_duplicate"
    assert core.calls == 1


def test_route_safely_retries_job_then_succeeds():
    core = _Core(failures=2)
    router, inbound, http = _setup(core)
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    result = run(route_safely(router, inbound, retry_policy=JobRetryPolicy(max_attempts=3), sleep_func=fake_sleep))
    assert result.status == "replied" and sleeps == [5.0, 10.0]
    assert [c.json["text"] for c in http.calls] == ["ok"]


def test_celery_task_retries_then_apologises(monkeypatch):
    pytest.importorskip("celery")
    from app.services import messaging_tasks

    core = _Core(failures=10)
    router, inbound, http = _setup(core)
    monkeypatch.setattr(messaging_tasks, "router_factory", lambda: router)
    monkeypatch.setattr(messaging_tasks, "retry_policy", JobRetryPolicy(max_attempts=3, base_delay_seconds=0.0))

    # Eager `apply` runs Celery's retries synchronously (countdown ignored).
    outcome = messaging_tasks.route_inbound_message.apply(args=[inbound.model_dump(mode="json")])
    assert outcome.get() is None
    assert core.calls == 3
    assert [c.json["text"] for c in http.calls] == [FAILURE_REPLY_TEXT]


def test_celery_task_has_time_limits():
    pytest.importorskip("celery")
    from app.services import messaging_tasks

    task = messaging_tasks.route_inbound_message
    assert 0 < task.soft_time_limit < task.time_limit
    assert task.acks_late is True
