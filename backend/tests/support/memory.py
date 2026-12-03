"""Helpers for isolated PostgreSQL memory tests.

Everything here uses only the disposable schema from ``generations_postgres``.
No shared database, provider or frontend build is touched.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.capture import apply_extraction
from app.modules.memory.contracts import ExtractedOperation, ExtractionResult
from app.modules.memory.models import MemoryJob, MemorySource, MemorySubject


def run_async(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


def create_member(engine, username: str) -> UUID:
    with Session(engine) as db, db.begin():
        row = Account(username=username, password_hash='not-used-in-db-tests', role='member',
                      must_change_password=False)
        db.add(row)
        db.flush()
        return row.id


def configure_qa(settings):
    """Point the existing QA pipeline at a non-network local placeholder."""
    settings.chat_model_base_url = 'https://chat.test/v1'
    settings.chat_model_name = 'test-chat'
    settings.chat_model_api_key = 'test-only'
    settings.qa_executor_enabled = True
    settings.memory_enabled = True


def configure_real_qa(settings):
    """Explicit opt-in only; use deployment model settings in an isolated DB."""
    import os
    import pytest
    from app.core.config import Settings
    if os.environ.get('WENYUAN_REAL_MODELS') != '1':
        pytest.skip('requires authorized real-provider validation')
    assert ':55444/' in settings.database_url, 'requires dedicated disposable database'
    configured = Settings()
    assert configured.chat_model_api_key and configured.chat_model_base_url.startswith('https://api.deepseek.com')
    for name in ('chat_model_base_url', 'chat_model_name', 'chat_model_api_key'):
        setattr(settings, name, getattr(configured, name))
    settings.memory_extraction_output_max_tokens = 4096
    settings.qa_executor_enabled = settings.memory_enabled = True


def enable_memory(client, *, enabled=True):
    current = client.get('/api/v1/memory/settings').json()
    response = client.patch('/api/v1/memory/settings', json={
        'enabled': enabled, 'expected_generation': current['consent_generation']})
    assert response.status_code == 200, response.text
    return response.json()


def create_topic(client, name: str, aliases=None):
    response = client.post('/api/v1/memory/topics', json={'name': name, 'aliases': aliases or []})
    assert response.status_code == 201, response.text
    return response.json()


def new_session(client, topic_id: str | None = None) -> str:
    body = {} if topic_id is None else {'memory_topic_id': topic_id}
    response = client.post('/api/v1/sessions', json=body)
    assert response.status_code == 201, response.text
    return response.json()['id']


def ask(client, text: str, *, session_id=None, topic_id: str | None = None,
        clear_topic: bool = False, request_id=None):
    sid = session_id or new_session(client)
    payload = {'request_id': request_id or str(uuid4()), 'question': text,
               'knowledge_base_ids': []}
    if topic_id is not None:
        payload['memory_topic_id'] = topic_id
    if clear_topic:
        payload['clear_memory_topic'] = True
    response = client.post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 202, response.text
    return sid, response.json()


def op(attribute='profile.name', value='林舟', *, action='create', scope='global',
       quote=None, identity=None, topic_id=None, topic_name=None, new_topic_name=None,
       explicit_topic=False, conditions=None, valid_from=None, valid_to=None,
       update_kind='new', assertion_kind='fact', target_item_id=None,
       verification='user_stated'):
    return ExtractedOperation(
        action=action, attribute=attribute, value=value, scope=scope, quote=quote or '',
        identity=identity, topic_id=topic_id, topic_name=topic_name,
        new_topic_name=new_topic_name, explicit_topic=explicit_topic,
        conditions=conditions or [], valid_from=valid_from, valid_to=valid_to,
        update_kind=update_kind, assertion_kind=assertion_kind,
        target_item_id=target_item_id, verification=verification)


def extraction(*operations):
    return ExtractionResult(operations=list(operations))


def capture_job(engine, message_id=None):
    with Session(engine) as db:
        query = select(MemoryJob).where(MemoryJob.kind == 'capture').order_by(
            MemoryJob.created_at.desc())
        if message_id is not None:
            source = db.scalar(select(MemorySource).where(MemorySource.message_id == message_id))
            query = select(MemoryJob).where(MemoryJob.source_id == source.id)
        row = db.scalar(query.limit(1))
        return row.id if row is not None else None


def cleanup_job(engine, deletion_id=None):
    with Session(engine) as db:
        query = select(MemoryJob).where(MemoryJob.kind == 'cleanup').order_by(
            MemoryJob.created_at.desc())
        if deletion_id is not None:
            query = select(MemoryJob).where(MemoryJob.deletion_id == deletion_id)
        row = db.scalar(query.limit(1))
        return row.id if row is not None else None


def create_run(engine, owner_id: UUID, *, topic_id: UUID | None = None,
               question: str = '继续这个项目'):
    """Create a durable session plus a terminal run row for packet compilation."""
    with Session(engine) as db, db.begin():
        session_row = QASession(id=uuid4(), principal_id=owner_id, memory_topic_id=topic_id,
                                title='memory-test')
        db.add(session_row)
        db.flush()
        user = Message(id=uuid4(), session_id=session_row.id, request_id=uuid4(), role='user',
                       content=question)
        db.add(user)
        db.flush()
        answer = Message(id=uuid4(), session_id=session_row.id, request_id=user.request_id,
                         role='assistant', user_message_id=user.id, content='',
                         run_state='succeeded', stage='finished')
        db.add(answer)
        db.flush()
        return session_row.id, answer.id


def direct_apply(engine, settings, owner_id: UUID, text: str, operations, *,
                 session_id: UUID | None = None, source_seq: int | None = None,
                 topic_id: UUID | None = None, role: str = 'user',
                 explicit: bool = False, message_id: UUID | None = None,
                 created_at: datetime | None = None):
    """Apply candidates as the worker would after its lease/consent checks."""
    with Session(engine) as db, db.begin():
        if session_id is None:
            session_row = QASession(id=uuid4(), principal_id=owner_id, title='memory-test')
            db.add(session_row)
            db.flush()
        else:
            session_row = db.get(QASession, session_id)
        stamp = created_at or datetime.now(UTC)
        message = Message(id=message_id or uuid4(), session_id=session_row.id,
                          request_id=uuid4(), role=role, content=text, created_at=stamp)
        db.add(message)
        db.flush()
        subject = db.get(MemorySubject, owner_id)
        if subject is None:
            subject = MemorySubject(owner_id=owner_id, enabled=True, consent_generation=1,
                                    revocation_epoch=0)
            db.add(subject)
            db.flush()
        source = MemorySource(owner_id=owner_id, message_id=message.id,
            message_content_hash=policy.sha(text), message_created_at=stamp,
            source_seq=source_seq or int(stamp.timestamp() * 1_000_000),
            consent_generation=subject.consent_generation, status='eligible')
        db.add(source)
        db.flush()
        job = MemoryJob(owner_id=owner_id, kind='capture', source_id=source.id,
                        status='running', explicit=explicit, topic_hint_id=topic_id,
                        idempotency_key='direct:' + str(source.id))
        db.add(job)
        db.flush()
        result = apply_extraction(db, settings=settings, job=job, source=source,
            message=message, subject=subject, session_topic_id=topic_id,
            operations=operations, extracted_text=text)
        return result, message.id, source.id, job.id
