"""Exercise the real HTTP/worker seam; no supplier, broker or model calls."""
from support import scenarios_task_timeline as scenarios
from support.task_timeline import timeline
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.tasks.models import TaskStage, TaskStep
from app.core.parsing_errors import ParserError
from support.parsing import world, prepare, tick
from support.generations import completed


def test_real_execution_counts_are_persisted_and_linked_to_the_published_generation(world):
    scenarios.real_execution_counts_are_persisted_and_linked_to_the_published_generation(world)


def test_failed_storage_keeps_old_draft_and_retry_has_a_new_correlated_execution(world):
    scenarios.failed_storage_keeps_old_draft_and_retry_has_a_new_correlated_execution(world)


def test_expired_worker_cannot_rewrite_stage_evidence_or_publish(world):
    scenarios.expired_worker_cannot_rewrite_stage_evidence_or_publish(world)


def test_wait_timeout_is_paused_and_continuation_reuses_the_remote_task(world):
    scenarios.wait_timeout_is_paused_and_continuation_reuses_the_remote_task(world)


def test_normal_poll_after_successful_recovery_does_not_link_an_older_failure(world):
    scenarios.normal_poll_after_successful_recovery_does_not_link_an_older_failure(world)


def test_timeline_is_bounded_scoped_and_legacy_gaps_are_explicit(world):
    doc, _, _ = completed(world)
    result = timeline(world, doc, '?limit=1')
    assert result['total'] == 3 and len(result['executions']) == 1
    assert len(timeline(world, doc, '?limit=1&offset=1')['executions']) == 1
    assert timeline(world, doc, '?offset=100')['executions'] == []
    assert len(timeline(world, doc, '?generation_id=' + result['active_generation_id'])['executions']) == 1
    assert world[0].get('/api/v1/tasks/' + doc['task']['id'] + '/timeline?limit=51').status_code == 422
    assert world[0].get('/api/v1/tasks/' + doc['task']['id'] + '/timeline?generation_id=' + str(uuid4())).status_code == 404
    assert world[0].get('/api/v1/tasks/' + str(uuid4()) + '/timeline').status_code == 404
    with Session(world[2]) as session, session.begin():
        roots = session.scalars(select(TaskStage).where(TaskStage.task_id == UUID(doc['task']['id']))).all()
        # Simulate pre-instrumentation history in the isolated database.
        for row in roots:
            row.retry_of_id = None
        session.flush()
        session.query(TaskStage).filter(TaskStage.parent_id.is_not(None)).delete(synchronize_session=False)
        session.query(TaskStage).delete(synchronize_session=False)
    old = timeline(world, doc)
    assert old['history_incomplete'] and not old['executions']
    assert old['task']['status'] == 'awaiting_review' and old['current_draft_set_id']


def test_untrusted_error_and_counts_cannot_enter_timeline_or_task_messages(world):
    from app.modules.tasks.progress import checkpoint
    doc, step, provider, runner = prepare(world)
    def reject(*args):
        raise ParserError('provider_unavailable', 'https://secret.invalid/token?key=private PDF正文', True)
    provider.create = reject
    tick(world, step, runner)
    result = timeline(world, doc)
    assert result['task']['status'] == 'needs_attention'
    assert not any(value in str(result) for value in ['https://', 'secret', 'private', 'PDF正文'])
    with Session(world[2]) as session, session.begin():
        record = session.get(TaskStep, step)
        checkpoint(session, record, 'submit_provider', {'image_files':1, 'source_bytes':-1, 'upload_url':22, 'token':True})
    stage = next(c for c in timeline(world, doc)['executions'][0]['children'] if c['name'] == 'submit_provider')
    assert stage['counts'] == {'image_files':1}
