from celery import Celery
from celery.schedules import crontab

from app.services.redis_client import REDIS_URL

celery_app = Celery(
    "kreuu",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["app.services.tasks", "app.services.messaging_tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
    beat_schedule={
        "archive-30day-group-memory-daily": {
            "task": "app.services.tasks.archive_30day_memory",
            "schedule": crontab(hour=3, minute=30),
        }
    },
)
