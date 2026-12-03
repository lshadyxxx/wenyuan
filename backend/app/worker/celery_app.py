from app.db import registry
from celery import Celery

from app.core.config import Settings


def create_celery_app(settings: Settings) -> Celery:
    celery_app = Celery("wenyuan", broker=settings.redis_url)
    celery_app.conf.update(
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_timeout=2,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            "socket_connect_timeout": 1,
            "socket_timeout": 2,
            "visibility_timeout": 3600,
        },
    )
    from app.worker.tasks import register_tasks
    register_tasks(celery_app, settings)
    return celery_app


celery_app = create_celery_app(Settings())
