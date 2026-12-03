"""RS-1 real-engine upload, private preview, diagnostics and attempt/replay regressions."""
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.documents.models import Document
from app.modules.ingestion.models import ParsingArtifact, ProcessingGeneration
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import ProcessingTask, TaskStep
from support.documents import upload, world
from support.generations import request_rebuild
from support.parsing import task, tick

ROOT = Path(__file__).resolve().parents[3] / 'test-data'
MD = (ROOT / 'md/01-equipment-record.md').read_bytes()
PNG = (ROOT / 'png/01-equipment-inspection.png').read_bytes()
NAME = '01-equipment-inspection.png'
REFERENCE = '![设备巡检记录与区域示意](../png/' + NAME + ')'
ENGINES = ['lightweight', 'builtin', 'markitdown']


@pytest.fixture(autouse=True)
def image_upload_capability(world, monkeypatch):
    # Real image originals can be uploaded without claiming a live OCR verdict.
    from app.processing.formats import registry
    from app.integrations.models.vision import availability
    monkeypatch.setattr(registry, '_verified', dict(registry._verified))
    monkeypatch.setattr(registry, '_checks', dict(registry._checks))
    registry.register_verified('builtin', registry._verified['builtin'] | {'png', 'jpg'}, availability=availability)


def start(world, parser, files=None):
    client, store, engine, _, settings = world
    settings.upload_max_file_bytes = 4 * 1024 * 1024
    settings.upload_max_batch_bytes = 12 * 1024 * 1024
    settings.vision_model_base_url = 'http://127.0.0.1:1/v1'
    settings.vision_model_api_key = 'test-only'
    settings.vision_model_name = 'test-only'
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    response = upload(world, files=files or [('record.md', MD)], mineru_mode=None,
        parser_overrides={'markdown': parser, **({'png': 'builtin'} if files and len(files) > 1 else {})}, allow_duplicates=True)
    assert response.status_code == 201, response.text
    docs = response.json()['documents']
    doc = docs[0]
    with Session(engine) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, source_step, 'accept', 60)
    assert finish_acceptance(engine, source_step, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']),
                                                     TaskStep.kind == 'parse_document'))
    return docs, step, ParserRunner(engine, settings, store)


def generation(world, doc):
    result = world[0].get('/api/v1/documents/' + doc['id'] + '/generations')
    assert result.status_code == 200, result.text
    return next(g for g in result.json() if g['is_current'])


def parsed(world, doc):
    g = generation(world, doc)
    with Session(world[2]) as session:
        item = session.scalar(select(ParsingArtifact).where(
            ParsingArtifact.attempt_id == UUID(g['attempt_id']),
            ParsingArtifact.name == 'generations/' + g['id'] + '/parsed_document.json'))
        key = item.object_key
    import json
    return json.loads(world[1].objects[key])


def assert_ready(world, doc):
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    g = generation(world, doc)
    assert g['diagnostics']['parse_outcome'] == 'succeeded'
    assert all(s['status'] != 'failed' for s in g['diagnostics']['segments'])
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items']
    assert chunks and all(not c['searchable'] and c['confirmed_revision_id'] is None for c in chunks)
    return g


@pytest.mark.parametrize('parser', ENGINES)
def test_markdown_alone_preserves_original_reference_and_only_warns(world, parser):
    docs, step, runner = start(world, parser)
    tick(world, step, runner)
    g = assert_ready(world, docs[0])
    diagnostic = next(d for d in parsed(world, docs[0])['diagnostics'] if d['code'] == 'resource_missing')
    assert diagnostic['details'] == {'binding': 'same_upload_batch',
        'reference': '../png/' + NAME, 'filename': NAME, 'matches': 0}
    assert REFERENCE in parsed(world, docs[0])['markdown']
    assert g['resources'][0]['state'] == 'missing' and g['resources'][0]['url'] is None


@pytest.mark.parametrize('parser', ENGINES)
@pytest.mark.parametrize('image_state', ['queued', 'failed'])
def test_same_batch_original_binds_before_or_despite_image_parse_failure(world, parser, image_state):
    docs, step, runner = start(world, parser, [('record.md', MD), (NAME, PNG)])
    with Session(world[2]) as session, session.begin():
        image_task = session.get(ProcessingTask, UUID(docs[1]['task']['id']))
        if image_state == 'failed':
            image_task.status, image_task.stage, image_task.error_code = 'failed', 'failed', 'recognition_failed'
    tick(world, step, runner)
    g = assert_ready(world, docs[0])
    assert not any(d['code'] in {'resource_missing', 'resource_ambiguous'} for d in parsed(world, docs[0])['diagnostics'])
    resource = g['resources'][0]
    assert resource['state'] == 'stored' and resource['reference'].startswith('resource://')
    assert resource['reference'] in parsed(world, docs[0])['markdown']
    response = world[0].get(resource['url'])
    assert response.status_code == 200 and response.content == PNG
    assert task(world, docs[1])['status'] == image_state
    assert world[0].get('/api/v1/files/' + docs[1]['source_file_id']).content == PNG
    with Session(world[2]) as session:
        assert len(session.scalars(select(Document)).all()) == 2
        assert len(session.scalars(select(ProcessingGeneration)).all()) == 1


