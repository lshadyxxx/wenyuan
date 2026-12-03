"""EN-7 upload contract and real renderer, fake vision-service integration."""
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.documents.models import Document, UploadBatch
from app.modules.documents.service import fingerprint
from app.modules.ingestion.models import ParsingAttempt, ProcessingGeneration
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import ProcessingTask, TaskStep
from app.processing.formats import registry as formats
from support.builtin_pdf import pdf_bytes
from support.documents import upload, world
from support.parsing import Provider, task, tick
from support.vision import vision_server


def enable_pdf(world, monkeypatch):
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    # Explicit test-only capability injection never registers production evidence.
    formats.register_verified('builtin', ('pdf',), availability=lambda settings: None)
    world[4].upload_max_file_bytes = 1024 * 1024
    world[4].upload_max_batch_bytes = 3 * 1024 * 1024


@pytest.mark.parametrize('initial,changed', [(False, True), (True, False)])
def test_same_batch_with_changed_force_scanned_conflicts_and_keeps_original_snapshot(world, monkeypatch, initial, changed):
    enable_pdf(world, monkeypatch)
    batch = str(uuid4())
    options = {'parser_overrides': {'pdf': 'builtin'}, 'mineru_mode': None, 'pdf_force_scanned': initial}
    first = upload(world, batch=batch, **options)
    assert first.status_code == 201, first.text
    original = first.json()['documents'][0]
    puts = world[1].put_count
    replay = upload(world, batch=batch, **options)
    assert replay.status_code == 201 and replay.json()['documents'][0]['id'] == original['id']
    conflict = upload(world, batch=batch, **{**options, 'pdf_force_scanned': changed})
    assert conflict.status_code == 409 and conflict.json()['code'] == 'upload_request_conflict'
    assert world[1].put_count == puts
    with Session(world[2]) as session:
        doc = session.get(Document, UUID(original['id']))
        saved_batch = session.get(UploadBatch, UUID(batch))
        saved_task = session.get(ProcessingTask, UUID(original['task']['id']))
        expected = {'format': 'pdf', 'engine': 'builtin', 'options': {'pdf_force_scanned': initial},
                    'sources': {'engine': 'upload_override', 'pdf_force_scanned': 'upload_override'}}
        assert doc.config_snapshot['parser'] == expected
        assert saved_task.config_snapshot == saved_batch.config_snapshot == doc.config_snapshot
        assert doc.config_fingerprint == saved_task.config_fingerprint == fingerprint(doc.config_snapshot)


def test_default_false_is_snapshotted_only_for_builtin_pdf(world, monkeypatch):
    enable_pdf(world, monkeypatch)
    result = upload(world, mineru_mode=None, parser_overrides={'pdf': 'builtin'})
    assert result.status_code == 201, result.text
    route = result.json()['documents'][0]['parser']
    assert route['options'] == {'pdf_force_scanned': False}
    assert route['sources']['pdf_force_scanned'] == 'system_default'


@pytest.mark.parametrize('value', [None, 'true', 'false', 0, 1, [], {}])
def test_pdf_force_scanned_rejects_non_booleans_before_storage(world, value):
    response = upload(world, pdf_force_scanned=value)
    assert response.status_code == 422 and response.json()['code'] == 'invalid_upload_manifest'
    assert world[1].put_count == 0


@pytest.mark.parametrize('value', [False, True])
def test_pdf_force_scanned_rejected_for_mineru_route(world, value):
    response = upload(world, pdf_force_scanned=value)
    assert response.status_code == 422 and response.json()['code'] == 'invalid_parser_option'
    assert world[1].put_count == 0


def test_pdf_force_scanned_rejected_when_batch_has_no_pdf(world, monkeypatch):
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('lightweight', ('txt',), availability=lambda settings: None)
    response = upload(world, files=[('text.txt', b'Native text')], mineru_mode=None, pdf_force_scanned=True)
    assert response.status_code == 422 and response.json()['code'] == 'invalid_parser_option'
    assert world[1].put_count == 0


