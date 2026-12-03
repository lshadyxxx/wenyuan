"""RV-1: revision-bound parse-loss approval, independent from indexing failures."""
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk, ChunkCheck, ChunkConfirmation, DraftSet
from app.modules.documents.models import Document
from app.modules.ingestion.models import ProcessingGeneration
from app.modules.indexing.models import ChunkIndex
from app.modules.indexing.service import backfill
from app.processing.normalization.output import ParseSegment
from app.modules.tasks.models import TaskOutbox, TaskStep
from support.indexing import configured, Embedding, Store, run, state
from support.review import reviewed, check, confirmation, save, world

CODE = 'partial_parse_missing_content'


def parse_result(world, *, locator=None, status='failed', text=None):
    doc, page, chunk = reviewed(world, **({'text': text} if text else {}))
    failed = {'locator': locator or {'kind': 'page', 'page': 2}, 'status': status}
    if status == 'failed':
        failed['error_code'] = 'recognition_failed'
    with Session(world[2]) as session, session.begin():
        drafts = session.get(DraftSet, UUID(page['draft_set_id']))
        generation = session.get(ProcessingGeneration, drafts.generation_id)
        generation.diagnostics = {**generation.diagnostics, 'segments': [
            {'locator': {'kind': 'page', 'page': 1}, 'status': 'ok'}, failed],
            # Intentionally inconsistent summary: only segments determine the gate.
            'parse_outcome': 'succeeded'}
    return doc, page, chunk, failed


def approve(world, row, *, accept=False, warnings=True):
    return world[0].post('/api/v1/chunks/' + row['chunk']['id'] + '/confirm',
        json={**confirmation(row, warnings), 'accept_missing_content': accept})


@pytest.mark.parametrize('status', ['ok', 'empty'])
def test_complete_and_valid_empty_segments_confirm_without_loss_acceptance(world, status):
    _, _, chunk, _ = parse_result(world, status=status)
    row = check(world, chunk)
    assert row['chunk']['missing_segments'] == []
    assert CODE not in [issue['code'] for issue in row['check']['checks']]
    assert approve(world, row).status_code == 200


@pytest.mark.parametrize('locator,label', [
    ({'kind': 'page', 'page': 2}, '第 2 页'),
    ({'kind': 'sheet_row', 'sheet': '损坏工作表😀', 'row': 1}, '损坏工作表😀'),
    ({'kind': 'slide', 'slide': 3, 'part': 'notes'}, '第 3 张幻灯片'),
    ({'kind': 'image', 'resource': 'images/missing.png'}, 'images/missing.png'),
])
def test_partial_requires_explicit_acceptance_and_persists_revision_bound_missing_list(world, locator, label):
    _, _, chunk, failed = parse_result(world, locator=locator)
    row = check(world, chunk)
    assert row['chunk']['missing_segments'] == [ParseSegment.model_validate(failed).model_dump(mode='json')]
    # Generic accept-all-warning input cannot replace the explicit boolean.
    rejected = approve(world, row)
    assert rejected.status_code == 422 and rejected.json()['code'] == 'missing_content_not_accepted'
    assert label in rejected.json()['message']
    assert rejected.json()['details']['missing_segments'] == [failed]
    with Session(world[2]) as session:
        assert session.scalar(select(ChunkConfirmation)) is None
        assert session.scalar(select(ChunkIndex)) is None
    # Explicit acceptance alone is sufficient for this reserved code; ordinary
    # warnings must still be listed separately. The server writes the audit code.
    payload = confirmation(row, True)
    payload['accepted_warning_codes'] = [code for code in payload['accepted_warning_codes'] if code != CODE]
    accepted = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm',
        json={**payload, 'accept_missing_content': True})
    assert accepted.status_code == 200, accepted.text
    assert approve(world, row, accept=True).json() == accepted.json()
    with Session(world[2]) as session:
        saved = session.scalar(select(ChunkConfirmation))
        report = session.get(ChunkCheck, saved.check_id)
        assert saved.revision_id == UUID(row['chunk']['revision_id'])
        assert CODE in saved.accepted_warning_codes
        assert report.report['missing_segments'] == [failed]
        assert report.report['parse_generation_id']


