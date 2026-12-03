from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID
from PIL import Image
from sqlalchemy import update
from sqlalchemy.orm import Session
from app.modules.tasks.models import TaskStep
from app.modules.tasks.durable import Dispatcher, claim_step
from support.parsing import world, prepare, tick, archive
from support.generations import completed, request_rebuild
from support.task_timeline import timeline


def real_execution_counts_are_persisted_and_linked_to_the_published_generation(world):
    doc, step, provider, runner = prepare(world)
    good, icon = BytesIO(), BytesIO()
    Image.new('RGB', (100, 100)).save(good, format='PNG')
    Image.new('RGB', (16, 16)).save(icon, format='PNG')
    text = ('# 商品\n\n<table><tr><td>SKU</td><td>数量</td></tr><tr><td>A-1</td><td>1024</td></tr></table>\n\n'
        '<table><tr><td colspan="2">合并单元格</td></tr></table>\n\n'
        '![可显示](images/good.png) ![图标](images/icon.png) ![坏图](images/bad.png) ![缺图](images/missing.png)\n\n'
        '```py\nprint(1024)\n```\n\n公式 $a+b$。')
    provider.result = archive(text=text, extra={'images/good.png':good.getvalue(), 'images/icon.png':icon.getvalue(), 'images/bad.png':b'bad'})
    provider.states = ['done']
    tick(world, step, runner)
    waiting = timeline(world, doc)
    assert waiting['executions'][0]['status'] == 'waiting'
    assert waiting['executions'][0]['children'][-1]['name'] == 'provider_wait'
    assert waiting['executions'][0]['children'][-1]['finished_at'] is None
    tick(world, step, runner)
    result = timeline(world, doc)
    current = result['executions'][0]
    assert result['task']['status'] == 'awaiting_review' and not result['history_incomplete']
    assert current['generation_id'] == result['active_generation_id'] and current['attempt_id']
    assert current['status'] == 'completed'
    counts = {stage['name']:stage['counts'] for stage in current['children']}
    assert counts['structure']['image_files'] == 3
    assert counts['structure']['unreadable_image_files'] == 1
    assert counts['tables'] == {'html_tables':2, 'tables_converted_gfm':1, 'tables_retained_html':1}
    assert counts['image_binding']['image_references'] == 4
    assert counts['image_binding']['bound_image_references'] == 1
    assert counts['image_binding']['filtered_image_references'] == 1
    assert counts['image_binding']['missing_image_references'] == 1
    assert counts['image_binding']['unreadable_image_references'] == 1
    assert counts['save_drafts']['stored_images'] == 1
    child_counts = counts['chunking']
    assert child_counts['children'] == sum(child_counts[key] for key in ('located_children','partial_children','unknown_children'))
    assert counts['save_drafts']['saved_children'] == child_counts['children']
    assert all(s['finished_at'] and s['duration_ms'] >= 0 for s in current['children'])
    assert timeline(world, doc) == result or timeline(world, doc)['executions'] == result['executions']
    assert provider.creates == provider.uploads == provider.downloads == 1
    assert not any(name in str(result) for name in ['https://', 'secret', 'object_key', 'upload_url', 'print(1024)'])


def failed_storage_keeps_old_draft_and_retry_has_a_new_correlated_execution(world):
    doc, provider, runner = completed(world)
    before = timeline(world, doc)['current_draft_set_id']
    _, generation = request_rebuild(world, doc)
    world[1].fail_at = world[1].put_count + 1
    tick(world, UUID(generation['step_id']), runner)
    failed = timeline(world, doc)
    run = failed['executions'][0]
    assert run['status'] == 'failed' and run['generation_id'] == generation['id']
    children = {s['name']:s for s in run['children']}
    assert children['save_artifacts']['status'] == 'failed'
    assert children['save_drafts']['status'] == 'cancelled'
    assert children['save_drafts']['started_at'] is None
    assert children['save_drafts']['reason_code'] == 'upstream_failed'
    assert failed['current_draft_set_id'] == before
    assert 'secret' not in str(failed)
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry').status_code == 200
    tick(world, UUID(generation['step_id']), runner)
    after = timeline(world, doc)
    retry = after['executions'][0]
    assert retry['retry_of_id'] == run['id'] and retry['lease_epoch'] > run['lease_epoch']
    assert next(s for s in retry['children'] if s['name'] == 'save_artifacts')['retry_of_id'] == children['save_artifacts']['id']
    assert after['current_draft_set_id'] != before
    assert next(r for r in after['executions'] if r['id'] == run['id']) == run
    assert provider.creates == provider.uploads == provider.downloads == 1


