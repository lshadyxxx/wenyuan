"""Fake-model application flows; live verification is recorded separately."""
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.integrations.models.vision import availability
from app.modules.chunks.models import Chunk
from app.modules.documents.models import SourceFile
from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.processing.formats import registry as formats
from support.documents import upload, world
from support.parsing import Provider, task, tick
from support.vision import image_bytes, vision_server


def prepare_image(world, monkeypatch, provider, engine, format):
    client, store, database, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    settings.vision_model_base_url = provider.base_url
    settings.vision_model_name, settings.vision_model_api_key = 'fake-vision', 'fake-key'
    settings.parser_retry_limit = 0
    # Test-only enabling exercises the real pipeline without claiming live verification.
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified(engine, ('png', 'jpg'), availability=availability)
    store.put_artifact = lambda key, stream, size, media: store.put(key, stream, size)
    content = image_bytes(format)
    result = upload(world, files=[('设备.' + format, content)], mineru_mode=None,
                    parser_overrides={format: engine})
    assert result.status_code == 201, result.text
    doc = result.json()['documents'][0]
    with Session(database) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(database, source_step, 'accept', 60)
    assert finish_acceptance(database, source_step, 'accept', epoch, queue_parser=True)
    with Session(database) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']),
                                                       TaskStep.kind == 'parse_document'))
    remote = Provider()
    return doc, step, ParserRunner(database, settings, store, remote), remote, content


@pytest.mark.parametrize('engine', ['builtin', 'lightweight'])
@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_upload_image_ocr_to_unconfirmed_draft_with_original_locator(world, monkeypatch, engine, format):
    with vision_server() as provider:
        doc, step, runner, remote, content = prepare_image(world, monkeypatch, provider, engine, format)
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'awaiting_review'
        chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
        assert chunks['total'] == 1
        assert chunks['items'][0]['content'] == provider.text
        location = chunks['items'][0]['source_locations'][0]
        assert location['locator'] == {'kind': 'image', 'resource': 'images/original.' + format, 'bbox': None}
        assert location['page'] is None
        assert len(provider.requests) == 1
    with Session(world[2]) as session:
        assert session.scalar(select(ParsingAttempt)).parser == engine
        assert all(chunk.active_revision_id is None and chunk.confirmed_revision_id is None
                   for chunk in session.scalars(select(Chunk)))
        source = session.scalar(select(SourceFile))
        assert world[1].objects[source.object_key] == content
    assert remote.creates == remote.uploads == remote.polls == remote.downloads == 0


@pytest.mark.parametrize('engine', ['builtin', 'lightweight'])
@pytest.mark.parametrize('text,status,code', [
    ('No text content.', 200, 'no_text_content'),
    ('', 200, 'vision_invalid_output'),
    ('unused', 401, 'vision_authentication_failed'),
    ('unused', 429, 'vision_rate_limited'),
])
def test_empty_and_failure_keep_original_without_blank_drafts_and_retry_same_engine(world, monkeypatch, engine, text, status, code):
    with vision_server(text, status) as provider:
        doc, step, runner, remote, content = prepare_image(world, monkeypatch, provider, engine, 'png')
        tick(world, step, runner)
        state = task(world, doc)
        assert state['status'] == 'failed' and state['error_code'] == code
        if code == 'no_text_content':
            assert state['error_message'] == '已完成识别，未发现可提取文字'
        assert world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['total'] == 0
        with Session(world[2]) as session:
            source = session.scalar(select(SourceFile))
            assert world[1].objects[source.object_key] == content
        provider.text, provider.status = '同一原图重试的文字', 200
        retry = world[0].post('/api/v1/documents/' + doc['id'] + '/parsing/retry')
        assert retry.status_code == 200, retry.text
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'awaiting_review'
        with Session(world[2]) as session:
            assert {attempt.parser for attempt in session.scalars(select(ParsingAttempt))} == {engine}
        assert len(provider.requests) == 2
    assert remote.creates == remote.uploads == 0


def test_only_failed_recognition_queues_automatic_same_engine_retry(world, monkeypatch):
    with vision_server('', 200) as provider:
        doc, step, runner, remote, _ = prepare_image(world, monkeypatch, provider, 'builtin', 'jpg')
        world[4].parser_retry_limit = 1
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'queued'
        assert task(world, doc)['error_code'] == 'vision_invalid_output'
        provider.text = 'No text content.'
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'failed'
        assert task(world, doc)['error_code'] == 'no_text_content'
        assert len(provider.requests) == 2
    assert remote.creates == 0


def test_live_verified_image_combinations_open_with_complete_configuration(world):
    for configured in (False, True):
        if configured:
            world[4].vision_model_base_url = 'https://vision.example/v1'
            world[4].vision_model_name = 'model'
            world[4].vision_model_api_key = 'fake-key'
        capabilities = world[0].get('/api/v1/upload-capabilities').json()
        for format in ('png', 'jpg'):
            item = next(item for item in capabilities['formats'] if item['format'] == format)
            assert item['default_engine'] == 'mineru_cloud'
            for engine in ('builtin', 'lightweight'):
                state = formats.combination(format, engine, world[4])
                assert state.declared and state.verified and state.available is configured
                entry = next(entry for entry in item['engines'] if entry['engine'] == engine)
                assert entry['available'] is configured
                assert entry['reason'] is None if configured else '视觉' in entry['reason']
        response = upload(world, files=[('a.png', image_bytes())], mineru_mode=None,
                          parser_overrides={'png': 'builtin'})
        assert response.status_code == (201 if configured else 422)


def test_verified_test_combination_reports_missing_vision_config(world, monkeypatch):
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    for engine in ('builtin', 'lightweight'):
        formats.register_verified(engine, ('png', 'jpg'), availability=availability)
    capabilities = world[0].get('/api/v1/upload-capabilities').json()
    for item in capabilities['formats']:
        if item['format'] in {'png', 'jpg'}:
            for engine in item['engines']:
                if engine['engine'] in {'builtin', 'lightweight'}:
                    assert not engine['available'] and 'vision_model_base_url' in engine['reason']
