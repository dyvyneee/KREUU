from app.services.celery_app import REDIS_URL, celery_app
from app.services.tasks import ping_task, store_conversation_state_task


def test_celery_uses_redis_for_broker_and_results():
    assert celery_app.conf.broker_url == REDIS_URL
    assert celery_app.conf.result_backend == REDIS_URL


def test_ping_task_runs_without_a_worker_or_broker():
    assert ping_task.apply().get() == "pong"


def test_conversation_state_task_writes_expiring_json(monkeypatch):
    import app.services.tasks as tasks

    class FakeRedis:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def set(self, key, value, ex):
            self.write = (key, value, ex)
            return True

    fake_client = FakeRedis()
    monkeypatch.setattr(tasks.Redis, "from_url", lambda *args, **kwargs: fake_client)
    result = store_conversation_state_task.apply(
        args=("conversation-1", {"messages": []}, 120)
    )

    assert result.get() is True
    assert fake_client.write == (
        "conversation:conversation-1:state",
        '{"messages": []}',
        120,
    )
