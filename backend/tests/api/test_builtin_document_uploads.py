"""Real EN-2 handlers through upload probes and the local parser subprocess."""
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.documents.models import Document
from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.processing.engines.builtin import availability
from app.processing.formats import combination
from support.documents import upload, world
from support.parsing import Provider, task, tick

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize('extension,directory,format,override', [
    ('docx', 'docx', 'docx', {}), ('html', 'html', 'html', {}),
    ('htm', 'html', 'html', {}), ('md', 'md', 'markdown', {'markdown': 'builtin'})])
def test_builtin_real_upload_to_unapproved_drafts(world, extension, directory, format, override):
    client, store, engine, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 3 * 1024 * 1024
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    sample = next((ROOT / 'test-data' / directory).glob('*.' + directory))
    response = upload(world, files=[('record.' + extension, sample.read_bytes())],
                      mineru_mode=None, parser_overrides=override)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    assert doc['parser']['engine'] == 'builtin' and doc['format'] == format and doc['page_count'] is None
    with Session(engine) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, source_step, 'accept', 60)
    assert finish_acceptance(engine, source_step, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider()
    tick(world, step, ParserRunner(engine, settings, store, provider))
    state = task(world, doc)
    assert state['status'] == 'awaiting_review', state
    assert state['parsed_pages'] is None and state['mineru_mode'] is None
    details = client.get('/api/v1/documents/' + doc['id'] + '/parsing').json()
    assert details['parser'] == 'builtin' and details['remote_batch_id'] is None
    artifacts = {a['name']: a for a in details['artifacts']}
    raw_name = '__raw_result.' + ('md' if format == 'markdown' else format)
    assert raw_name in artifacts and '__parsed_output.json' in artifacts
    raw = client.get('/api/v1/documents/' + doc['id'] + '/artifacts/' + artifacts[raw_name]['id'])
    assert raw.content == sample.read_bytes()
    chunks = client.get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items']
    assert chunks and '2514.00' in ' '.join(c['content'] for c in chunks)
    locators = [loc for c in chunks for loc in c['source_locations']]
    assert locators and all(loc['page'] is None for loc in locators)
    assert {loc['locator']['kind'] for loc in locators} == ({'line'} if format == 'markdown' else {'block'})
    if format != 'markdown':
        assert any(name.startswith('files/images/') for name in artifacts)
    with Session(engine) as session:
        assert session.scalar(select(ParsingAttempt)).parser == 'builtin'
        assert session.scalar(select(Document)).page_count is None
        assert all(c.active_revision_id is None and c.confirmed_revision_id is None for c in session.scalars(select(Chunk)))
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0


def test_builtin_dependencies_control_verified_capability(world, monkeypatch):
    from app.processing.engines import builtin
    from app.processing.formats import BY_FORMAT
    settings = world[4]
    assert BY_FORMAT['docx'].default_engine == BY_FORMAT['html'].default_engine == 'builtin'
    assert BY_FORMAT['markdown'].default_engine == 'lightweight'
    for format in ('docx', 'html', 'markdown'):
        state = combination(format, 'builtin', settings)
        assert state.verified and state.available
    monkeypatch.setattr(builtin, 'find_spec', lambda name: None)
    assert 'beautifulsoup4' in availability(settings)
    for format in ('docx', 'html', 'markdown'):
        state = combination(format, 'builtin', settings)
        assert state.verified and not state.available and 'beautifulsoup4' in state.reason