@pytest.mark.parametrize('value', [None, 0, 1, 'true', 'false', [], {}])
def test_missing_content_acceptance_requires_a_real_boolean(world, value):
    _, _, chunk, _ = parse_result(world)
    row = check(world, chunk)
    response = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm',
        json={**confirmation(row, True), 'accept_missing_content': value})
    assert response.status_code == 422
    with Session(world[2]) as session:
        assert session.scalar(select(ChunkConfirmation)) is None


def test_accepting_missing_content_does_not_bypass_blockers_or_other_warnings(world):
    _, _, chunk, _ = parse_result(world)
    blocked = save(world, chunk, '').json()
    response = approve(world, blocked, accept=True)
    assert response.status_code == 422 and response.json()['code'] == 'review_blocked'
    warned = save(world, blocked['chunk'], '短正文').json()
    response = approve(world, warned, accept=True, warnings=False)
    assert response.status_code == 422 and response.json()['code'] == 'warnings_not_accepted'
    assert approve(world, warned, accept=True).status_code == 200


def test_caption_and_newer_generation_cannot_erase_drafts_failed_segments(world):
    doc, page, chunk, failed = parse_result(world)
    row = save(world, chunk, '图片描述：这一页似乎包含完整的配送规则，但它不能替代未提取的原文。').json()
    with Session(world[2]) as session, session.begin():
        original = session.get(ProcessingGeneration, UUID(page['generation_id']))
        new = ProcessingGeneration(id=uuid4(), identity=uuid4().hex, document_id=original.document_id,
            attempt_id=original.attempt_id, pipeline_version=original.pipeline_version, input_sha256=original.input_sha256,
            config_fingerprint=original.config_fingerprint, config_snapshot=deepcopy(original.config_snapshot),
            diagnostics={'segments': [{'locator': {'kind': 'page', 'page': 2}, 'status': 'ok'}]})
        session.add(new)
        session.get(Document, UUID(doc['id'])).processing_generation_id = new.id
    response = approve(world, row)
    assert response.status_code == 422 and response.json()['code'] == 'missing_content_not_accepted'
    assert check(world, row['chunk'])['chunk']['missing_segments'] == [ParseSegment.model_validate(failed).model_dump(mode='json')]
    with Session(world[2]) as session, session.begin():
        generation = session.get(ProcessingGeneration, UUID(page['generation_id']))
        diagnostics = deepcopy(generation.diagnostics)
        diagnostics['segments'][1]['error_code'] = 'parser_local_failed'
        generation.diagnostics = diagnostics
    assert approve(world, row, accept=True).json()['code'] == 'check_stale'


def test_batch_partial_acceptance_is_per_item_and_keeps_blockers(world):
    doc, page, _, _ = parse_result(world, text='配送规则：商品签收后七天内可申请退货。' * 200)
    save(world, page['items'][2], '')
    rows = world[0].post('/api/v1/documents/' + doc['id'] + '/review',
        json={'draft_set_id': page['draft_set_id'], 'chunk_ids': [c['id'] for c in page['items'][:3]]}).json()['items']
    payload = {'draft_set_id': page['draft_set_id'], 'items': [
        dict(chunk_id=row['chunk']['id'], **confirmation(row, True), accept_missing_content=i > 0)
        for i, row in enumerate(rows)]}
    result = world[0].post('/api/v1/documents/' + doc['id'] + '/confirm', json=payload)
    assert result.status_code == 200, result.text
    results = result.json()['results']
    assert [r['status'] for r in results] == ['rejected', 'confirmed', 'rejected']
    assert results[0]['code'] == 'missing_content_not_accepted' and '第 2 页' in results[0]['message']
    assert results[2]['code'] == 'review_blocked'


