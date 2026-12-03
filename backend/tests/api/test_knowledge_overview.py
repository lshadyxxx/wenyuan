"""Homepage totals use live visible documents and review/index eligibility."""
from support.knowledge_bases import client


def test_empty_workspace_overview_returns_zero_counts(client):
    response = client.get('/api/v1/knowledge-bases/overview')
    assert response.status_code == 200, response.text
    assert response.json() == {
        'document_count': 0, 'searchable_chunk_count': 0, 'pending_review_count': 0,
    }


from support.review import world, reviewed, save
from support.indexing import configured, check, confirmation, run, Embedding, Store
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.indexing.models import ChunkIndex


def overview(client):
    response = client.get('/api/v1/knowledge-bases/overview')
    assert response.status_code == 200, response.text
    return response.json()


def test_overview_follows_review_indexing_and_new_unconfirmed_edits(world, tmp_path):
    doc, _, chunk = reviewed(world)
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=0, pending_review_count=1)
    configured(world, tmp_path)
    response = world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm', json=confirmation(check(world, chunk), True))
    assert response.status_code == 200, response.text
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=0, pending_review_count=0)
    with Session(world[2]) as session:
        sid = session.scalar(select(ChunkIndex.step_id))
    run(world, sid, Embedding(), Store())
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=1, pending_review_count=0)
    response = save(world, chunk, '新版退货规则尚未确认，旧版已生效内容继续可检索。')
    assert response.status_code == 200, response.text
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=1, pending_review_count=1)


def test_overview_excludes_disabled_deleted_and_changed_model_indexes(world, tmp_path):
    from support.indexing import confirmed
    doc, chunk, sid = confirmed(world, tmp_path)
    run(world, sid, Embedding(), Store())
    assert overview(world[0])['searchable_chunk_count'] == 1
    world[4].embedding_model_name = 'changed-model'
    assert overview(world[0])['searchable_chunk_count'] == 0
    world[4].embedding_model_name = 'model.test'
    response = world[0].patch('/api/v1/chunks/'+chunk['id']+'/enabled', json={'enabled': False, 'expected_toggle_version': 1})
    assert response.status_code == 200, response.text
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=0, pending_review_count=0)
    assert world[0].delete('/api/v1/documents/'+doc['id']).status_code == 204
    assert overview(world[0]) == dict(document_count=0, searchable_chunk_count=0, pending_review_count=0)


def test_overview_excludes_historical_drafts_deleted_kbs_and_other_workspaces(world):
    from uuid import UUID, uuid4
    from app.modules.documents.models import Document
    from app.modules.knowledge_bases.models import KnowledgeBase
    doc, _, chunk = reviewed(world)
    with Session(world[2]) as session, session.begin():
        document = session.get(Document, UUID(doc['id']))
        current = document.current_draft_set_id
        document.current_draft_set_id = None
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=0, pending_review_count=0)
    with Session(world[2]) as session, session.begin():
        document = session.get(Document, UUID(doc['id']))
        document.current_draft_set_id = current
        kb = session.get(KnowledgeBase, document.knowledge_base_id)
        kb_id = kb.id
        original_workspace = kb.workspace_id
        kb.workspace_id = uuid4()
    assert overview(world[0]) == dict(document_count=0, searchable_chunk_count=0, pending_review_count=0)
    with Session(world[2]) as session, session.begin():
        session.get(KnowledgeBase, kb_id).workspace_id = original_workspace
    assert overview(world[0])['pending_review_count'] == 1
    preview = world[0].get('/api/v1/knowledge-bases/'+str(kb_id)+'/deletion-preview').json()
    response = world[0].request('DELETE', '/api/v1/knowledge-bases/'+str(kb_id), json={'preview_token': preview['preview_token']})
    assert response.status_code == 204, response.text
    assert overview(world[0]) == dict(document_count=0, searchable_chunk_count=0, pending_review_count=0)


def test_overview_does_not_count_unverified_or_mismatched_active_indexes(world, tmp_path):
    from uuid import UUID, uuid4
    from support.indexing import confirmed
    from app.modules.chunks.models import Chunk
    doc, chunk, sid = confirmed(world, tmp_path)
    run(world, sid, Embedding(), Store())
    with Session(world[2]) as session, session.begin():
        item = session.scalar(select(ChunkIndex))
        index_id, verified_at = item.id, item.verified_at
        item.verified_at = None
    assert overview(world[0])['searchable_chunk_count'] == 0
    with Session(world[2]) as session, session.begin():
        session.get(ChunkIndex, index_id).verified_at = verified_at
        session.get(Chunk, UUID(chunk['id'])).active_revision_id = uuid4()
    assert overview(world[0])['searchable_chunk_count'] == 0


def test_overview_counts_all_current_pending_chunks_beyond_retrieval_candidate_limit(world):
    from uuid import UUID, uuid4
    from app.modules.chunks.models import Chunk
    doc, _, chunk = reviewed(world)
    with Session(world[2]) as session, session.begin():
        template = session.get(Chunk, UUID(chunk['id']))
        for seq in range(1, 1002):
            session.add(Chunk(id=uuid4(), draft_set_id=template.draft_set_id, document_id=template.document_id,
                kind='child', seq=seq, draft_revision_id=uuid4()))
    assert overview(world[0]) == dict(document_count=1, searchable_chunk_count=0, pending_review_count=1002)
