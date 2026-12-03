"""PostgreSQL memory chain: capture, recall, deletion cleanup and tombstones."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.contracts import ExtractedOperation, ExtractionResult
from app.modules.memory.models import (
    MemoryItem, MemoryJob, MemorySource, MemorySubject, MemoryTombstone, MemoryUseManifest,
)
from app.modules.memory.jobs import process_memory_job
from app.modules.memory.capture import apply_extraction
from app.modules.qa.executor import Execution, Executor
from support.generations_postgres import world  # noqa: F401
from support.qa import FakeModels


def _owner(db):
    return db.scalar(select(QASession.principal_id).limit(1))


def _question(client, text='请记住：我的姓名是林舟'):
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    response = client.post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': text, 'knowledge_base_ids': []})
    assert response.status_code == 202, response.text
    return sid, response.json()


def _operation(value='林舟', quote='我的姓名是林舟'):
    return ExtractedOperation(action='create', attribute='profile.name', value=value,
        assertion_kind='fact', scope='global', identity='self', quote=quote,
        update_kind='new', verification='user_stated')


def test_capture_recall_delete_and_tombstone_boundary(world, monkeypatch):  # noqa: F811
    client, _, engine, _, settings = world
    settings.chat_model_base_url = 'https://chat.test/v1'
    settings.chat_model_name = 'test-chat'
    settings.chat_model_api_key = 'test-only'
    settings.qa_executor_enabled = True
    settings.memory_enabled = True
    enabled = client.patch('/api/v1/memory/settings', json={'enabled': True, 'expected_generation': 0})
    assert enabled.status_code == 200, enabled.text

    def fake_extract(settings, *, text, topics, current_topic, candidates, explicit):
        return ExtractionResult(operations=[_operation()])

    monkeypatch.setattr('app.modules.memory.jobs.extract_operations', fake_extract)
    sid, first = _question(client)
    with Session(engine) as db:
        source = db.scalar(select(MemorySource))
        assert source is not None
        job = db.scalar(select(MemoryJob).where(MemoryJob.kind == 'capture'))
        assert job is not None
        first_run = db.get(Message, UUID(first['assistant_message']['id']))
        first_run.run_state = 'cancelled'  # Do not let the queued first answer steal the next claim.
        db.commit()
        job_id = job.id
    process_memory_job(settings, job_id)
    items = client.get('/api/v1/memory/items?status=active').json()['items']
    assert len(items) == 1
    assert items[0]['attribute_name'] == '姓名'
    assert items[0]['current_revision']['text'] == '林舟'
    receipt = client.get('/api/v1/memory/receipts/' + first['memory_receipt']['id']).json()
    assert receipt['status'] == 'saved'

    _, second = _question(client, '我叫什么？')
    rid = UUID(second['assistant_message']['id'])

    async def run_answer():
        executor = Executor(client.app.state.session_factory, settings)
        claim = await executor.claim()
        assert claim and claim[0] == rid
        models = FakeModels()
        execution = Execution(executor.factory, settings, claim[0], executor.owner, claim[1],
            models=models, search=None)
        await execution.run()
        return models
    models = asyncio.run(run_answer(), loop_factory=asyncio.SelectorEventLoop)
    assert models.prompts
    prompt = '\n'.join(message.content if isinstance(getattr(message, 'content', ''), str)
                       else str(message.content) for message in models.prompts[0])
    assert '林舟' in prompt and '个人长期记忆' in prompt
    detail = client.get(f'/api/v1/runs/{rid}/memory').json()
    assert detail['status'] == 'completed', detail
    assert [entry['attribute_name'] for entry in detail['provided']] == ['姓名']
    context = client.get(f'/api/v1/runs/{rid}/context').json()
    assert all('林舟' not in message['content'] for message in context['prompt_messages'])

    item = items[0]
    deleted = client.delete(f"/api/v1/memory/items/{item['id']}?expected_version={item['version']}")
    assert deleted.status_code == 200, deleted.text
    deletion = deleted.json()
    with Session(engine) as db:
        cleanup = db.scalar(select(MemoryJob).where(MemoryJob.kind == 'cleanup'))
        cleanup_id = cleanup.id
    process_memory_job(settings, cleanup_id)
    final = client.get('/api/v1/memory/deletions/' + deletion['id']).json()
    assert final['status'] == 'completed'
    assert all(component['status'] == 'completed' for component in final['components'])
    deleted_item = client.get('/api/v1/memory/items/' + item['id']).json()
    assert deleted_item['current_revision'] is None
    assert all(revision['redacted'] and revision['text'] is None for revision in deleted_item['revisions'])
    detail = client.get(f'/api/v1/runs/{rid}/memory').json()
    assert detail['provided'][0]['state'] == 'deleted'
    assert detail['provided'][0]['value'] is None
    context = client.get(f'/api/v1/runs/{rid}/context').json()
    assert all('林舟' not in message['content'] for message in context['prompt_messages'])
    with Session(engine) as db:
        manifest = db.scalar(select(MemoryUseManifest).where(MemoryUseManifest.run_id == rid))
        # The manifest keeps non-body refs so the detail can show "deleted";
        # it must never retain the value/quote itself.
        assert any(ref.get('item_id') == item['id'] for ref in manifest.revision_refs)
        assert all('value' not in ref and 'quote' not in ref for ref in manifest.revision_refs)
        assert all('value' not in ref and 'quote' not in ref for ref in manifest.candidate_refs)
        assert '已删除' in (manifest.notice or '')
        tombstone = db.scalar(select(MemoryTombstone).where(MemoryTombstone.owner_id == _owner(db)))
        assert tombstone is not None
        owner_id = tombstone.owner_id
        subject = db.get(MemorySubject, owner_id)
        original_message = db.scalar(select(Message).where(Message.session_id == UUID(sid),
            Message.role == 'user').order_by(Message.created_at))
        old_message = Message(id=uuid4(), session_id=original_message.session_id,
            request_id=uuid4(), role='user', content='我的姓名是林舟',
            created_at=datetime.now(UTC) - timedelta(days=1))
        db.add(old_message); db.flush()
        old_source = MemorySource(owner_id=owner_id, message_id=old_message.id,
            message_content_hash=policy.sha(old_message.content),
            message_created_at=old_message.created_at,
            source_seq=tombstone.source_seq_max - 1,
            consent_generation=subject.consent_generation, status='eligible')
        db.add(old_source); db.flush()
        old_job = MemoryJob(owner_id=owner_id, kind='capture', source_id=old_source.id,
            status='running', explicit=True, idempotency_key='test-old-' + uuid4().hex)
        db.add(old_job); db.flush()
        result = apply_extraction(db, settings=settings, job=old_job, source=old_source,
            message=old_message, subject=subject, session_topic_id=None,
            operations=[_operation()], extracted_text=old_message.content)
        assert result['applied'] == 0
        assert any(row.get('reason') == 'deleted_source_blocked' for row in result['outcomes'])
        db.commit()
    assert client.get('/api/v1/memory/items?status=active').json()['items'] == []

    with Session(engine) as db:
        owner_id = db.scalar(select(MemorySubject.owner_id).limit(1))
        subject = db.get(MemorySubject, owner_id)
        tombstone = db.scalar(select(MemoryTombstone).where(MemoryTombstone.owner_id == owner_id))
        session_id = db.scalar(select(Message.session_id).where(Message.role == 'user'))
        new_message = Message(id=uuid4(), session_id=session_id, request_id=uuid4(),
            role='user', content='我叫林舟', created_at=datetime.now(UTC))
        db.add(new_message); db.flush()
        new_source = MemorySource(owner_id=owner_id, message_id=new_message.id,
            message_content_hash=policy.sha(new_message.content),
            message_created_at=new_message.created_at,
            source_seq=tombstone.source_seq_max + 1,
            consent_generation=subject.consent_generation, status='eligible')
        db.add(new_source); db.flush()
        new_job = MemoryJob(owner_id=owner_id, kind='capture', source_id=new_source.id,
            status='running', explicit=True, idempotency_key='test-new-' + uuid4().hex)
        db.add(new_job); db.flush()
        result = apply_extraction(db, settings=settings, job=new_job, source=new_source,
            message=new_message, subject=subject, session_topic_id=None,
            operations=[_operation(quote='我叫林舟')], extracted_text=new_message.content)
        assert result['applied'] == 1, result
        db.commit()
    active = client.get('/api/v1/memory/items?status=active').json()['items']
    assert len(active) == 1 and active[0]['current_revision']['text'] == '林舟'
