"""User-facing lifecycle behaviour with retained storage and fenced workers."""
from support import scenarios_lifecycle as scenarios
from support.lifecycle import kb_url, delete_kb
from app.worker.delivery import CeleryPublisher
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.documents.models import Document
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import TaskOutbox, TaskStep, TaskStage
from app.modules.chunks.models import Chunk, DraftSet
from app.modules.ingestion.models import ProcessingGeneration
from app.main import create_app
from app.modules.tasks.durable import Dispatcher, claim_step, finish_acceptance, heartbeat
from app.modules.ingestion.service import locked, LeaseLost
from support.documents import world, upload


def test_edit_preserves_id_defaults_and_upload_snapshot(world):
    client, _, engine, _, _ = world
    doc = upload(world).json()['documents'][0]
    before = client.get(kb_url(world)).json()
    result = client.patch(kb_url(world), json={'name': '  新名称🌏  ', 'description': '新版描述', 'expected_edit_version': 1})
    assert result.status_code == 200, result.text
    after = result.json()
    assert after['id'] == before['id'] and after['name'] == '新名称🌏' and after['description'] == '新版描述'
    assert after['edit_version'] == 2 and after['config_version'] == before['config_version']
    assert after['processing_defaults'] == before['processing_defaults']
    assert client.get('/api/v1/tasks/' + doc['task']['id']).json() == doc['task']
    stale = client.patch(kb_url(world), json={'name': '不应覆盖', 'description': '', 'expected_edit_version': 1})
    assert stale.status_code == 409 and stale.json()['code'] == 'knowledge_base_edit_conflict'
    assert client.get(kb_url(world)).json() == after
    # Saved independently from parsing defaults.
    config = client.patch(kb_url(world) + '/processing-defaults', json={'overrides': {'chunk_size': 900}, 'expected_config_version': 1})
    assert config.status_code == 200
    assert client.get(kb_url(world)).json()['edit_version'] == 2
    assert client.patch(kb_url(world), json={'name': '再改名称', 'description': '', 'expected_edit_version': 2}).status_code == 200


@pytest.mark.parametrize('payload', [
    {'name': '   '}, {'name': '字' * 101}, {'description': '字' * 2001},
    {'type': 'faq'}, {'processing_defaults': {}}, {'expected_edit_version': 0},
])
def test_edit_rejects_invalid_fields_without_modification(world, payload):
    client = world[0]
    before = client.get(kb_url(world)).json()
    result = client.patch(kb_url(world), json={'name': '有效名称', 'description': '', 'expected_edit_version': 1, **payload})
    assert result.status_code == 422
    assert client.get(kb_url(world)).json() == before


def test_edit_duplicate_name_rolls_back_and_deleted_name_is_reusable(world):
    client = world[0]
    other = client.post('/api/v1/knowledge-bases', json={'name': '已占用'}).json()
    result = client.patch(kb_url(world), json={'name': '已占用', 'description': '不能保存', 'expected_edit_version': 1})
    assert result.status_code == 409 and result.json()['code'] == 'knowledge_base_name_conflict'
    assert client.get(kb_url(world)).json()['edit_version'] == 1
    assert delete_kb(world).status_code == 204
    created = client.post('/api/v1/knowledge-bases', json={'name': '运输规则'})
    assert created.status_code == 201 and created.json()['id'] != world[3]
    assert client.get('/api/v1/knowledge-bases/' + other['id']).status_code == 200


