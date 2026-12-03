"""RT-1: real page rendering and HTTP vision stub through public APIs."""
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.modules.ingestion.service import ParserRunner
from app.processing.formats import registry as formats
from support.builtin_pdf import pdf_bytes
from support.documents import upload, world
from support.parsing import task, tick
from support.review import check, confirmation
from support.vision import vision_server


def parsing(world, doc):
    response = world[0].get('/api/v1/documents/' + doc['id'] + '/parsing')
    assert response.status_code == 200, response.text
    return response.json()


def drafts(world, doc, set_id=None):
    response = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks',
        params={'draft_set_id': set_id} if set_id else {})
    assert response.status_code == 200, response.text
    return response.json()


def retry(world, doc, attempt_id):
    return world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry-failed-pages',
        params={'expected_attempt_id': attempt_id})


@pytest.fixture
def partial_pdf(world, monkeypatch):
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('builtin', ('pdf',), availability=lambda settings: None)
    client, store, database, _, settings = world
    settings.upload_max_file_bytes = 1024 * 1024
    settings.upload_max_batch_bytes = 3 * 1024 * 1024
    settings.parser_retry_limit = 0
    settings.embedding_model_max_input_bytes = 8192
    store.put_artifact = lambda key, stream, size, media: store.put(key, stream, size)
    with vision_server('Successful scanned page 00123') as provider:
        settings.vision_model_base_url = provider.base_url
        settings.vision_model_name, settings.vision_model_api_key = 'fake-vision', 'test-only'
        body = provider.body
        provider.body = lambda: body() if len(provider.requests) == 1 else {
            'choices': [{'finish_reason': 'stop', 'message': {'content': ''}}]}
        response = upload(world, files=[('retry.pdf', pdf_bytes(('scanned', 'scanned', 'scanned', 'blank', 'native')))],
            mineru_mode=None, parser_overrides={'pdf': 'builtin'})
        assert response.status_code == 201, response.text
        doc = response.json()['documents'][0]
        with Session(database) as session:
            step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
        epoch = claim_step(database, step, 'accept', 60)
        assert finish_acceptance(database, step, 'accept', epoch, queue_parser=True)
        with Session(database) as session:
            step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
        runner = ParserRunner(database, settings, store)
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
        assert [s['status'] for s in parsing(world, doc)['page_states']] == ['ok', 'failed', 'failed', 'empty', 'ok']
        assert len(provider.requests) == 3
        provider.body = body
        yield world, doc, runner, provider


def test_failed_pages_retry_creates_independent_complete_drafts(partial_pdf):
    world, doc, runner, provider = partial_pdf
    old, page = parsing(world, doc), drafts(world, doc)
    provider.text = 'Recovered scanned equipment 00567'
    response = retry(world, doc, old['id'])
    assert response.status_code == 200, response.text
    current = parsing(world, doc)
    assert current['id'] != old['id'] and current['sequence'] == 2
    assert current['previous_attempt_id'] == old['id'] and current['step_id'] != old['step_id']
    assert current['options'] == old['options']
    tick(world, UUID(current['step_id']), runner)
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    assert len(provider.requests) == 5  # Exactly the two failed pages; successful scan is reused.
    assert [s['status'] for s in parsing(world, doc)['page_states']] == ['ok', 'ok', 'ok', 'empty', 'ok']
    fresh = drafts(world, doc)
    assert fresh['draft_set_id'] != page['draft_set_id'] and fresh['generation_id'] != page['generation_id']
    assert all(not c['confirmed_revision_id'] and not c['active_revision_id'] for c in fresh['items'])
    text = chr(10).join(c['content'] for c in fresh['items'])
    assert 'Successful scanned page 00123' in text and 'Recovered scanned equipment 00567' in text
    assert 'Native equipment EQ-2026-001' in text
    assert {loc['page'] for c in fresh['items'] for loc in c['source_locations']} == {1, 2, 3, 5}
    history = drafts(world, doc, page['draft_set_id'])
    assert history['items'] == page['items'] and not history['is_current']
    attempts = world[0].get('/api/v1/documents/' + doc['id'] + '/parsing/attempts').json()
    assert attempts[0]['artifacts'] == old['artifacts']
    row = check(world, fresh['items'][0])
    assert row['chunk']['missing_segments'] == []
    confirmed = world[0].post('/api/v1/chunks/' + row['chunk']['id'] + '/confirm', json=confirmation(row, True))
    assert confirmed.status_code == 200, confirmed.text


