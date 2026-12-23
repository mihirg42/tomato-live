from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings
from app.db.session import engine
from app.db.redis import redis_client

celery_app = Celery("tomato_live", broker=settings.celery_broker_url,
                    include=["app.tasks.dispatch"])
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "dispatch-due-intents": {
            "task": "dispatch.scan",
            "schedule": 1.0,
            "options": {"expires": 5},
        },
    },
)


@worker_process_init.connect
def reset_inherited_connections(**kwargs):
    # Never share inherited DB/Redis sockets between prefork worker children.
    engine.dispose(close=False)
    redis_client.connection_pool.reset()
