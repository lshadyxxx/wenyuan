"""Translate a durable delivery into the unchanged Celery message."""
class CeleryPublisher:
    def __init__(self, celery_app):
        self.celery_app = celery_app

    def publish(self, name: str, step_id: str, delivery_id: str) -> None:
        self.celery_app.send_task(name, args=[step_id], task_id=delivery_id, retry=False)