@pytest.mark.parametrize('text,status', [('', 'failed'), ('No text content.', 'empty')])
def test_retry_retains_successful_body_when_selected_pages_still_fail_or_are_empty(partial_pdf, text, status):
    world, doc, runner, provider = partial_pdf
    old = parsing(world, doc)
    provider.text = text
    response = retry(world, doc, old['id'])
    assert response.status_code == 200, response.text
    current = parsing(world, doc)
    tick(world, UUID(current['step_id']), runner)
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    assert len(provider.requests) == 5
    assert [s['status'] for s in parsing(world, doc)['page_states']] == ['ok', status, status, 'empty', 'ok']
    page = drafts(world, doc)
    assert 'Successful scanned page 00123' in page['items'][0]['content']
    row = check(world, page['items'][0])
    assert len(row['chunk']['missing_segments']) == (2 if status == 'failed' else 0)
    result = world[0].post('/api/v1/chunks/' + row['chunk']['id'] + '/confirm', json=confirmation(row, True))
    if status == 'failed':
        assert result.status_code == 422 and result.json()['code'] == 'missing_content_not_accepted'
        # A subsequent user retry links to this attempt and only touches its failures.
        provider.text = 'Second retry recovered pages 00890'
        assert retry(world, doc, current['id']).status_code == 200
        tick(world, UUID(parsing(world, doc)['step_id']), runner)
        assert parsing(world, doc)['sequence'] == 3 and len(provider.requests) == 7
        assert not check(world, drafts(world, doc)['items'][0])['chunk']['missing_segments']
    else:
        assert result.status_code == 200, result.text


@pytest.mark.parametrize('enabled', [True, False])
def test_retry_preserves_confirmed_active_revisions_edits_and_toggles(partial_pdf, tmp_path, enabled):
    from support.indexing import configured, Embedding, Store, run, state
    from support.review import save
    from app.modules.indexing.models import ChunkIndex
    world, doc, runner, provider = partial_pdf
    configured(world, tmp_path)
    old, page = parsing(world, doc), drafts(world, doc)
    chunk = page['items'][0]
    row = check(world, chunk)
    result = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm',
        json={**confirmation(row, True), 'accept_missing_content': True})
    assert result.status_code == 200, result.text
    with Session(world[2]) as session:
        step_id = session.scalar(select(ChunkIndex.step_id).where(ChunkIndex.chunk_id == UUID(chunk['id'])))
    run(world, step_id, Embedding(), Store())
    before = state(world, chunk)
    assert before['searchable'] and before['active_revision_id'] == chunk['revision_id']
    edited = save(world, chunk, 'User amended successful page content 00999')
    assert edited.status_code == 200, edited.text
    # Old toggles remain authoritative; enabled revisions must stay searchable.
    toggled = world[0].patch('/api/v1/chunks/' + chunk['id'] + '/enabled',
        json={'enabled': enabled, 'expected_toggle_version': edited.json()['chunk']['toggle_version']})
    assert toggled.status_code == 200, toggled.text
    saved_old = drafts(world, doc)
    provider.text = 'Retry recovered content 00777'
    assert retry(world, doc, old['id']).status_code == 200
    tick(world, UUID(parsing(world, doc)['step_id']), runner)
    after = state(world, chunk)
    assert after['active_revision_id'] == before['active_revision_id']
    assert after['revision_id'] == before['revision_id']
    assert after['enabled'] is enabled and after['searchable'] is enabled
    history = drafts(world, doc, page['draft_set_id'])
    assert history['items'] == saved_old['items']
    fresh = drafts(world, doc)
    assert all(not c['confirmed_revision_id'] and not c['active_revision_id'] and c['enabled'] is enabled for c in fresh['items'])
    assert 'User amended' not in ' '.join(c['content'] for c in fresh['items'])
    assert 'Successful scanned page 00123' in ' '.join(c['content'] for c in fresh['items'])


