from app.services.celery_app import REDIS_URL, celery_app
from app.services.tasks import ping_task


def test_celery_uses_redis_for_broker_and_results():
    assert celery_app.conf.broker_url == REDIS_URL
    assert celery_app.conf.result_backend == REDIS_URL


def test_ping_task_runs_without_a_worker_or_broker():
    assert ping_task.apply().get() == "pong"