@pytest.mark.parametrize('parser', ENGINES)
def test_duplicate_filename_warns_and_retains_original_reference(world, parser):
    docs, step, runner = start(world, parser, [('record.md', MD), (NAME, PNG), (NAME, PNG)])
    tick(world, step, runner)
    g = assert_ready(world, docs[0])
    diagnostic = next(d for d in parsed(world, docs[0])['diagnostics'] if d['code'] == 'resource_ambiguous')
    assert diagnostic['details']['matches'] == 2
    assert REFERENCE in parsed(world, docs[0])['markdown']
    assert all(r['url'] is None for r in g['resources'])


@pytest.mark.parametrize('parser', ENGINES)
def test_other_batch_and_filename_case_do_not_match(world, parser):
    docs, step, runner = start(world, parser, [('record.md', MD), (NAME.upper(), PNG)])
    other = upload(world, files=[(NAME, PNG)], mineru_mode=None, parser_overrides={'png': 'builtin'}, allow_duplicates=True)
    assert other.status_code == 201, other.text
    tick(world, step, runner)
    g = assert_ready(world, docs[0])
    assert any(d['code'] == 'resource_missing' for d in parsed(world, docs[0])['diagnostics'])
    assert REFERENCE in parsed(world, docs[0])['markdown']


@pytest.mark.parametrize('replacement', ['builtin', 'markitdown'])
def test_engine_reselection_rebinds_and_rebuild_replays_saved_resources(world, replacement, monkeypatch):
    docs, step, runner = start(world, 'lightweight', [('record.md', MD), (NAME, PNG)])
    doc = docs[0]
    tick(world, step, runner)
    first = assert_ready(world, doc)
    base = '/api/v1/documents/' + doc['id']
    response = world[0].post(base + '/parsing/reselect', json={
        'engine': replacement, 'expected_attempt_id': first['attempt_id']})
    assert response.status_code == 200, response.text
    current = world[0].get(base + '/parsing').json()
    tick(world, UUID(current['step_id']), runner)
    second = assert_ready(world, doc)
    assert second['attempt_id'] != first['attempt_id']
    assert world[0].get(second['resources'][0]['url']).content == PNG
    _, rebuilt = request_rebuild(world, doc)
    def no_original(info):
        raise AssertionError('saved-output rebuild must not read batch originals')
    monkeypatch.setattr(runner, '_read_source', no_original)
    tick(world, UUID(rebuilt['step_id']), runner)
    replay = assert_ready(world, doc)
    assert world[0].get(replay['resources'][0]['url']).content == PNG
    assert world[0].get(first['resources'][0]['url']).content == PNG


@pytest.mark.parametrize('parser', ENGINES)
@pytest.mark.parametrize('failure', ['missing', 's3', 'transport'])
def test_missing_stored_original_does_not_block_markdown(world, parser, failure, monkeypatch):
    from app.modules.documents.models import SourceFile
    docs, step, runner = start(world, parser, [('record.md', MD), (NAME, PNG)])
    with Session(world[2]) as session:
        source = session.scalar(select(SourceFile).where(SourceFile.document_id == UUID(docs[1]['id'])))
        key = source.object_key
    if failure == 'missing':
        del world[1].objects[key]
    else:
        from minio.error import S3Error
        from urllib3.exceptions import HTTPError
        original_open = world[1].open
        def broken(bucket, object_key, offset, length):
            if object_key == key:
                if failure == 'transport':
                    raise HTTPError('private storage unavailable')
                raise S3Error('NoSuchKey', 'private storage unavailable', 'original', 'r', 'h', None)
            return original_open(bucket, object_key, offset, length)
        monkeypatch.setattr(world[1], 'open', broken)
    tick(world, step, runner)
    assert_ready(world, docs[0])
    result = parsed(world, docs[0])
    assert REFERENCE in result['markdown']
    assert any(d['code'] == 'resource_missing' for d in result['diagnostics'])
