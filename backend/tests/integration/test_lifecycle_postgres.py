"""Resource lifecycle race checks on a disposable PostgreSQL schema."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.documents.models import Document
from app.modules.tasks.models import TaskOutbox, TaskStep
from app.modules.tasks.durable import claim_step, finish_acceptance
from support.generations_postgres import world
from support.chat35_migration_baseline import migration_baseline
from support.documents import upload, pdf_bytes
from support import scenarios_lifecycle as scenarios


def test_delete_poll_result_in_postgresql(world):
    scenarios.delete_while_polling_remote_result_never_publishes_drafts(world, True)


def test_delete_rebuild_in_postgresql(world):
    scenarios.delete_during_saved_rebuild_keeps_old_history_and_blocks_publication(world)


def test_simultaneous_edits_conflict_without_overwrite(world):
    url = scenarios.kb_url(world)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: world[0].patch(url, json={
            'name': name, 'description': name, 'expected_edit_version': 1}), ['编辑甲', '编辑乙']))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(r.json() for r in results if r.status_code == 200)
    assert world[0].get(url).json() == winner


def test_upload_already_in_progress_changes_delete_scope(world):
    entered, release = Event(), Event()
    scope = world[0].get(scenarios.kb_url(world) + '/deletion-preview').json()
    original_put = world[1].put
    def blocking_put(*args):
        entered.set()
        assert release.wait(10)
        original_put(*args)
    world[1].put = blocking_put
    with ThreadPoolExecutor(max_workers=2) as pool:
        uploading = pool.submit(upload, world)
        assert entered.wait(10), uploading.result().text if uploading.done() else 'upload did not reach object storage'
        deleting = pool.submit(scenarios.delete_kb, world, scope['preview_token'])
        release.set()
        assert uploading.result(timeout=15).status_code == 201
        result = deleting.result(timeout=15)
        assert result.status_code == 409 and result.json()['code'] == 'deletion_scope_changed'
    assert world[0].get(scenarios.kb_url(world) + '/documents').json()['total'] == 1
    assert scenarios.delete_kb(world).status_code == 204


def test_duplicate_deletes_and_delayed_worker_serialize(world):
    response = upload(world)
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id))
    epoch = claim_step(world[2], step, 'worker', 60)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(world[0].delete, '/api/v1/documents/' + doc['id']) for _ in range(2)]
        late = pool.submit(finish_acceptance, world[2], step, 'worker', epoch, True)
        assert [f.result(timeout=15).status_code for f in futures] == [204, 204]
        late.result(timeout=15)
    assert world[0].get('/api/v1/documents/' + doc['id'] + '/parsing').status_code == 404
    with Session(world[2]) as session:
        assert session.get(Document, UUID(doc['id'])).deleted_at is not None
        for st in session.scalars(select(TaskStep)):
            assert claim_step(world[2], st.id, 'redelivery', 60) is None
        assert all(e.cancelled_at is not None or e.published_at is not None for e in session.scalars(select(TaskOutbox)))


def test_delete_knowledge_base_before_upload_rejects_upload_without_writing(world):
    scope = world[0].get(scenarios.kb_url(world) + '/deletion-preview').json()
    before = len(world[1].objects)
    assert scenarios.delete_kb(world, scope['preview_token']).status_code == 204
    assert upload(world).status_code == 404
    assert len(world[1].objects) == before


def test_migration_adds_lifecycle_columns_to_existing_records(migration_baseline):
    old = migration_baseline('0005_task_stages')
    old.upgrade_preserving_records()
    with old.client() as client:
        kb = client.get('/api/v1/knowledge-bases/' + str(old.ids['kb'])).json()
        assert kb['id'] == str(old.ids['kb']) and kb['edit_version'] == 1
        response = client.get('/api/v1/files/' + str(old.ids['source']))
        assert response.status_code == 200 and response.content == pdf_bytes()
        assert client.delete('/api/v1/documents/' + str(old.ids['document'])).status_code == 204
        assert client.get('/api/v1/files/' + str(old.ids['source'])).status_code == 404
