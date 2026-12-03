"""Celery-independent attachment execution entry point."""
from app.integrations.minio import MinioObjectStore
from app.modules.attachments.runner import AttachmentRunner
from app.modules.tasks.execution import execute_leased
from app.worker.runtime import task_engine


def parse_attachment(settings, step_id):
    if not settings.attachment_enabled:
        return
    with task_engine(settings) as engine:
        def parse(step, owner, epoch):
            store = MinioObjectStore(settings)
            try:
                AttachmentRunner(engine, settings, store).run(step, owner, epoch)
            finally:
                store.close()
        execute_leased(engine, settings, step_id, parse)
