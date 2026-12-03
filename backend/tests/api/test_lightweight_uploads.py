"""EN-1 real probes + LightweightEngine + killable worker + draft/source API."""
import base64
from io import BytesIO
import json
from pathlib import Path
from uuid import UUID

from PIL import Image
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from support.documents import upload, world
from support.parsing import Provider, task, tick

FIXTURES = Path(__file__).resolve().parents[3] / 'test-data'
SAMPLES = [
    ('txt', 'txt/01-equipment-record.txt', 'txt', 'line'),
    ('md', 'md/01-equipment-record.md', 'markdown', 'line'),
    ('markdown', 'md/01-equipment-record.md', 'markdown', 'line'),
    ('csv', 'csv/01-procurement-items.csv', 'csv', 'sheet_row'),
    ('json', 'json/01-equipment-record.json', 'json', 'json_path'),
]


def start_parse(world, filename, content):
    client, store, engine, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 3 * 1024 * 1024
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    response = upload(world, files=[(filename, content)], mineru_mode=None)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    assert doc['parser']['engine'] == 'lightweight'
    assert doc['parser']['sources']['engine'] == 'system_default'
    assert doc['page_count'] is None
    with Session(engine) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, source_step, 'accept', 60)
    assert finish_acceptance(engine, source_step, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(
            TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider()
    runner = ParserRunner(engine, settings, store, provider)
    tick(world, step, runner)
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0
    return doc


def saved_output(world, doc):
    client = world[0]
    url = '/api/v1/documents/' + doc['id']
    parsing = client.get(url + '/parsing').json()
    assert parsing['parser'] == 'lightweight' and parsing['remote_batch_id'] is None
    assert parsing['wait_windows'] == []
    artifacts = {item['name']: item for item in parsing['artifacts']}
    envelope = client.get(url + '/artifacts/' + artifacts['__parsed_output.json']['id']).json()
    generation = client.get(url + '/generations').json()[0]
    name = 'generations/' + generation['id'] + '/parsed_document.json'
    processed = client.get(url + '/artifacts/' + artifacts[name]['id']).json()
    return envelope, processed, artifacts


@pytest.mark.parametrize('extension,sample,format,kind', SAMPLES)
def test_default_lightweight_fixture_upload_to_drafts_and_private_source(world, extension, sample, format, kind):
    data = (FIXTURES / sample).read_bytes()
    doc = start_parse(world, 'sample.' + extension, data)
    assert doc['format'] == format
    state = task(world, doc)
    assert state['status'] == 'awaiting_review', state
    assert state['parsed_pages'] is None and state['source_page_count'] is None
    envelope, processed, artifacts = saved_output(world, doc)
    assert processed['parse_outcome'] == 'succeeded'
    assert all(s['status'] != 'failed' for s in processed['segments'])
    assert {s['locator']['kind'] for s in processed['segments']} == {kind}
    expected_encoding = 'utf-8-sig' if format == 'csv' else 'utf-8'
    assert processed['diagnostics'][0]['details']['encoding'] == expected_encoding
    assert base64.b64decode(envelope['raw_artifact']['data']) == data
    raw_name = '__raw_result.' + ('md' if format == 'markdown' else format)
    url = '/api/v1/documents/' + doc['id']
    assert world[0].get(url + '/artifacts/' + artifacts[raw_name]['id']).content == data
    assert world[0].get('/api/v1/files/' + doc['source_file_id']).content == data
    chunks = world[0].get(url + '/chunks?limit=100').json()['items']
    assert chunks and all(not c['searchable'] for c in chunks)
    assert any(c['source_locations'] for c in chunks)
    for chunk in chunks:
        assert all(loc['page'] is None and loc['locator']['kind'] == kind for loc in chunk['source_locations'])
        if kind == 'sheet_row':
            assert all(loc['locator']['sheet'] == '' for loc in chunk['source_locations'])
    expected = json.loads((FIXTURES / 'expected/01-basic-formats.json').read_text(encoding='utf-8'))
    for item in expected['items']:
        for field in ('id', 'name', 'note'):
            value = json.dumps(item[field], ensure_ascii=False) if format == 'json' else item[field]
            assert value in processed['markdown']
    with Session(world[2]) as session:
        assert all(c.active_revision_id is None and c.confirmed_revision_id is None for c in session.scalars(select(Chunk)))
        attempts = session.scalars(select(ParsingAttempt)).all()
        assert len(attempts) == 1 and attempts[0].parser == 'lightweight'


def test_csv_partial_row_failure_is_persisted_and_good_rows_become_drafts(world):
    data = chr(10).join(['id,value', 'A,0', 'broken,too,many', 'B,2', '']).encode()
    doc = start_parse(world, 'partial.csv', data)
    assert task(world, doc)['status'] == 'awaiting_review'
    _, processed, _ = saved_output(world, doc)
    assert processed['parse_outcome'] == 'partially_succeeded'
    assert [s for s in processed['segments'] if s['status'] == 'failed'] == [
        {'locator': {'kind': 'sheet_row', 'sheet': '', 'row': 3}, 'status': 'failed', 'error_code': 'csv_column_count'}]
    assert 'A' in processed['markdown'] and 'B' in processed['markdown']
    assert 'broken' not in processed['markdown']


def test_invalid_json_fails_without_any_blank_success_drafts(world):
    doc = start_parse(world, 'invalid.json', b'{"value": NaN}')
    state = task(world, doc)
    assert state['status'] == 'failed' and state['error_code'] == 'invalid_layout'
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
    assert chunks['items'] == []
    with Session(world[2]) as session:
        assert session.scalar(select(ParsingAttempt)).parser == 'lightweight'


def test_gb18030_fallback_is_visible_in_saved_diagnostics(world):
    text = '中文采购记录：确认数量为零。'
    doc = start_parse(world, 'legacy.txt', text.encode('gb18030'))
    assert task(world, doc)['status'] == 'awaiting_review'
    _, processed, _ = saved_output(world, doc)
    assert processed['markdown'] == text
    fallback = next(d for d in processed['diagnostics'] if d['code'] == 'encoding_fallback')
    assert fallback['severity'] == 'warning'
    assert fallback['details'] == {'encoding': 'gb18030', 'source': 'candidate'}
    assert 'encoding_fallback' in processed['warnings']


def test_markdown_base64_image_is_saved_as_private_resource(world):
    image = BytesIO()
    Image.new('RGB', (80, 80), '#123456').save(image, 'PNG')
    uri = 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode()
    text = chr(10).join(['Body', '', '![alt](' + uri + ')', ''])
    doc = start_parse(world, 'embedded.md', text.encode())
    assert task(world, doc)['status'] == 'awaiting_review'
    envelope, processed, _ = saved_output(world, doc)
    assert base64.b64decode(envelope['resources']['images/embedded-1.png']) == image.getvalue()
    resource = processed['resources'][0]
    assert resource['state'] == 'stored'
    response = world[0].get(resource['url'])
    assert response.status_code == 200 and response.content == image.getvalue()
