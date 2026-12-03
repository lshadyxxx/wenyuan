"""Evidence viewed through persistent runs/messages, never current draft text."""
import asyncio
import pytest
from support.indexing import world
from support.qa import ready, create_question, execute, FakeModels


def test_citation_freezes_segment_identity_body_and_original_pdf_page_count(world, tmp_path):
    doc, chunk, _, search = ready(world, tmp_path)
    sid, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded'
    ref = message['knowledge_references'][0]
    assert ref.get('source_page_count') == 1
    assert ref['source_version'] == doc['sha256']
    assert ref['page_ranges'] == [{'start': 1, 'end': 1}]
    assert ref['location_status'] == 'located'
    segment = ref['segments'][0]
    assert segment['chunk_id'] == chunk['id']
    assert segment['revision_id'] == chunk['revision_id']
    assert segment.get('chunk_seq') == chunk['seq']
    assert segment.get('revision') == 1
    assert segment['actual_text'] == chunk['content']
    assert segment.get('page_ranges') == [{'start': 1, 'end': 1}]
    assert segment.get('location_status') == 'located'
    history = world[0].get('/api/v1/sessions/' + sid + '/messages').json()['items']
    assert history[-1]['knowledge_references'] == [ref]


def test_historical_citation_survives_new_indexed_body_rename_restart_and_source_deletion(world, tmp_path):
    from support.review import save, check, confirmation
    from support.indexing import run, Embedding
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.modules.indexing.models import ChunkIndex
    from uuid import UUID
    from fastapi.testclient import TestClient
    from app.main import create_app
    doc, chunk, store, search = ready(world, tmp_path)
    sid, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    frozen = world[0].get('/api/v1/runs/' + rid).json()['knowledge_references']
    changed = save(world, chunk, '新版退货期限为十四天，必须提供购买凭证。').json()['chunk']
    assert world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(check(world, changed), True)).status_code == 200
    with Session(world[2]) as db:
        step = db.scalar(select(ChunkIndex.step_id).where(ChunkIndex.revision_id == UUID(changed['revision_id'])))
    run(world, step, Embedding(), store)
    kb = world[0].get('/api/v1/knowledge-bases/' + world[3]).json()
    assert world[0].patch('/api/v1/knowledge-bases/' + world[3], json={
        'name': '已改名知识库', 'description': '', 'expected_edit_version': kb['edit_version']}).status_code == 200
    with TestClient(create_app(world[4])) as restarted:
        from support.accounts import login_admin
        login_admin(restarted)
        assert restarted.get('/api/v1/runs/' + rid).json()['knowledge_references'] == frozen
        assert restarted.get('/api/v1/sessions/' + sid + '/messages').json()['items'][-1]['knowledge_references'] == frozen
    assert world[0].delete('/api/v1/documents/' + doc['id']).status_code == 204
    assert world[0].head('/api/v1/files/' + doc['source_file_id']).status_code == 404
    assert world[0].get('/api/v1/runs/' + rid).json()['knowledge_references'] == frozen


@pytest.mark.parametrize('invalid', [{'page': 2}, {'page': 0}, {'page': -1}, {'page': True}, {'page': '1'}, {'page': 1, 'partial': True}, {}])
def test_mixed_invalid_page_mapping_does_not_claim_a_fully_located_revision(world, tmp_path, invalid):
    from sqlalchemy.orm import Session
    from app.modules.chunks.models import ChunkRevision
    from uuid import UUID
    _, chunk, _, search = ready(world, tmp_path)
    # Seed a legacy/inconsistent supplier mapping; the original PDF has exactly one page.
    with Session(world[2]) as db, db.begin():
        db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations = [{'page': 1}, invalid]
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded'
    ref = message['knowledge_references'][0]
    assert ref['page_ranges'] == []
    assert ref['location_status'] == 'unavailable'
    assert ref['segments'][0]['page_ranges'] == []


def test_parent_reference_keeps_both_revisions_and_only_one_link_per_verified_page(world, tmp_path):
    from support.indexing import confirmed, run, Embedding, Store
    from support.review import check, confirmation
    from app.modules.indexing.models import ChunkIndex
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from uuid import UUID
    doc, first, step = confirmed(world, tmp_path, '配送规则：订单满一百美元免运费，退货需要保留原包装及购买凭证。' * 100)
    store = Store(); run(world, step, Embedding(), store)
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks?limit=100').json()['items']
    second = next(c for c in chunks if c['parent_id'] == first['parent_id'] and c['id'] != first['id'])
    assert world[0].post('/api/v1/chunks/' + second['id'] + '/confirm', json=confirmation(check(world, second), True)).status_code == 200
    with Session(world[2]) as db:
        step = db.scalar(select(ChunkIndex.step_id).where(ChunkIndex.chunk_id == UUID(second['id'])))
    run(world, step, Embedding(), store)
    settings = world[4]; settings.qa_executor_enabled = True
    settings.chat_model_base_url = 'https://chat.test/v1'; settings.chat_model_name = 'test-chat'; settings.chat_model_api_key = 'SECRET'
    def search(*args): return [[{'id': r['id'], 'entity': r} for r in store.rows.values()], []]
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded', message
    assert len(message['knowledge_references']) == 1
    ref = message['knowledge_references'][0]
    assert ref['page_ranges'] == [{'start': 1, 'end': 1}]
    assert {s['revision_id'] for s in ref['segments']} == {first['revision_id'], second['revision_id']}
    assert ref['actual_text'] == first['content'] + chr(10) * 2 + second['content']


