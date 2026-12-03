"""PF-3 application-level engine routing; no live vendor or local-format claims."""
import os
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.documents.models import Document
from app.modules.ingestion.models import ParsingArtifact, ParsingAttempt
from app.modules.tasks.durable import Dispatcher, claim_step
from app.modules.tasks.models import ProcessingTask, TaskStep
from support.documents import world
from support.generations import request_rebuild
from support.parsing import prepare_local, tick, task
from support.task_timeline import timeline


def test_local_upload_to_unconfirmed_drafts_and_engine_specific_evidence(world, monkeypatch, tmp_path):
    marker = str(tmp_path / 'calls')
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, marker=marker)
    tick(world, step, runner)
    state = task(world, doc)
    assert state['status'] == 'awaiting_review' and state['source_page_count'] is None
    assert state['mineru_mode'] is None and state['parsed_pages'] is None
    details = world[0].get('/api/v1/documents/' + doc['id'] + '/parsing')
    assert details.status_code == 200, details.text
    assert details.json()['parser'] == 'lightweight' and details.json()['mineru_mode'] is None
    assert details.json()['remote_batch_id'] is None and details.json()['wait_windows'] == []
    artifacts = {a['name']: a for a in details.json()['artifacts']}
    assert '__raw_result.txt' in artifacts and '__parsed_output.json' in artifacts
    assert '__raw_result.zip' not in artifacts
    raw = world[0].get('/api/v1/documents/' + doc['id'] + '/artifacts/' + artifacts['__raw_result.txt']['id'])
    assert raw.content == '签收后七天内可申请退货。'.encode('utf-8')
    page = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
    assert page['total'] == 1 and page['items'][0]['content'] == raw.content.decode()
    assert page['items'][0]['source_locations'][0]['locator'] == {'kind': 'line', 'line_start': 1, 'line_end': 1}
    assert page['items'][0]['source_locations'][0]['page'] is None
    with Session(world[2]) as session:
        assert all(c.active_revision_id is None and c.confirmed_revision_id is None for c in session.scalars(select(Chunk)))
        assert session.scalar(select(ParsingAttempt)).parser == 'lightweight'
        assert len(session.scalars(select(ParsingAttempt)).all()) == 1
    names = {s['name'] for execution in timeline(world, doc)['executions'] for s in execution['children']}
    assert 'parse_local' in names
    assert not names.intersection({'provider_wait', 'submit_provider', 'upload_provider', 'poll_provider', 'download_artifacts'})
    assert Path(marker).read_text().count('\n') == 1
    assert int(Path(marker).read_text()) != os.getpid()
    assert claim_step(world[2], step, 'duplicate', 60) is None
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0


def test_local_rebuild_replays_saved_output_without_engine_or_mineru(world, monkeypatch, tmp_path):
    marker = str(tmp_path / 'calls')
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, marker=marker)
    tick(world, step, runner)
    local.behavior = 'unavailable'
    url, generation = request_rebuild(world, doc)
    tick(world, UUID(generation['step_id']), runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert Path(marker).read_text().count('\n') == 1
    assert len(world[0].get(url + '/generations').json()) == 2
    names = {s['name'] for s in timeline(world, doc)['executions'][0]['children']}
    assert 'read_saved_result' in names and 'parse_local' not in names
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0


@pytest.mark.parametrize('behavior,code', [('error', 'parser_local_failed'), ('invalid', 'invalid_layout')])
def test_local_failure_is_safe_and_retry_keeps_engine_and_attempt(world, monkeypatch, behavior, code):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, behavior=behavior)
    tick(world, step, runner)
    state = task(world, doc)
    assert state['status'] == 'failed' and state['error_code'] == code
    assert 'secret' not in str(state) and 'MinerU' not in state['error_message']
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/continue').status_code == 409
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/recover-upload').status_code == 409
    with Session(world[2]) as session:
        original = session.scalar(select(ParsingAttempt)).id
    local.behavior = 'ok'
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry').status_code == 200
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    with Session(world[2]) as session:
        attempts = session.scalars(select(ParsingAttempt)).all()
        assert len(attempts) == 1 and attempts[0].id == original and attempts[0].parser == 'lightweight'
    assert provider.creates == provider.uploads == 0


def test_local_timeout_is_failed_and_subprocess_is_terminated(world, monkeypatch, tmp_path):
    import subprocess
    import time
    marker = str(tmp_path / 'timeout-call')
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, behavior='slow', marker=marker)
    # Capture the actual child so termination can be proved even when interpreter
    # startup itself exhausts a very small timeout on a busy Windows machine.
    processes = []
    popen = subprocess.Popen
    def capture(*args, **kwargs):
        process = popen(*args, **kwargs)
        processes.append(process)
        return process
    monkeypatch.setattr(subprocess, 'Popen', capture)
    world[4].parser_local_timeout_seconds = 0.1
    started = time.monotonic()
    tick(world, step, runner)
    assert time.monotonic() - started < 9
    state = task(world, doc)
    assert state['status'] == 'failed' and state['error_code'] == 'parser_local_timeout'
    assert not Path(marker + '.late').exists()
    assert len(processes) == 1 and processes[0].poll() is not None
    failed = timeline(world, doc)['executions'][0]
    assert failed['status'] == 'failed'
    assert next(s for s in failed['children'] if s['name'] == 'parse_local')['status'] == 'failed'
    assert provider.creates == provider.uploads == 0


