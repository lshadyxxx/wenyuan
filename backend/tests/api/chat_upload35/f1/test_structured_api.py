"""Fixture-only registration; real probes/parsers/subprocesses, SQLite and FakeStore."""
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
from app.processing.engines.lightweight.structured import FORMAT_HANDLERS, availability
from app.processing.formats.probes.structured_text import validate_xml, validate_yaml, validate_log
from support.documents import upload, world
from support.parsing import Provider, task, tick

FIXTURES = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F1'
MANIFEST = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))
GOOD = [s for s in MANIFEST['samples'] if not s.get('reject')]


@pytest.fixture
def f1_registration(monkeypatch):
    from app.processing.engines import registry as engines
    from app.processing.formats import registry as formats
    from app.processing.formats.probes import PROBES
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    verified = formats._verified['lightweight']
    previous = formats._checks['lightweight']
    checks = {fmt: previous[fmt] if isinstance(previous, dict) else previous for fmt in verified}
    formats.register_verified('lightweight', verified | FORMAT_HANDLERS.keys(),
        availability={**checks, **dict.fromkeys(FORMAT_HANDLERS, availability)})
    local = LocalParserEngine(Settings(_env_file=None))
    local.name = 'lightweight'
    local.handlers = FORMAT_HANDLERS
    def fixture_engine(settings, **kwargs):
        local.settings = settings
        return local
    monkeypatch.setitem(engines.ENGINES, 'lightweight', fixture_engine)
    for fmt, probe in {'xml': validate_xml, 'yaml': validate_yaml, 'log': validate_log}.items():
        monkeypatch.setitem(PROBES, fmt, probe)


@pytest.mark.parametrize('sample', GOOD, ids=lambda s: s['file'])
def test_fixture_registered_upload_real_child_parse_to_raw_and_draft_sources(world, f1_registration, sample):
    client, store, engine, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    content = (FIXTURES / sample['file']).read_bytes()
    response = upload(world, files=[(sample['file'], content)], mineru_mode=None)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    assert doc['format'] == sample['format'] and doc['page_count'] is None
    assert doc['sha256'] == sample['sha256']
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, step, 'accept', 60)
    assert finish_acceptance(engine, step, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(
            TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider()
    tick(world, step, ParserRunner(engine, settings, store, provider))
    state = task(world, doc)
    assert state['status'] == 'awaiting_review', json.dumps(state, ensure_ascii=False)
    assert state['source_page_count'] is state['parsed_pages'] is None
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0
    url = '/api/v1/documents/' + doc['id']
    parsing = client.get(url + '/parsing').json()
    artifacts = {a['name']: a for a in parsing['artifacts']}
    envelope = client.get(url + '/artifacts/' + artifacts['__parsed_output.json']['id']).json()
    assert base64.b64decode(envelope['raw_artifact']['data']) == content
    raw = artifacts['__raw_result.' + sample['format']]
    assert client.get(url + '/artifacts/' + raw['id']).content == content
    assert client.get('/api/v1/files/' + doc['source_file_id']).content == content
    generation = client.get(url + '/generations').json()[0]
    name = 'generations/' + generation['id'] + '/parsed_document.json'
    processed = client.get(url + '/artifacts/' + artifacts[name]['id']).json()
    assert processed['parse_outcome'] == 'succeeded' and processed['resources'] == []
    assert all(s['locator']['kind'] == 'line' for s in processed['segments'])
    assert all(value in unescape(processed['markdown']) for value in sample['expected'])
    assert ('encoding_fallback' in processed['warnings']) == (sample['encoding'] == 'gb18030')
    chunks = client.get(url + '/chunks?limit=100').json()['items']
    assert chunks and any(c['source_locations'] for c in chunks)
    assert all(not c['searchable'] for c in chunks)
    for chunk in chunks:
        assert all(loc['page'] is None and loc['locator']['kind'] == 'line'
                   for loc in chunk['source_locations'])


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('reject')], ids=lambda s: s['file'])
def test_fixture_registered_bad_content_rejected_before_document_creation(world, f1_registration, sample):
    result = upload(world, files=[(sample['file'], (FIXTURES / sample['file']).read_bytes())], mineru_mode=None)
    assert result.status_code == 422, result.text
    with Session(world[2]) as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 0
