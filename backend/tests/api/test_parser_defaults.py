"""KB-1 persisted parsing defaults, precedence and immutable upload snapshots."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.modules.documents.models import Document, UploadBatch
from app.modules.documents.service import fingerprint
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask
from app.processing.chunking.config import ChunkOverrides
from app.processing.formats import registry
from support.documents import upload, world

SAMPLE = Path(__file__).resolve().parents[3] / 'test-data/xlsx/01-procurement-items.xlsx'


def path(world):
    return f'/api/v1/knowledge-bases/{world[3]}/processing-defaults'


def save(world, overrides, version=1):
    return world[0].patch(path(world), json={'expected_config_version': version, 'overrides': overrides})


def send(world, **options):
    world[4].upload_max_file_bytes = 100000
    world[4].upload_max_batch_bytes = 200000
    return upload(world, files=[(SAMPLE.name, SAMPLE.read_bytes())], mineru_mode=None, **options)


def snapshots(world, doc):
    with Session(world[2]) as session:
        return [deepcopy(session.get(model, UUID(key)).config_snapshot) for model, key in (
            (Document, doc['id']), (ProcessingTask, doc['task']['id']), (UploadBatch, doc['batch_id']))]


def test_create_read_replace_and_reset_parser_defaults(world):
    client = world[0]
    sparse = {'parser_overrides': {'xlsx': 'builtin', 'markdown': 'builtin'},
              'xlsx_first_row_as_header': False, 'chunk_overlap': 0}
    created = client.post('/api/v1/knowledge-bases', json={'name': 'Parser defaults', 'processing_defaults': sparse})
    assert created.status_code == 201, created.text
    kb = created.json()
    url = f"/api/v1/knowledge-bases/{kb['id']}/processing-defaults"
    initial = client.get(url)
    assert initial.status_code == 200, initial.text
    assert initial.json()['overrides'] == sparse
    assert set(initial.json()['effective']) == set(ChunkOverrides.model_fields)
    changed = client.patch(url, json={'expected_config_version': 1, 'overrides': {
        'parser_overrides': {'docx': 'markitdown'}, 'xlsx_first_row_as_header': True}})
    assert changed.status_code == 200, changed.text
    assert changed.json()['overrides'] == {'parser_overrides': {'docx': 'markitdown'}, 'xlsx_first_row_as_header': True}
    assert changed.json()['effective']['chunk_overlap'] == 80
    assert client.get(url).json() == changed.json()
    reset = client.patch(url, json={'expected_config_version': 2, 'overrides': {}})
    assert reset.status_code == 200 and reset.json()['overrides'] == {}
    assert client.get(f"/api/v1/knowledge-bases/{kb['id']}").json()['processing_defaults'] == {}


@pytest.mark.parametrize('invalid', [
    {'parser_overrides': {'txt': 'builtin'}},
    {'parser_overrides': {'xlsx': 'mineru_cloud'}},
    {'parser_overrides': {'unknown': 'builtin'}},
    {'parser_overrides': {'pdf': 'unknown'}},
    {'parser_overrides': None},
    {'xlsx_first_row_as_header': None},
    {'xlsx_first_row_as_header': 'false'},
    {'xlsx_first_row_as_header': 0},
    {'pdf_force_scanned': True},
    {'unknown_format_option': True},
])
def test_invalid_defaults_rejected_on_create_and_update_without_mutation(world, invalid):
    client = world[0]
    created = client.post('/api/v1/knowledge-bases', json={'name': 'Invalid', 'processing_defaults': invalid})
    assert created.status_code == 422, created.text
    assert created.json()['code'] == 'validation_error'
    assert save(world, {'xlsx_first_row_as_header': True}).status_code == 200
    changed = save(world, invalid, version=2)
    assert changed.status_code == 422 and changed.json()['code'] == 'validation_error'
    current = client.get(path(world)).json()
    assert current['overrides'] == {'xlsx_first_row_as_header': True} and current['config_version'] == 2


@pytest.mark.parametrize('state', ['unverified', 'unavailable'])
def test_declared_unavailable_preferences_save_but_upload_rejects_with_reason(world, monkeypatch, state):
    monkeypatch.setattr(registry, '_verified', dict(registry._verified))
    monkeypatch.setattr(registry, '_checks', dict(registry._checks))
    if state == 'unverified':
        registry._verified['builtin'] = registry._verified.get('builtin', frozenset()) - {'pdf'}
    else:
        registry.register_verified('builtin', ('pdf',), availability=lambda settings: 'Vision dependency unavailable')
    saved = save(world, {'parser_overrides': {'pdf': 'builtin'}})
    assert saved.status_code == 200, saved.text
    reason = registry.combination('pdf', 'builtin', world[4]).reason
    response = upload(world, mineru_mode=None)
    assert response.status_code == 422 and response.json()['code'] == 'parser_unavailable'
    assert response.json()['message'] == reason
    assert response.json()['details'] == {'format': 'pdf', 'engine': 'builtin', 'reason': reason}
    assert world[1].put_count == 0


@pytest.mark.parametrize('kb_defaults,options,engine,engine_source,header,header_source', [
    ({}, {}, 'builtin', 'system_default', False, 'system_default'),
    ({'parser_overrides': {'xlsx': 'builtin'}, 'xlsx_first_row_as_header': True}, {},
     'builtin', 'knowledge_base_default', True, 'knowledge_base_default'),
    ({'parser_overrides': {'xlsx': 'markitdown'}, 'xlsx_first_row_as_header': True},
     {'parser_overrides': {'xlsx': 'builtin'}, 'xlsx_first_row_as_header': False},
     'builtin', 'upload_override', False, 'upload_override'),
    ({'parser_overrides': {'xlsx': 'markitdown'}, 'xlsx_first_row_as_header': True},
     {'parser_overrides': {'xlsx': 'builtin'}}, 'builtin', 'upload_override', True, 'knowledge_base_default'),
    ({'parser_overrides': {'xlsx': 'builtin'}, 'xlsx_first_row_as_header': False},
     {'xlsx_first_row_as_header': True}, 'builtin', 'knowledge_base_default', True, 'upload_override'),
    ({'parser_overrides': {'xlsx': 'markitdown'}, 'xlsx_first_row_as_header': True}, {},
     'markitdown', 'knowledge_base_default', None, None),
])
def test_three_level_precedence_recorded_in_document_task_and_batch(world, kb_defaults, options, engine, engine_source, header, header_source):
    saved = save(world, {**kb_defaults, 'chunk_overlap': 0})
    assert saved.status_code == 200, saved.text
    response = send(world, **options)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    expected = {'engine': engine, 'options': {}, 'sources': {'engine': engine_source}}
    if header is not None:
        expected['options']['xlsx_first_row_as_header'] = header
        expected['sources']['xlsx_first_row_as_header'] = header_source
    assert doc['parser'] == expected
    recorded = snapshots(world, doc)
    assert recorded[0] == recorded[1] == recorded[2]
    snapshot = recorded[0]
    assert snapshot['parser'] == {'format': 'xlsx', **expected}
    assert snapshot['kb_config_version'] == 2
    assert snapshot['chunking']['chunk_overlap'] == 0
    assert set(snapshot['chunking']) == set(ChunkOverrides.model_fields)
    assert doc['task']['config_fingerprint'] == fingerprint(snapshot)


def test_defaults_changes_keep_existing_snapshots_and_idempotent_uploads(world):
    assert save(world, {'parser_overrides': {'xlsx': 'builtin'}, 'xlsx_first_row_as_header': True}).status_code == 200
    batch = str(uuid4())
    original = send(world, batch=batch)
    assert original.status_code == 201, original.text
    doc = original.json()['documents'][0]
    before = snapshots(world, doc)
    changed = save(world, {'xlsx_first_row_as_header': False, 'chunk_overlap': 0}, version=2)
    assert changed.status_code == 200, changed.text
    assert snapshots(world, doc) == before
    replay = send(world, batch=batch)
    assert replay.status_code == 201 and replay.json() == original.json()
    assert world[1].put_count == 1
    later = send(world, allow_duplicates=True)
    assert later.status_code == 201, later.text
    current = later.json()['documents'][0]
    assert current['parser']['sources'] == {'engine': 'system_default', 'xlsx_first_row_as_header': 'knowledge_base_default'}
    assert current['parser']['options'] == {'xlsx_first_row_as_header': False}
    assert snapshots(world, current)[0]['kb_config_version'] == 3
    assert snapshots(world, doc) == before


def test_upload_selects_only_declared_chunk_fields_even_with_future_format_options(world):
    # Simulate a persisted format option introduced by another slice; it must
    # not leak through the chunking contract's strict extra-field validation.
    with Session(world[2]) as session:
        kb = session.get(KnowledgeBase, UUID(world[3]))
        kb.processing_defaults = {'parser_overrides': {'xlsx': 'builtin'},
            'xlsx_first_row_as_header': True, 'future_format_option': {'enabled': True},
            'pdf_force_scanned': False, 'chunk_overlap': 0}
        session.commit()
    response = send(world)
    assert response.status_code == 201, response.text
    snapshot = snapshots(world, response.json()['documents'][0])[0]
    assert set(snapshot['chunking']) == set(ChunkOverrides.model_fields)
    assert snapshot['chunking']['chunk_overlap'] == 0
    assert snapshot['parser']['options']['xlsx_first_row_as_header'] is True


def test_stale_version_cannot_replace_parser_defaults(world):
    initial = {'parser_overrides': {'xlsx': 'builtin'}, 'xlsx_first_row_as_header': True}
    assert save(world, initial).status_code == 200
    conflict = save(world, {'xlsx_first_row_as_header': False})
    assert conflict.status_code == 409 and conflict.json()['code'] == 'processing_config_conflict'
    assert world[0].get(path(world)).json()['overrides'] == initial