def test_local_retryable_failure_queues_retry_without_provider_wait(world, monkeypatch):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, behavior='retryable')
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'queued'
    names = {s['name'] for s in timeline(world, doc)['executions'][0]['children']}
    assert 'retry_delay' in names and 'provider_wait' not in names
    local.behavior = 'ok'
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert provider.creates == 0


def test_local_dependency_failure_is_recorded_without_switching(world, monkeypatch):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, behavior='unavailable')
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'failed'
    assert task(world, doc)['error_code'] == 'parser_not_configured'
    with Session(world[2]) as session:
        assert session.scalar(select(ParsingAttempt)).parser == 'lightweight'
    assert provider.creates == 0


def test_local_source_integrity_failure_does_not_call_parser(world, monkeypatch, tmp_path):
    marker = str(tmp_path / 'must-not-parse')
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, marker=marker)
    for key in world[1].objects:
        world[1].objects[key] = b'corrupt'
    tick(world, step, runner)
    assert task(world, doc)['error_code'] == 'source_integrity_failed'
    assert not Path(marker).exists()
    assert provider.creates == 0


def test_recovery_schedules_local_engine_without_mineru_config(world, monkeypatch):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, accepting=False)
    assert step is None and task(world, doc)['status'] == 'awaiting_parser'
    dispatcher = Dispatcher(world[4], None)
    try:
        dispatcher.recover()
    finally:
        dispatcher.close()
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    assert step is not None
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'


def test_local_attempt_route_survives_document_snapshot_change(world, monkeypatch):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, behavior='error')
    tick(world, step, runner)
    with Session(world[2]) as session, session.begin():
        document = session.get(Document, UUID(doc['id']))
        document.config_snapshot = {**document.config_snapshot, 'parser': {**document.config_snapshot['parser'], 'engine': 'mineru_cloud', 'options': {}}}
    local.behavior = 'ok'
    assert world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry').status_code == 200
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review' and provider.creates == 0


def test_mixed_batch_claim_keeps_per_document_route(world, monkeypatch):
    from app.modules.documents.models import UploadBatch
    from app.modules.documents.service import fingerprint
    doc, step, local, provider, runner = prepare_local(world, monkeypatch)
    with Session(world[2]) as session, session.begin():
        document = session.get(Document, UUID(doc['id']))
        batch = session.get(UploadBatch, document.batch_id)
        batch.config_snapshot = {k: v for k, v in batch.config_snapshot.items() if k != 'parser'}
        batch.config_snapshot = {**batch.config_snapshot, 'parsers': {**batch.config_snapshot['parsers'],
            'pdf': {'format': 'pdf', 'engine': 'mineru_cloud', 'options': {'mineru_mode': 'vlm'}}}}
        batch.config_fingerprint = fingerprint(batch.config_snapshot)
        expected = document.config_snapshot
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    with Session(world[2]) as session:
        attempt = session.scalar(select(ParsingAttempt))
        assert attempt.config_snapshot['parser'] == expected['parser']
        assert session.get(ProcessingTask, UUID(doc['task']['id'])).config_snapshot == expected


def test_storage_failure_after_local_result_replays_without_running_parser_again(world, monkeypatch, tmp_path):
    marker = str(tmp_path / 'calls')
    doc, step, local, provider, runner = prepare_local(world, monkeypatch, marker=marker)
    # Raw and envelope save successfully, then normalized artifact storage fails.
    world[1].fail_at = world[1].put_count + 3
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'queued'
    with Session(world[2]) as session:
        assert session.scalar(select(ParsingAttempt)).phase == 'result_available'
    local.behavior = 'unavailable'
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert Path(marker).read_text().count('\n') == 1
    names = {s['name'] for s in timeline(world, doc)['executions'][0]['children']}
    assert 'read_saved_result' in names and 'parse_local' not in names
    assert provider.creates == provider.uploads == 0


@pytest.mark.parametrize('name', ['__raw_result.txt', '__parsed_output.json'])
def test_local_rebuild_rejects_corrupt_saved_evidence_and_keeps_old_drafts(world, monkeypatch, name):
    doc, step, local, provider, runner = prepare_local(world, monkeypatch)
    tick(world, step, runner)
    url, generation = request_rebuild(world, doc)
    before = world[0].get(url + '/chunks').json()
    with Session(world[2]) as session:
        artifact = session.scalar(select(ParsingArtifact).where(ParsingArtifact.name == name))
        key = artifact.object_key
    world[1].objects[key] = b'changed'
    tick(world, UUID(generation['step_id']), runner)
    assert task(world, doc)['status'] == 'failed'
    assert task(world, doc)['error_code'] == 'artifact_integrity_failed'
    assert world[0].get(url + '/chunks').json() == before
    assert provider.creates == 0
