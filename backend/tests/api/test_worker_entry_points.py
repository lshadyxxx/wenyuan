"""Verify registered Celery messages still enter the intended bounded runtime."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.tasks.models import TaskStep
from app.worker import runtime
from app.worker.celery_app import create_celery_app
from support.documents import world, upload


def test_registered_names_options_and_runtime_dispatch(monkeypatch):
    calls = []
    app = create_celery_app(Settings(_env_file=None))
    for name, limit in [('accept_source', 120), ('parse_document', 600), ('index_chunk', 600)]:
        monkeypatch.setattr(runtime, name, lambda settings, step_id, operation=name: calls.append((operation, step_id)))
        task = app.tasks['wenyuan.' + name]
        assert task.acks_late and task.reject_on_worker_lost
        assert task.time_limit == limit
        task.run('step-fixture')
    assert calls == [(name, 'step-fixture') for name in ('accept_source', 'parse_document', 'index_chunk')]
    assert app.tasks['wenyuan.accept_source'].max_retries == 3
    assert app.tasks['wenyuan.accept_source'].retry_backoff is True
    app.close()


def test_acceptance_runtime_persists_next_step_and_fences_duplicate(world):
    doc = upload(world).json()['documents'][0]
    with Session(world[2]) as db:
        step_id = db.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    app = create_celery_app(world[4])
    try:
        task = app.tasks['wenyuan.accept_source']
        task.run(str(step_id))
        task.run(str(step_id))
        with Session(world[2]) as db:
            assert db.get(TaskStep, step_id).status == 'completed'
            parser = db.scalars(select(TaskStep).where(TaskStep.kind == 'parse_document')).all()
            assert len(parser) == 1 and parser[0].status == 'pending'
        state = world[0].get('/api/v1/tasks/' + doc['task']['id']).json()
        assert state['status'] == 'queued' and state['stage'] == 'waiting_parser_dispatch'
    finally:
        app.close()