def test_busy_stale_and_no_failed_pages_requests_are_rejected(partial_pdf):
    world, doc, runner, provider = partial_pdf
    old = parsing(world, doc)
    assert retry(world, doc, old['id']).status_code == 200
    current = parsing(world, doc)
    stale = retry(world, doc, old['id'])
    assert stale.status_code == 409 and stale.json()['code'] == 'parsing_attempt_changed'
    busy = retry(world, doc, current['id'])
    assert busy.status_code == 409 and busy.json()['code'] == 'parsing_busy'
    tick(world, UUID(current['step_id']), runner)
    rejected = retry(world, doc, current['id'])
    assert rejected.status_code == 422 and rejected.json()['code'] == 'failed_page_retry_unavailable'
    assert len(world[0].get('/api/v1/documents/' + doc['id'] + '/parsing/attempts').json()) == 2


def test_non_builtin_engine_is_rejected(world):
    from support.parsing import prepare
    doc, step, provider, runner = prepare(world)
    provider.states = ['done']
    tick(world, step, runner); tick(world, step, runner)
    response = retry(world, doc, parsing(world, doc)['id'])
    assert response.status_code == 422 and response.json()['code'] == 'failed_page_retry_unavailable'
    assert '内置 PDF' in response.json()['message']


def test_non_pdf_is_rejected(world, monkeypatch):
    from support.parsing import prepare_local
    doc, step, _, _, runner = prepare_local(world, monkeypatch)
    tick(world, step, runner)
    response = retry(world, doc, parsing(world, doc)['id'])
    assert response.status_code == 422 and response.json()['code'] == 'failed_page_retry_unavailable'


def test_retry_refuses_corrupt_saved_evidence_before_model_calls(partial_pdf):
    world, doc, runner, provider = partial_pdf
    old, page = parsing(world, doc), drafts(world, doc)
    assert retry(world, doc, old['id']).status_code == 200
    from app.modules.ingestion.models import ParsingArtifact
    with Session(world[2]) as session:
        raw = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == UUID(old['id']), ParsingArtifact.kind == 'parser_raw'))
        world[1].objects[raw.object_key] = b'corrupted evidence'
    tick(world, UUID(parsing(world, doc)['step_id']), runner)
    assert task(world, doc)['error_code'] == 'artifact_integrity_failed'
    assert len(provider.requests) == 3
    assert drafts(world, doc)['draft_set_id'] == page['draft_set_id']


def test_saved_retry_output_recovers_without_another_model_request(partial_pdf):
    world, doc, runner, provider = partial_pdf
    old, page = parsing(world, doc), drafts(world, doc)
    assert retry(world, doc, old['id']).status_code == 200
    current = parsing(world, doc)
    # Fail resource storage after raw evidence and the merged envelope are durable.
    world[1].fail_at = world[1].put_count + 3
    tick(world, UUID(current['step_id']), runner)
    assert task(world, doc)['status'] == 'failed', task(world, doc)
    assert len(provider.requests) == 5
    assert drafts(world, doc)['draft_set_id'] == page['draft_set_id']
    world[1].fail_at = None
    response = world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry')
    assert response.status_code == 200, response.text
    tick(world, UUID(current['step_id']), runner)
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    assert parsing(world, doc)['id'] == current['id']
    assert len(provider.requests) == 5