def test_document_delete_revokes_access_retries_and_queue_but_retains_bytes(world):
    client, store, engine, kb, settings = world
    batch = str(uuid4())
    doc = upload(world, batch=batch).json()['documents'][0]
    with Session(engine) as session:
        step_id = session.scalar(select(TaskStep.id))
    epoch = claim_step(engine, step_id, 'deleting-worker', 60)
    assert epoch
    original_objects = dict(store.objects)
    assert client.delete('/api/v1/documents/' + doc['id']).status_code == 204
    assert client.delete('/api/v1/documents/' + doc['id']).status_code == 204
    assert store.objects == original_objects
    assert client.get(kb_url(world) + '/documents').json()['total'] == 0
    assert client.get('/api/v1/tasks').json()['total'] == 0
    paths = ['/files/' + doc['source_file_id'], '/tasks/' + doc['task']['id'], '/tasks/' + doc['task']['id'] + '/timeline',
             *('/documents/' + doc['id'] + suffix for suffix in ['/chunks', '/parsing', '/generations'])]
    for path in paths:
        assert client.get('/api/v1' + path).status_code == 404, path
    assert client.head('/api/v1/files/' + doc['source_file_id']).status_code == 404
    for suffix in ['/parsing/retry', '/parsing/continue', '/parsing/recover-upload', '/processing/preview', '/processing/rebuild']:
        payload = {'chunking': {}, 'preview_token': '0' * 64} if suffix.endswith('rebuild') else {'chunking': {}}
        assert client.post('/api/v1/documents/' + doc['id'] + suffix, json=payload).status_code == 404
    assert not heartbeat(engine, step_id, 'deleting-worker', epoch, 60)
    assert not finish_acceptance(engine, step_id, 'deleting-worker', epoch, queue_parser=True)
    assert claim_step(engine, step_id, 'late-delivery', 60) is None
    with Session(engine) as session:
        with pytest.raises(LeaseLost):
            locked(session, step_id, 'deleting-worker', epoch)
        assert session.get(Document, UUID(doc['id'])).deleted_at is not None
        assert session.get(TaskStep, step_id).status == 'cancelled'
        events = session.scalars(select(TaskOutbox)).all()
        assert all(event.cancelled_at is not None and event.published_at is None for event in events)
        assert all(stage.status == 'cancelled' and stage.reason_code == 'resource_deleted' for stage in session.scalars(select(TaskStage)))
    class Broker:
        def send_task(self, *args, **kwargs):
            raise AssertionError('deleted task must not be delivered')
    dispatcher = Dispatcher(settings, CeleryPublisher(Broker()))
    try:
        assert dispatcher.recover(datetime.now(UTC) + timedelta(days=1)) == 0
        assert dispatcher.tick() == 0
    finally:
        dispatcher.close()
    assert upload(world, batch=batch).status_code == 409
    assert client.post(kb_url(world) + '/uploads/check', json={'files': [{'filename': '规则.pdf', 'size_bytes': 400}]}).json()['duplicates'] == []
    replacement = upload(world)
    assert replacement.status_code == 201 and replacement.json()['documents'][0]['id'] != doc['id']
    assert len(store.objects) == 2
    with TestClient(create_app(settings)) as restarted:
        from support.accounts import login_admin
        login_admin(restarted)
        assert restarted.get('/api/v1/files/' + doc['source_file_id']).status_code == 404
        assert restarted.get(kb_url(world) + '/documents').json()['total'] == 1


def test_delete_scope_must_be_reconfirmed_after_upload_or_edit(world):
    client = world[0]
    scope = client.get(kb_url(world) + '/deletion-preview').json()
    assert scope['document_count'] == 0
    doc = upload(world).json()['documents'][0]
    stale = delete_kb(world, scope['preview_token'])
    assert stale.status_code == 409 and stale.json()['code'] == 'deletion_scope_changed'
    assert client.get('/api/v1/files/' + doc['source_file_id']).status_code == 200
    scope = client.get(kb_url(world) + '/deletion-preview').json()
    assert scope['document_count'] == 1
    assert client.patch(kb_url(world), json={'name': '新名称', 'description': '', 'expected_edit_version': 1}).status_code == 200
    assert delete_kb(world, scope['preview_token']).status_code == 409
    scope = client.get(kb_url(world) + '/deletion-preview').json()
    assert delete_kb(world, scope['preview_token']).status_code == 204
    assert delete_kb(world, scope['preview_token']).status_code == 204
    assert client.get(kb_url(world)).status_code == 404
    assert client.get('/api/v1/knowledge-bases').json() == []
    assert client.get(kb_url(world) + '/documents').status_code == 404
    assert client.get('/api/v1/files/' + doc['source_file_id']).status_code == 404
    assert upload(world).status_code == 404
    assert client.patch(kb_url(world), json={'name': '复活', 'description': '', 'expected_edit_version': 2}).status_code == 404
    assert client.patch(kb_url(world) + '/processing-defaults', json={'overrides': {}, 'expected_config_version': 1}).status_code == 404
    assert client.delete('/api/v1/documents/' + doc['id']).status_code == 204


