"""Fixture registration, real child decode/HTTP OCR; SQLite/FakeStore only."""
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.processing.engines.builtin.extended_images import FORMAT_HANDLERS, availability
from app.processing.formats.probes import extended_images
from app.processing.normalization.output import deserialize_output
from app.processing.normalization.source_manifest import load_source_manifest, verify_source_manifest
from support.documents import upload, FakeStore
from support.parsing import Provider, task, tick
from support.vision import vision_server
from support.chat35_images import FixtureEngine

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F2'


@pytest.fixture
def world(tmp_path):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from app.core.config import Settings
    from app.db.base import Base
    from app.main import create_app
    database = tmp_path / 'f2.sqlite3'
    settings = Settings(_env_file=None,
        database_url=f'sqlite+aiosqlite:///{database.as_posix()}',
        outbox_dispatch_enabled=False, redis_url='redis://127.0.0.1:1/0',
        upload_max_file_bytes=2000000, upload_max_batch_bytes=4000000)
    engine = create_engine(f'sqlite+pysqlite:///{database.as_posix()}')
    Base.metadata.create_all(engine)
    app = create_app(settings)
    with TestClient(app) as client:
        from support.accounts import login_admin
        login_admin(client)
        store = FakeStore()
        app.state.object_store.close()
        app.state.object_store = store
        kb = client.post('/api/v1/knowledge-bases', json={'name': 'F2 synthetic'}).json()
        yield client, store, engine, kb['id'], settings
    engine.dispose()


@pytest.fixture
def registration(monkeypatch):
    from app.processing.engines import registry as engines
    from app.processing.formats import registry as formats
    from app.processing.formats.probes import PROBES
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    verified, previous = formats._verified['builtin'], formats._checks['builtin']
    checks = {fmt: previous[fmt] if isinstance(previous, dict) else previous for fmt in verified}
    formats.register_verified('builtin', verified | FORMAT_HANDLERS.keys(),
        availability={**checks, **dict.fromkeys(FORMAT_HANDLERS, availability)})
    monkeypatch.setitem(engines.ENGINES, 'builtin', lambda settings, **kwargs: FixtureEngine(settings))
    for fmt in FORMAT_HANDLERS:
        monkeypatch.setitem(PROBES, fmt, getattr(extended_images, 'validate_' + fmt))


def setup(world, endpoint):
    settings = world[4]
    settings.upload_max_file_bytes = 2000000
    settings.upload_max_batch_bytes = 4000000
    settings.vision_model_base_url = endpoint
    settings.vision_model_name = 'synthetic-test-only'
    settings.vision_model_api_key = 'test-only'
    store = world[1]
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)


@pytest.mark.parametrize('filename,format,pages', [
    ('animated.gif', 'gif', 1), ('two-pages.tiff', 'tiff', 2),
    ('text.bmp', 'bmp', 1), ('text.webp', 'webp', 1)])
def test_upload_child_ocr_replay_draft_and_source_identity(world, registration, filename, format, pages):
    with vision_server('Synthetic OCR pipeline 1234') as provider:
        setup(world, provider.base_url)
        data = (ROOT / filename).read_bytes()
        response = upload(world, files=[(filename, data)], mineru_mode=None)
        assert response.status_code == 201, response.text
        doc = response.json()['documents'][0]
        assert doc['sha256'] == sha256(data).hexdigest() and doc['format'] == format
        engine = world[2]
        with Session(engine) as session:
            step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
        epoch = claim_step(engine, step, 'accept', 60)
        assert finish_acceptance(engine, step, 'accept', epoch, queue_parser=True)
        with Session(engine) as session:
            step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']),
                TaskStep.kind == 'parse_document'))
        remote = Provider()
        tick(world, step, ParserRunner(engine, world[4], world[1], remote))
        state = task(world, doc)
        assert state['status'] == 'awaiting_review', json.dumps(state, ensure_ascii=False)
        assert len(provider.requests) == pages
        assert remote.creates == remote.uploads == remote.polls == remote.downloads == 0
    client = world[0]
    url = '/api/v1/documents/' + doc['id']
    artifacts = {a['name']: a for a in client.get(url + '/parsing').json()['artifacts']}
    envelope = client.get(url + '/artifacts/' + artifacts['__parsed_output.json']['id']).json()
    replay = deserialize_output(json.dumps(envelope).encode('utf-8'))
    saved_original = replay.artifacts['source-original.bin']
    assert saved_original == data
    assert (replay.raw_artifact.extension, replay.raw_artifact.media_type) == ('json', 'application/json')
    assert json.loads(replay.raw_artifact.data)['format'] == format
    assert 'files/source-original.bin' in artifacts
    assert client.get(url + '/artifacts/' + artifacts['files/source-original.bin']['id']).content == saved_original
    manifest = load_source_manifest(replay.artifacts['source-manifest.json'])
    verify_source_manifest(manifest, original_data=saved_original, derived_data=replay.resources,
        original_page_count=2 if format in {'gif', 'tiff'} else 1,
        locators=[s['locator'] for s in envelope['segments'] + envelope['units']])
    assert client.get('/api/v1/files/' + doc['source_file_id']).content == data
    chunks = client.get(url + '/chunks?limit=100').json()['items']
    assert chunks and any(c['source_locations'] for c in chunks)
    assert all(loc['locator']['kind'] == 'image' and loc['page'] is None
               for c in chunks for loc in c['source_locations'])


@pytest.mark.parametrize('format', ['gif', 'bmp', 'tiff', 'webp'])
def test_spoofed_upload_is_rejected(world, registration, format):
    setup(world, 'http://synthetic.invalid/v1')
    result = upload(world, files=[('spoof.' + format, b'not an image')], mineru_mode=None)
    assert result.status_code == 422
