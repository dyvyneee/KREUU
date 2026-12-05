from app.services.celery_app import celery_app


@celery_app.task(name="app.services.tasks.ping")
def ping_task() -> str:
    return "pong"
