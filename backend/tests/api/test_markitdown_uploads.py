"""EN-4 real upload -> local dependency -> unapproved drafts -> source smoke."""
import hashlib
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.ingestion.models import ParsingAttempt, ProcessingGeneration
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from support.documents import upload, world
from support.generations import request_rebuild
from support.parsing import Provider, task, tick

ROOT = Path(__file__).resolve().parents[3] / 'test-data'
CASES = [
    ('pptx', 'pptx/01-equipment-briefing.pptx', 'slide', '2514.00'),
    ('pptx', 'pptx/02-speaker-notes.pptx', 'slide', 'EN4-NOTES-001'),
    ('pdf', 'pdf/01-table-parsing-text.pdf', 'page', '15366.00'),
    ('docx', 'docx/01-equipment-record.docx', 'block', '2514.00'),
    ('xlsx', 'xlsx/01-procurement-items.xlsx', 'sheet_row', '00123'),
    ('csv', 'csv/01-procurement-items.csv', 'sheet_row', 'MAT-001'),
    ('markdown', 'md/01-equipment-record.md', 'line', '2514.00'),
]


def start(world, format, name, *, data=None):
    client, store, engine, _, settings = world
    settings.upload_max_file_bytes = 4 * 1024 * 1024
    settings.upload_max_batch_bytes = 8 * 1024 * 1024
    settings.mineru_base_url = settings.mineru_api_key = ''
    path = ROOT / name
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    result = upload(world, files=[(path.name, path.read_bytes() if data is None else data)], mineru_mode=None,
        parser_overrides={} if format == 'pptx' else {format: 'markitdown'})
    assert result.status_code == 201, result.text
    doc = result.json()['documents'][0]
    with Session(engine) as session:
        acceptance = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, acceptance, 'accept', 60)
    assert finish_acceptance(engine, acceptance, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    runner = ParserRunner(engine, settings, store, provider)
    return doc, step, provider, runner


@pytest.mark.parametrize('format,name,kind,needle', CASES)
def test_real_upload_parse_draft_source_smoke(world, monkeypatch, format, name, kind, needle):
    client, store, engine, _, settings = world
    doc, step, provider, runner = start(world, format, name)
    tick(world, step, runner)
    state = task(world, doc)
    assert state['status'] == 'awaiting_review', state
    url = '/api/v1/documents/' + doc['id']
    details = client.get(url + '/parsing').json()
    assert details['parser'] == 'markitdown' and details['remote_batch_id'] is None
    assert details['mineru_mode'] is None
    names = {item['name'] for item in details['artifacts']}
    assert '__raw_result.json' in names and '__parsed_output.json' in names
    raw = next(item for item in details['artifacts'] if item['name'] == '__raw_result.json')
    evidence = client.get(url + '/artifacts/' + raw['id'])
    assert evidence.status_code == 200 and evidence.json()['engine'] == 'markitdown'
    page = client.get(url + '/chunks').json()
    assert page['total'] and all(item['active_revision_id'] is None for item in page['items'])
    text = '\n'.join(item['content'] for item in page['items'])
    assert needle in (text.replace(',', '') if format == 'pdf' else text)
    locations = [loc for item in page['items'] for loc in item['source_locations']]
    assert locations and all(loc['locator']['kind'] == kind for loc in locations)
    if format != 'pdf': assert all(loc['page'] is None for loc in locations)
    original = client.get('/api/v1/files/' + doc['source_file_id'], params={'version': doc['sha256']})
    assert original.status_code == 200
    assert hashlib.sha256(original.content).hexdigest() == doc['sha256']
    assert original.content == (ROOT / name).read_bytes()
    with Session(engine) as session:
        chunks = session.scalars(select(Chunk)).all()
        assert chunks and all(c.active_revision_id is None and c.confirmed_revision_id is None for c in chunks)
        attempt = session.scalar(select(ParsingAttempt))
        assert attempt.parser == 'markitdown'
        generation = session.scalar(select(ProcessingGeneration))
        assert generation.diagnostics['parse_outcome'] == 'succeeded'
        assert generation.diagnostics['segments']
        if format == 'pptx':
            assert {s['locator']['slide'] for s in generation.diagnostics['segments']} == {1, 2, 3}
            if '02-' in name:
                assert '演讲者备注' in text and 'EN4-NOTES-003' in text
                assert {loc['locator']['slide'] for loc in locations if loc['locator']['part'] == 'notes'} == {1, 3}
            else:
                assert '演讲者备注' not in text and not any(loc['locator']['part'] == 'notes' for loc in locations)
            assert generation.resources and all(r['state'] == 'stored' for r in generation.resources)
            assert generation.resources[0]['source_locations']
        if format == 'xlsx': assert '2514.00' in text
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0
    if format == 'pptx' and '02-' in name:
        from app.processing.engines.markitdown import MarkItDownEngine
        def no_reparse(self, source):
            raise AssertionError('rebuild must replay saved output')
        monkeypatch.setattr(MarkItDownEngine, 'parse', no_reparse)
        rebuild_url, generation = request_rebuild(world, doc)
        tick(world, UUID(generation['step_id']), runner)
        assert task(world, doc)['status'] == 'awaiting_review'
        replayed = '\n'.join(i['content'] for i in client.get(rebuild_url + '/chunks').json()['items'])
        assert 'EN4-NOTES-001' in replayed and 'EN4-NOTES-003' in replayed


def test_verified_capabilities_are_open_without_mineru_credentials(world):
    settings = world[4]
    settings.mineru_base_url = settings.mineru_api_key = ''
    result = world[0].get('/api/v1/upload-capabilities').json()
    enabled = {item['format'] for item in result['formats'] for engine in item['engines']
               if engine['engine'] == 'markitdown' and engine['available']}
    assert enabled == {'pptx', 'pdf', 'docx', 'xlsx', 'csv', 'markdown'}
    pptx = next(f for f in result['formats'] if f['format'] == 'pptx')
    assert pptx['default_engine'] == 'markitdown' and result['parsing_available']


def test_one_slide_failure_persists_partial_drafts_with_failed_segment(world):
    from app.processing.engines.markitdown.common import archive_files, package, xml, xml_bytes
    from app.processing.engines.markitdown.pptx import A
    files = archive_files((ROOT / 'pptx/02-speaker-notes.pptx').read_bytes(), world[4])
    slide = xml(files['ppt/slides/slide2.xml'])
    offset = slide.find('.//' + A + 'off')
    assert offset is not None
    offset.set('x', 'invalid-coordinate')
    data = package(files, {'ppt/slides/slide2.xml': xml_bytes(slide)})
    doc, step, provider, runner = start(world, 'pptx', 'pptx/02-speaker-notes.pptx', data=data)
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    with Session(world[2]) as session:
        generation = session.scalar(select(ProcessingGeneration))
        assert generation.diagnostics['parse_outcome'] == 'partially_succeeded'
        failures = [s for s in generation.diagnostics['segments'] if s['status'] == 'failed']
        assert failures == [{'locator': {'kind': 'slide', 'slide': 2, 'part': 'visible'},
                             'status': 'failed', 'error_code': 'parser_local_failed'}]
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items']
    assert any('EN4-NOTES-001' in item['content'] for item in chunks)
    assert any('EN4-NOTES-003' in item['content'] for item in chunks)
    assert all(item['confirmed_revision_id'] is None and item['active_revision_id'] is None for item in chunks)
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0