STRUCTURAL_CASES = [
    ('docx', {'kind': 'block', 'block_index': 2, 'block_kind': 'paragraph'}),
    ('pptx', {'kind': 'slide', 'slide': 2, 'part': 'notes'}),
    ('xlsx', {'kind': 'sheet_row', 'sheet': '设备😀', 'row': 3, 'hidden': True}),
    ('csv', {'kind': 'sheet_row', 'sheet': '', 'row': 2}),
    ('txt', {'kind': 'line', 'line_start': 2, 'line_end': 3}),
    ('markdown', {'kind': 'line', 'line_start': 1, 'line_end': 1}),
    ('json', {'kind': 'json_path', 'path': '$.设备[0]'}),
    ('html', {'kind': 'block', 'block_index': 1, 'block_kind': 'table'}),
    ('png', {'kind': 'image', 'resource': 'source.png', 'bbox': [0.1, 0.2, 0.8, 0.9]}),
    ('jpg', {'kind': 'image', 'resource': 'source.jpg'}),
]


@pytest.mark.parametrize('format,locator', STRUCTURAL_CASES)
def test_non_pdf_snapshot_keeps_locator_and_segment_after_restart(world, tmp_path, format, locator):
    from uuid import UUID
    from sqlalchemy.orm import Session
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.modules.chunks.models import ChunkRevision
    from app.modules.documents.models import Document
    doc, chunk, _, search = ready(world, tmp_path)
    location = dict(start=0, end=len(chunk['content']), mapping='exact', locator=locator)
    with Session(world[2]) as db, db.begin():
        document = db.get(Document, UUID(doc['id']))
        document.format = format
        document.filename = '原件.' + format
        document.page_count = None
        db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations = [location]
    sid, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    reference = world[0].get('/api/v1/runs/' + rid).json()['knowledge_references'][0]
    assert reference['source_format'] == format
    assert reference['location_status'] == 'located'
    assert reference['page_ranges'] == []
    assert reference['source_locations'] == [location]
    assert reference['segments'][0]['source_locations'] == [location]
    assert reference['segments'][0]['revision_id'] == chunk['revision_id']
    with TestClient(create_app(world[4])) as restarted:
        from support.accounts import login_admin
        login_admin(restarted)
        saved = restarted.get('/api/v1/sessions/' + sid + '/messages').json()['items'][-1]
        assert saved['knowledge_references'] == [reference]


def test_non_pdf_partial_snapshot_keeps_only_valid_positions_and_flags_modified_body(world, tmp_path):
    from uuid import UUID
    from sqlalchemy.orm import Session
    from app.modules.chunks.models import ChunkRevision
    from app.modules.documents.models import Document
    doc, chunk, _, search = ready(world, tmp_path)
    partial = {'locator': {'kind': 'line', 'line_start': 1, 'line_end': 2}, 'mapping': 'region', 'partial': True}
    with Session(world[2]) as db, db.begin():
        document = db.get(Document, UUID(doc['id']))
        document.format = 'txt'; document.page_count = None
        revision = db.get(ChunkRevision, UUID(chunk['revision_id']))
        revision.revision = 2
        revision.source_locations = [partial, {'locator': {'kind': 'line', 'line_start': 0, 'line_end': 2}}]
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    ref = world[0].get('/api/v1/runs/' + rid).json()['knowledge_references'][0]
    assert ref['location_status'] == 'partial'
    assert ref['source_locations'] == [partial]
    assert ref['segments'][0]['precise_location'] is False
    assert ref['page_ranges'] == []


def test_old_page_only_snapshot_is_returned_without_rewriting(world, tmp_path):
    from uuid import UUID
    from sqlalchemy.orm import Session
    from app.modules.conversations.models import Message
    _, _, _, _ = ready(world, tmp_path)
    sid, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    legacy = {'ref_no': 1, 'page_ranges': [{'start': 1, 'end': 1}], 'location_status': 'located'}
    with Session(world[2]) as db, db.begin():
        db.get(Message, UUID(rid)).knowledge_references = [legacy]
    assert world[0].get('/api/v1/runs/' + rid).json()['knowledge_references'] == [legacy]
    assert world[0].get('/api/v1/sessions/' + sid + '/messages').json()['items'][-1]['knowledge_references'] == [legacy]