def expired_worker_cannot_rewrite_stage_evidence_or_publish(world):
    doc, _, runner = completed(world)
    _, generation = request_rebuild(world, doc)
    step = UUID(generation['step_id'])
    with Session(world[2]) as session, session.begin():
        from app.modules.tasks.models import TaskOutbox
        session.execute(update(TaskOutbox).where(TaskOutbox.step_id == step).values(
            available_at=datetime.now(UTC)-timedelta(seconds=1), published_at=datetime.now(UTC)))
    epoch = claim_step(world[2], step, 'dead', 60)
    with runner.stage(step, 'dead', epoch, 'read_saved_result') as counts:
        counts['zip_bytes'] = 123
    with Session(world[2]) as session, session.begin():
        session.execute(update(TaskStep).where(TaskStep.id == step).values(lease_until=datetime.now(UTC)-timedelta(seconds=1)))
    dispatch = Dispatcher(world[4], None)
    try:
        dispatch.recover()
    finally:
        dispatch.close()
    interrupted = timeline(world, doc)['executions'][0]
    assert interrupted['status'] == 'interrupted'
    runner.run(step, 'dead', epoch)
    assert timeline(world, doc)['executions'][0] == interrupted
    tick(world, step, runner)
    recovered = timeline(world, doc)
    assert recovered['executions'][0]['retry_of_id'] == interrupted['id']
    assert recovered['task']['status'] == 'awaiting_review'
    assert claim_step(world[2], step, 'duplicate', 60) is None


def wait_timeout_is_paused_and_continuation_reuses_the_remote_task(world):
    from app.modules.ingestion.models import ParsingAttempt
    doc, step, provider, runner = prepare(world)
    tick(world, step, runner)
    with Session(world[2]) as session, session.begin():
        session.execute(update(ParsingAttempt).values(wait_deadline=datetime.now(UTC)-timedelta(seconds=1)))
    tick(world, step, runner)
    paused = timeline(world, doc)['executions'][0]
    assert paused['status'] == 'paused' and paused['error_code'] == 'parser_wait_timeout'
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/continue').status_code == 200
    provider.states = ['done']
    tick(world, step, runner)
    assert timeline(world, doc)['executions'][0]['retry_of_id'] == paused['id']
    assert provider.creates == provider.uploads == 1


def normal_poll_after_successful_recovery_does_not_link_an_older_failure(world):
    doc, step, provider, runner = prepare(world)
    tick(world, step, runner)
    provider.poll_error = True
    tick(world, step, runner)
    failed = timeline(world, doc)['executions'][0]
    failed_poll = next(s for s in failed['children'] if s['name'] == 'poll_provider')
    provider.poll_error = False
    provider.states = ['running', 'done']
    tick(world, step, runner)
    recovered = timeline(world, doc)['executions'][0]
    recovered_poll = next(s for s in recovered['children'] if s['name'] == 'poll_provider')
    assert recovered['retry_of_id'] == failed['id']
    assert recovered_poll['retry_of_id'] == failed_poll['id']
    tick(world, step, runner)
    normal = timeline(world, doc)['executions'][0]
    assert normal['status'] == 'completed' and normal['retry_of_id'] is None
    assert next(s for s in normal['children'] if s['name'] == 'poll_provider')['retry_of_id'] is None
    assert provider.creates == provider.uploads == provider.downloads == 1