def test_non_pdf_upload_partial_result_cannot_be_confirmed_as_complete(world):
    # Real DOCX upload/parser; seed one failed structural segment at the review seam.
    from pathlib import Path
    from support.documents import upload
    from support.parsing import Provider, tick
    from app.modules.ingestion.service import ParserRunner
    from app.modules.tasks.durable import claim_step, finish_acceptance
    settings = world[4]
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 3 * 1024 * 1024
    sample = next((Path(__file__).resolve().parents[3] / 'test-data/docx').glob('*.docx'))
    response = upload(world, files=[('partial.docx', sample.read_bytes())], mineru_mode=None)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    world[1].put_artifact = lambda key, stream, size, media: world[1].put(key, stream, size)
    with Session(world[2]) as session:
        sid = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2], sid, 'accept', 60)
    assert finish_acceptance(world[2], sid, 'accept', epoch, queue_parser=True)
    with Session(world[2]) as session:
        sid = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    tick(world, sid, ParserRunner(world[2], settings, world[1], Provider()))
    page = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
    assert page['items'] and doc['format'] == 'docx'
    with Session(world[2]) as session, session.begin():
        generation = session.get(ProcessingGeneration, UUID(page['generation_id']))
        generation.diagnostics = {**generation.diagnostics, 'segments': [
            {'locator': {'kind': 'block', 'block_kind': 'paragraph', 'block_index': 0}, 'status': 'ok'},
            {'locator': {'kind': 'block', 'block_kind': 'table', 'block_index': 2}, 'status': 'failed', 'error_code': 'parser_local_failed'}]}
    settings.embedding_model_max_input_bytes = 8192
    row = check(world, page['items'][0])
    assert approve(world, row).json()['code'] == 'missing_content_not_accepted'
    assert approve(world, row, accept=True).status_code == 200


@pytest.mark.parametrize('partial,accepted', [(True, True), (True, False), (False, True)])
def test_backfill_requires_revision_bound_missing_acceptance_and_preserves_complete_behavior(world, tmp_path, partial, accepted):
    if partial:
        _, _, chunk, _ = parse_result(world)
    else:
        _, _, chunk = reviewed(world)
    configured(world, tmp_path)
    row = check(world, chunk)
    response = approve(world, row, accept=partial)
    assert response.status_code == 200, response.text
    with Session(world[2]) as session, session.begin():
        index = session.scalar(select(ChunkIndex))
        sid = index.step_id
        session.execute(TaskOutbox.__table__.delete().where(TaskOutbox.step_id == sid))
        session.delete(index)
        session.flush()
        session.delete(session.get(TaskStep, sid))
        if not accepted:
            conf = session.scalar(select(ChunkConfirmation))
            conf.accepted_warning_codes = [c for c in conf.accepted_warning_codes if c != CODE]
    assert backfill(world[2], world[4]) == int(accepted)
    assert backfill(world[2], world[4]) == 0
    with Session(world[2]) as session:
        index = session.scalar(select(ChunkIndex))
        assert (index is not None) == accepted
        if index is not None:
            sid = index.step_id
    if accepted:
        run(world, sid, Embedding(), Store())
        assert state(world, chunk)['searchable']


def test_backfill_skips_legacy_confirmation_when_its_generation_contains_failed_segments(world, tmp_path):
    _, page, chunk = reviewed(world)
    configured(world, tmp_path)
    row = check(world, chunk)
    assert approve(world, row).status_code == 200
    with Session(world[2]) as session, session.begin():
        index = session.scalar(select(ChunkIndex))
        sid = index.step_id
        session.execute(TaskOutbox.__table__.delete().where(TaskOutbox.step_id == sid))
        session.delete(index)
        session.flush()
        session.delete(session.get(TaskStep, sid))
        generation = session.get(ProcessingGeneration, UUID(page['generation_id']))
        generation.diagnostics = {**generation.diagnostics, 'segments': [
            {'locator': {'kind': 'page', 'page': 1}, 'status': 'ok'},
            {'locator': {'kind': 'page', 'page': 2}, 'status': 'failed', 'error_code': 'recognition_failed'}]}
    # The stored report predates parse-loss evidence: never silently upgrade it.
    assert backfill(world[2], world[4]) == 0
    with Session(world[2]) as session:
        assert session.scalar(select(ChunkIndex)) is None
