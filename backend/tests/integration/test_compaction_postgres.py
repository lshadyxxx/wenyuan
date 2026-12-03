"""Real PostgreSQL long-session compaction: audited summary, invalidation, unique active.

Run with WENYUAN_TEST_POSTGRES=1. The fixture creates a disposable schema and
never touches the application database. The summary model is deterministic; this
test proves executor/database/event behavior, not supplier summary quality.
"""
import asyncio
from datetime import timedelta
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.conversations.models import Message
from app.modules.qa import service
from app.modules.qa.models import ConversationSummary
from support.documents import FakeStore
from support.qa import FakeModels, execute


class SummaryModel(FakeModels):
    def __init__(self, summary='更早对话摘要：用户关注退货期限。', output='收到。'):
        super().__init__()
        self.summary, self.output = summary, output
        self.summary_calls = []

    async def invoke(self, messages, *, max_output_tokens=None):
        self.summary_calls.append(messages)
        return SimpleNamespace(content=self.summary)

    async def rewrite(self, *args):
        raise AssertionError('Plain path must not rewrite')


@pytest.fixture
def world():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 for an isolated local PostgreSQL schema')
    base = Settings()
    url = make_url(os.environ.get('WENYUAN_CHAT_MODES_POSTGRES_URL', base.database_url))
    schema = 'compaction_pg_' + uuid4().hex
    admin = create_engine(url, connect_args={'connect_timeout': 3})
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    scoped_url = url.update_query_dict({'options': f'-csearch_path={schema}'})
    engine = create_engine(scoped_url)
    settings = Settings(_env_file=None, database_url=scoped_url.render_as_string(hide_password=False),
        qa_executor_enabled=False, outbox_dispatch_enabled=False, indexing_enabled=False,
        chat_model_base_url='https://chat.test/v1', chat_model_name='test', chat_model_api_key='test-only',
        embedding_model_base_url='', embedding_model_name='', embedding_model_api_key='', milvus_uri='',
        rerank_model_base_url='', rerank_model_name='', rerank_model_api_key='', redis_url='redis://127.0.0.1:1/0')
    try:
        Base.metadata.create_all(engine)
        app = create_app(settings)
        with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
            from support.accounts import login_admin
            login_admin(client)
            store = FakeStore()
            app.state.object_store.close()
            app.state.object_store = store
            settings.qa_executor_enabled = True
            yield client, store, engine, None, settings
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


def seed(world, turns, sid=None):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    stamp = service.now() - timedelta(minutes=60)
    with Session(world[2]) as db, db.begin():
        for index in range(turns):
            user = Message(id=uuid4(), session_id=UUID(sid), request_id=uuid4(), role='user',
                content=f'历史问题{index}', attempt_no=1, created_at=stamp + timedelta(minutes=index))
            db.add(user)
            db.flush()
            db.add(Message(session_id=UUID(sid), request_id=user.request_id, role='assistant',
                user_message_id=user.id, content=f'历史答案{index}', run_state='succeeded',
                attempt_no=1, created_at=user.created_at + timedelta(seconds=1)))
    return sid


def ask_and_run(world, sid, model, question='我现在该做什么'):
    client = world[0]
    response = client.post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': question, 'knowledge_base_ids': []})
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    client.portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    return client.get('/api/v1/runs/' + rid).json()


def active_rows(world):
    with Session(world[2]) as db:
        return db.scalars(select(ConversationSummary).where(ConversationSummary.status == 'active')).all()


def test_postgres_long_session_summary_is_audited_and_not_evidence(world):
    sid = seed(world, 20)
    model = SummaryModel()
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    assert len(model.summary_calls) == 1
    assert '【更早对话压缩摘要｜派生文本】' in str(model.prompts)
    assert run['source_references'] == [] and run['knowledge_references'] == []
    rows = active_rows(world)
    assert len(rows) == 1 and rows[0].covered_count == 8 and rows[0].generation == 1
    audit = run['turn_context']['coverage']['history_summary']
    assert audit['summary_id'] == str(rows[0].id) and audit['covered_rounds'] == 8
    stream = world[0].get(f"/api/v1/runs/{run['id']}/events").text
    assert 'event: history_compaction' in stream
    assert '"status": "started"' in stream and '"status": "updated"' in stream


def test_postgres_edited_covered_answer_invalidates_and_rebuilds(world):
    sid = seed(world, 20)
    first = ask_and_run(world, sid, SummaryModel())
    assert first['run_state'] == 'succeeded'
    with Session(world[2]) as db, db.begin():
        covered = db.scalars(select(Message).where(Message.session_id == UUID(sid),
            Message.role == 'assistant', Message.run_state == 'succeeded').order_by(
            Message.created_at.asc())).first()
        covered.content += ' 已修改'
    second = ask_and_run(world, sid, SummaryModel())
    assert second['run_state'] == 'succeeded'
    with Session(world[2]) as db:
        rows = db.scalars(select(ConversationSummary).order_by(
            ConversationSummary.created_at.asc())).all()
    assert len([row for row in rows if row.status == 'active']) == 1
    assert any(row.status == 'invalidated' and row.invalidation_reason == 'source_changed' for row in rows)
    assert active_rows(world)[0].covered_count >= 8


def test_postgres_unique_active_summary_is_enforced(world):
    sid = seed(world, 4)
    with Session(world[2]) as db, db.begin():
        db.add(ConversationSummary(session_id=UUID(sid), status='active', generation=1,
            origin_user_id=uuid4(), origin_answer_id=uuid4(),
            covered_rounds=[dict(user_id=str(uuid4()), answer_id=str(uuid4()), sha256='a' * 64)],
            covered_hash='b' * 64, covered_count=1, summary='fixture',
            prompt_version='conversation_summary_v1', model_name='test',
            estimated_input_bytes=1, created_at=service.now()))
    with pytest.raises(IntegrityError):
        with Session(world[2]) as db, db.begin():
            db.add(ConversationSummary(session_id=UUID(sid), status='active', generation=2,
                origin_user_id=uuid4(), origin_answer_id=uuid4(),
                covered_rounds=[dict(user_id=str(uuid4()), answer_id=str(uuid4()), sha256='c' * 64)],
                covered_hash='d' * 64, covered_count=1, summary='fixture2',
                prompt_version='conversation_summary_v1', model_name='test',
                estimated_input_bytes=1, created_at=service.now()))