@pytest.mark.parametrize('force,kinds,model_text,statuses,calls,outcome', [
    (False, ('native', 'scanned', 'blank'), 'Scanned equipment 00123', ['ok', 'ok', 'empty'], 1, 'succeeded'),
    (True, ('native', 'scanned'), 'Full-page transcription 00123', ['ok', 'ok'], 2, 'succeeded'),
    (False, ('native', 'scanned'), 'No text content.', ['ok', 'empty'], 1, 'succeeded'),
    (False, ('native', 'scanned'), '', ['ok', 'failed'], 1, 'partially_succeeded'),
])
def test_mixed_pdf_upload_to_unconfirmed_drafts_and_page_sources(world, monkeypatch, force, kinds, model_text, statuses, calls, outcome):
    enable_pdf(world, monkeypatch)
    client, store, database, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    settings.parser_retry_limit = 0
    with vision_server(model_text) as provider:
        settings.vision_model_base_url = provider.base_url
        settings.vision_model_name, settings.vision_model_api_key = 'fake-vision', 'test-only'
        store.put_artifact = lambda key, stream, size, media: store.put(key, stream, size)
        content = pdf_bytes(kinds)
        response = upload(world, files=[('mixed.pdf', content)], mineru_mode=None,
                          parser_overrides={'pdf': 'builtin'}, pdf_force_scanned=force)
        assert response.status_code == 201, response.text
        doc = response.json()['documents'][0]
        with Session(database) as session:
            accept_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
        epoch = claim_step(database, accept_step, 'accept', 60)
        assert finish_acceptance(database, accept_step, 'accept', epoch, queue_parser=True)
        with Session(database) as session:
            step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
        remote = Provider()
        tick(world, step, ParserRunner(database, settings, store, remote))
        state = task(world, doc)
        assert state['status'] == 'awaiting_review', state
        drafts = client.get('/api/v1/documents/' + doc['id'] + '/chunks').json()
        assert drafts['total'] > 0
        locations = [loc for item in drafts['items'] for loc in item['source_locations']]
        assert locations and all(loc['locator']['kind'] == 'page' for loc in locations)
        successful_pages = {i + 1 for i, status in enumerate(statuses) if status == 'ok'}
        assert {loc['page'] for loc in locations} == successful_pages
        parsing = client.get('/api/v1/documents/' + doc['id'] + '/parsing').json()
        assert parsing['parser'] == 'builtin'
        assert parsing['page_states'] == [{'page': i + 1, 'status': status} for i, status in enumerate(statuses)]
        assert len(provider.requests) == calls
    with Session(database) as session:
        assert session.scalar(select(ParsingAttempt)).config_snapshot['parser']['options']['pdf_force_scanned'] == force
        generation = session.scalar(select(ProcessingGeneration))
        assert generation.diagnostics['parse_outcome'] == outcome
        assert [s['status'] for s in generation.diagnostics['segments']] == statuses
        assert all(c.active_revision_id is None and c.confirmed_revision_id is None for c in session.scalars(select(Chunk)))
    assert remote.creates == remote.uploads == remote.polls == remote.downloads == 0


def test_live_verified_builtin_pdf_requires_vision_configuration(world):
    for configured in (False, True):
        if configured:
            world[4].vision_model_base_url = 'https://fake.example/v1'
            world[4].vision_model_name = world[4].vision_model_api_key = 'fake'
        item = next(f for f in world[0].get('/api/v1/upload-capabilities').json()['formats'] if f['format'] == 'pdf')
        assert item['default_engine'] == 'mineru_cloud'
        state = next(e for e in item['engines'] if e['engine'] == 'builtin')
        assert state['available'] == configured
        if not configured:
            assert '视觉模型缺少配置' in state['reason']
        else:
            assert state['reason'] is None