def test_unknown_and_other_workspace_resources_are_hidden(world):
    client, _, engine, kb, _ = world
    doc = upload(world).json()['documents'][0]
    with Session(engine) as session, session.begin():
        session.execute(update(Document).where(Document.id == UUID(doc['id'])).values(workspace_id=uuid4()))
    assert client.delete('/api/v1/documents/' + doc['id']).status_code == 404
    assert client.delete('/api/v1/documents/' + str(uuid4())).status_code == 404
    with Session(engine) as session, session.begin():
        session.execute(update(KnowledgeBase).where(KnowledgeBase.id == UUID(kb)).values(workspace_id=uuid4()))
    assert client.get(kb_url(world) + '/deletion-preview').status_code == 404
    assert client.request('DELETE', kb_url(world), json={'preview_token': '0' * 64}).status_code == 404
    assert client.patch(kb_url(world), json={'name': 'no', 'description': '', 'expected_edit_version': 1}).status_code == 404


@pytest.mark.parametrize('delete_library', [False, True])
def test_completed_generations_and_all_artifact_urls_are_hidden(world, delete_library):
    from io import BytesIO
    from PIL import Image
    from support.generations import request_rebuild
    from support.parsing import archive, prepare, tick
    doc, step, provider, runner = prepare(world)
    image = BytesIO(); Image.new('RGB', (120, 120)).save(image, format='PNG')
    provider.result = archive(text='规则正文。' + chr(10) * 2 + '![图](images/good.png)', extra={'images/good.png': image.getvalue()})
    provider.states = ['done']
    tick(world, step, runner); tick(world, step, runner)
    url, generation = request_rebuild(world, doc)
    tick(world, UUID(generation['step_id']), runner)
    old = world[0].get(url + '/chunks').json()['draft_set_id']
    artifact_ids = [a['id'] for a in world[0].get(url + '/parsing').json()['artifacts']]
    image_urls = [r['url'] for g in world[0].get(url + '/generations').json() for r in g['resources'] if r['state'] == 'stored']
    assert len(image_urls) == 2
    assert all(world[0].get(image_url).status_code == 200 for image_url in image_urls)
    before_objects = dict(world[1].objects)
    with Session(world[2]) as session:
        before_chunks = len(session.scalars(select(Chunk)).all())
        before_sets = len(session.scalars(select(DraftSet)).all())
    response = delete_kb(world) if delete_library else world[0].delete(url)
    assert response.status_code == 204
    for path in ['/chunks', '/chunks?draft_set_id=' + old, '/parsing', '/generations',
                 *('/artifacts/' + i for i in artifact_ids),
                 '/generations/' + generation['id'] + '/resources/' + str(uuid4())]:
        assert world[0].get(url + path).status_code == 404, path
    assert all(world[0].get(image_url).status_code == 404 for image_url in image_urls)
    assert world[1].objects == before_objects
    with Session(world[2]) as session:
        assert len(session.scalars(select(Chunk)).all()) == before_chunks
        assert len(session.scalars(select(DraftSet)).all()) == before_sets
        assert all(g.status == 'completed' for g in session.scalars(select(ProcessingGeneration)))
    assert provider.creates == provider.uploads == provider.downloads == 1


@pytest.mark.parametrize('delete_library', [False, True])
def test_delete_while_polling_remote_result_never_publishes_drafts(world, delete_library):
    scenarios.delete_while_polling_remote_result_never_publishes_drafts(world, delete_library)


def test_delete_during_saved_rebuild_keeps_old_history_and_blocks_publication(world):
    scenarios.delete_during_saved_rebuild_keeps_old_history_and_blocks_publication(world)
