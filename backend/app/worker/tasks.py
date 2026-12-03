"""Celery task registration; runtime assembles each business execution."""
from app.core.config import Settings
from app.worker import runtime


def register_tasks(celery_app, settings: Settings):
    @celery_app.task(shared=False, name='wenyuan.accept_source', acks_late=True, reject_on_worker_lost=True,
        autoretry_for=(Exception,), retry_backoff=True, max_retries=3, time_limit=120)
    def accept_source(step_id):
        runtime.accept_source(settings, step_id)

    @celery_app.task(shared=False, name='wenyuan.parse_document', acks_late=True, reject_on_worker_lost=True, time_limit=600)
    def parse_document(step_id):
        runtime.parse_document(settings, step_id)

    @celery_app.task(shared=False, name='wenyuan.index_chunk', acks_late=True, reject_on_worker_lost=True, time_limit=600)
    def index_chunk(step_id):
        runtime.index_chunk(settings, step_id)

    @celery_app.task(shared=False, name='wenyuan.parse_attachment', acks_late=True, reject_on_worker_lost=True, time_limit=600)
    def parse_attachment(step_id):
        from app.worker.attachments import parse_attachment as execute
        execute(settings, step_id)

    @celery_app.task(shared=False, name='wenyuan.memory_job', acks_late=True,
        reject_on_worker_lost=True, time_limit=120)
    def memory_job(job_id):
        runtime.memory_job(settings, job_id)

    return accept_source
