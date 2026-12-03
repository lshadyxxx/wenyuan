"""EN-3 upload routing, immutable options, idempotency and real local drafts."""
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import Chunk
from app.modules.documents.models import Document
from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from app.processing.formats import combination
from support.documents import upload, world
from support.parsing import Provider, task, tick

SAMPLE = Path(__file__).resolve().parents[3] / 'test-data/xlsx/01-procurement-items.xlsx'


def send(world, **options):
    world[4].upload_max_file_bytes = 100000
    world[4].upload_max_batch_bytes = 200000
    return upload(world, files=[(SAMPLE.name, SAMPLE.read_bytes())], mineru_mode=None, **options)


@pytest.mark.parametrize('header', [False, True])
def test_xlsx_upload_uses_builtin_option_and_real_local_parser(world, header):
    client, store, engine, _, settings = world
    settings.mineru_api_key = settings.mineru_base_url = ''
    response = send(world, xlsx_first_row_as_header=header)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    assert doc['parser'] == {'engine': 'builtin', 'options': {'xlsx_first_row_as_header': header},
        'sources': {'engine': 'system_default', 'xlsx_first_row_as_header': 'upload_override'}}
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    with Session(engine) as session:
        acceptance = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, acceptance, 'accept', 60)
    assert finish_acceptance(engine, acceptance, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    tick(world, step, ParserRunner(engine, settings, store, provider))
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    url = '/api/v1/documents/' + doc['id']
    details = client.get(url + '/parsing').json()
    assert details['parser'] == 'builtin' and details['remote_batch_id'] is None
    raw = next(a for a in details['artifacts'] if a['name'] == '__raw_result.xlsx')
    assert client.get(url + '/artifacts/' + raw['id']).content == SAMPLE.read_bytes()
    chunks = client.get(url + '/chunks').json()['items']
    assert chunks and '2514.00' in ' '.join(c['content'] for c in chunks)
    locations = [loc for c in chunks for loc in c['source_locations']]
    assert locations and all(loc['page'] is None and loc['locator']['kind'] == 'sheet_row' for loc in locations)
    with Session(engine) as session:
        assert session.scalar(select(ParsingAttempt)).parser == 'builtin'
        assert all(c.confirmed_revision_id is None and c.active_revision_id is None for c in session.scalars(select(Chunk)))
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0


@pytest.mark.parametrize('first,second', [(False, True), (True, False), (None, False), (None, True)])
def test_same_batch_with_changed_header_option_is_conflict_and_retains_snapshot(world, first, second):
    batch = str(uuid4())
    options = {} if first is None else {'xlsx_first_row_as_header': first}
    original = send(world, batch=batch, **options)
    assert original.status_code == 201, original.text
    doc = original.json()['documents'][0]
    replay = send(world, batch=batch, **options)
    assert replay.status_code == 201 and replay.json() == original.json()
    changed = send(world, batch=batch, xlsx_first_row_as_header=second)
    assert changed.status_code == 409 and changed.json()['code'] == 'upload_request_conflict'
    assert world[1].put_count == 1
    with Session(world[2]) as session:
        assert session.get(Document, UUID(doc['id'])).config_snapshot['parser']['options'] == {'xlsx_first_row_as_header': first is True}


@pytest.mark.parametrize('invalid', ['true', 'false', 0, 1, [], {}])
def test_invalid_header_manifest_rejected_before_storage(world, invalid):
    response = send(world, xlsx_first_row_as_header=invalid)
    assert response.status_code == 422 and response.json()['code'] == 'invalid_upload_manifest'
    assert not world[1].objects


def test_header_option_ignored_for_other_engine_and_xlsx_capability_is_verified(world):
    response = send(world, parser_overrides={'xlsx': 'markitdown'}, xlsx_first_row_as_header=True)
    assert response.status_code == 201, response.text
    assert 'xlsx_first_row_as_header' not in response.json()['documents'][0]['parser']['options']
    assert combination('xlsx', 'builtin', world[4]).verified and combination('xlsx', 'builtin', world[4]).available


def test_missing_openpyxl_disables_verified_builtin_xlsx(world, monkeypatch):
    from app.processing.engines import builtin
    original = builtin.find_spec
    monkeypatch.setattr(builtin, 'find_spec', lambda name: None if name == 'openpyxl' else original(name))
    state = combination('xlsx', 'builtin', world[4])
    assert state.verified and not state.available and 'openpyxl' in state.reason
    response = send(world)
    assert response.status_code == 422 and response.json()['code'] == 'parser_unavailable'
    assert not world[1].objects


def test_failed_sheet_is_persisted_as_partial_while_good_sheet_gets_drafts(world):
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile
    from openpyxl import Workbook
    from app.modules.ingestion.models import ProcessingGeneration
    book = Workbook()
    book.active.title = 'Broken'
    book.active.append([99])
    book.create_sheet('Good').append(['usable-sheet-value'])
    stream = BytesIO()
    book.save(stream)
    book.close()
    changed = BytesIO()
    with ZipFile(BytesIO(stream.getvalue())) as source, ZipFile(changed, 'w', ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == 'xl/worksheets/sheet1.xml':
                data = data.replace(b'<v>99</v>', b'<v>bad-number</v>')
            target.writestr(item, data)
    world[4].upload_max_file_bytes = 100000
    response = upload(world, files=[('partial.xlsx', changed.getvalue())], mineru_mode=None)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    client, store, engine, _, settings = world
    store.put_artifact = lambda key, content, size, media_type: store.put(key, content, size)
    with Session(engine) as session:
        acceptance = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, acceptance, 'accept', 60)
    assert finish_acceptance(engine, acceptance, 'accept', epoch, queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    tick(world, step, ParserRunner(engine, settings, store, provider))
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    with Session(engine) as session:
        result = session.scalar(select(ProcessingGeneration)).diagnostics
        assert result['parse_outcome'] == 'partially_succeeded'
        assert [(s['locator']['sheet'], s['status']) for s in result['segments']] == [('Broken', 'failed'), ('Good', 'ok')]
    chunks = client.get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items']
    assert chunks and 'usable-sheet-value' in ' '.join(c['content'] for c in chunks)
    assert all(l['locator']['sheet'] == 'Good' for c in chunks for l in c['source_locations'])
    assert provider.creates == provider.uploads == provider.polls == provider.downloads == 0


@pytest.mark.parametrize('changed_option', ['pdf_force_scanned', 'xlsx_first_row_as_header'])
def test_mixed_pdf_xlsx_batch_fingerprints_both_options_independently(world, monkeypatch, changed_option):
    from app.processing.formats import registry as formats
    from support.documents import pdf_bytes
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    # This test verifies option fingerprints, without calling a visual provider.
    world[4].vision_model_base_url = 'https://vision.example/v1'
    world[4].vision_model_name = 'test-only'
    world[4].vision_model_api_key = 'test-only'
    formats.register_verified('builtin', formats._verified['builtin'] | {'pdf'},
                              availability=formats._checks['builtin'])
    world[4].upload_max_file_bytes = 100000
    world[4].upload_max_batch_bytes = 200000
    files = [('mixed.pdf', pdf_bytes()), (SAMPLE.name, SAMPLE.read_bytes())]
    batch = str(uuid4())
    options = {'parser_overrides': {'pdf': 'builtin'}, 'mineru_mode': None,
               'pdf_force_scanned': False, 'xlsx_first_row_as_header': False}
    original = upload(world, files=files, batch=batch, **options)
    assert original.status_code == 201, original.text
    documents = original.json()['documents']
    assert {doc['format']: doc['parser']['options'] for doc in documents} == {
        'pdf': {'pdf_force_scanned': False}, 'xlsx': {'xlsx_first_row_as_header': False}}
    replay = upload(world, files=files, batch=batch, **options)
    assert replay.status_code == 201 and replay.json() == original.json()
    changed = upload(world, files=files, batch=batch, **{**options, changed_option: True})
    assert changed.status_code == 409 and changed.json()['code'] == 'upload_request_conflict'
    assert world[1].put_count == 2
    with Session(world[2]) as session:
        for doc in documents:
            saved = session.get(Document, UUID(doc['id']))
            assert saved.config_snapshot['parser']['options'] == doc['parser']['options']
