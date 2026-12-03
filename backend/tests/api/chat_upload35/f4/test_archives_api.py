"""Scoped registration, SQLite/FakeStore API fixtures, real probe/parser children."""
import base64
from html import unescape
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.documents.models import Document
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.processing.engines import LocalParserEngine
from app.processing.engines.builtin.archives import FORMAT_HANDLERS, availability
from app.processing.formats.probes.archives import validate_epub, validate_mhtml, validate_xmind
from app.processing.normalization.source_manifest import load_source_manifest, verify_source_manifest
from support.documents import upload, world
from support.parsing import Provider, task, tick

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F4'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
GOOD = [s for s in MANIFEST['samples'] if not s.get('reject') and not s.get('empty')]


@pytest.fixture
def f4_registration(monkeypatch):
    from app.processing.engines import registry as engines
    from app.processing.formats import registry as formats
    from app.processing.formats.probes import PROBES
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    verified, previous = formats._verified['builtin'], formats._checks['builtin']
    checks = {fmt: previous[fmt] if isinstance(previous, dict) else previous for fmt in verified}
    formats.register_verified('builtin', verified | FORMAT_HANDLERS.keys(),
        availability={**checks, **dict.fromkeys(FORMAT_HANDLERS, availability)})
    local = LocalParserEngine(Settings(_env_file=None))
    local.name, local.handlers = 'builtin', FORMAT_HANDLERS
    def fixture_engine(settings, **kwargs):
        local.settings = settings
        return local
    monkeypatch.setitem(engines.ENGINES, 'builtin', fixture_engine)
    for fmt, probe in {'epub': validate_epub, 'mhtml': validate_mhtml, 'xmind': validate_xmind}.items():
        monkeypatch.setitem(PROBES, fmt, probe)


def run_upload(world, sample):
    client, store, engine, _, settings = world
    settings.upload_max_file_bytes = 2000000
    settings.upload_max_batch_bytes = 6000000
    settings.mineru_base_url = settings.mineru_api_key = ''
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    content = (ROOT / sample['file']).read_bytes()
    response = upload(world, files=[(sample['file'], content)], mineru_mode=None)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, step, 'accept', 60)
    assert finish_acceptance(engine, step, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider()
    tick(world, step, ParserRunner(engine, settings, store, provider))
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0
    return doc, content


@pytest.mark.parametrize('sample', GOOD, ids=lambda s: s['file'])
def test_fixture_api_upload_real_parse_source_hash_members_resources_and_drafts(world, f4_registration, sample):
    client, store, engine, _, settings = world
    doc, content = run_upload(world, sample)
    state = task(world, doc)
    assert state['status'] == 'awaiting_review', json.dumps(state, ensure_ascii=False)
    assert doc['format'] == sample['format'] and doc['page_count'] is None
    assert doc['sha256'] == sample['sha256']
    assert state['source_page_count'] is state['parsed_pages'] is None
    url = '/api/v1/documents/' + doc['id']
    artifacts = {a['name']: a for a in client.get(url + '/parsing').json()['artifacts']}
    envelope = client.get(url + '/artifacts/' + artifacts['__parsed_output.json']['id']).json()
    assert base64.b64decode(envelope['raw_artifact']['data']) == content
    assert client.get(url + '/artifacts/' + artifacts['__raw_result.' + sample['format']]['id']).content == content
    assert client.get('/api/v1/files/' + doc['source_file_id']).content == content
    decoded = {name: base64.b64decode(value) for category in ('resources','artifacts') for name,value in envelope[category].items()}
    manifest = load_source_manifest(decoded['source-manifest.json'])
    verify_source_manifest(manifest, original_data=content, derived_data=decoded, member_data=decoded,
        locators=[item['locator'] for category in ('units','segments') for item in envelope[category]])
    generation = client.get(url + '/generations').json()[0]
    name = 'generations/' + generation['id'] + '/parsed_document.json'
    processed = client.get(url + '/artifacts/' + artifacts[name]['id']).json()
    assert processed['parse_outcome'] == 'succeeded'
    assert all(value in unescape(processed['markdown']) for value in sample['expected'])
    assert processed['resources'] and all(r['state'] == 'stored' for r in processed['resources'])
    assert all(s['locator']['kind'] != 'page' for s in processed['segments'])
    chunks = client.get(url + '/chunks?limit=100').json()['items']
    assert chunks and any(chunk['source_locations'] for chunk in chunks)
    assert all(not chunk['searchable'] for chunk in chunks)
    for chunk in chunks:
        assert all(location['page'] is None and location['locator']['kind'] != 'page' for location in chunk['source_locations'])


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('reject')], ids=lambda s:s['file'])
def test_fixture_api_hostile_rejected_before_document_creation(world, f4_registration, sample):
    world[4].upload_max_file_bytes = 2000000
    result = upload(world, files=[(sample['file'], (ROOT/sample['file']).read_bytes())], mineru_mode=None)
    assert result.status_code == 422, result.text
    assert sample['reject'] in result.text
    with Session(world[2]) as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 0


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('empty')], ids=lambda s:s['file'])
def test_fixture_api_empty_is_no_text_not_corruption(world, f4_registration, sample):
    doc, content = run_upload(world,sample)
    state = task(world,doc)
    assert state['status'] == 'failed', json.dumps(state,ensure_ascii=False)
    assert 'no_text_content' in json.dumps(state)
