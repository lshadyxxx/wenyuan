"""Q1 concurrency on a disposable PG schema; no provider calls or service changes."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.conversations.models import Message
from app.modules.qa import retrieval, service
from app.modules.qa.executor import Execution, Executor, LostLease
from support.documents import FakeStore
from support.qa import FakeModels, execute


@pytest.fixture
def world():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 for an isolated local PostgreSQL schema')
    # Root .env supplies the local PostgreSQL credentials; optional URL overrides.
    base = Settings()
    url = make_url(os.environ.get('WENYUAN_CHAT_MODES_POSTGRES_URL', base.database_url))
    schema = 'chat_modes_q1_' + uuid4().hex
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


def question(world):
    client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    payload = dict(request_id=str(uuid4()), question='hello', knowledge_base_ids=[])
    return sid, payload


def test_plain_identical_requests_create_one_run_without_retrieval(world, monkeypatch):
    sid, payload = question(world)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload), range(2)))
    assert [reply.status_code for reply in replies] == [202, 202]
    assert replies[0].json() == replies[1].json()
    with Session(world[2]) as db:
        assert len(db.scalars(select(Message)).all()) == 2
    search = Mock(side_effect=AssertionError('No vector search in plain'))
    model = FakeModels()
    model.output = 'Hello.'
    model.embed = Mock(side_effect=AssertionError('No embedding in plain'))
    model.rerank = Mock(side_effect=AssertionError('No rerank in plain'))
    model.rewrite = Mock(side_effect=AssertionError('No retrieval rewrite in plain'))
    rid = replies[0].json()['assistant_message']['id']
    world[0].portal.call(execute, world, rid, model, search)
    assert world[0].get('/api/v1/runs/' + rid).json()['run_state'] == 'succeeded'
    search.assert_not_called()
    model.embed.assert_not_called()
    model.rerank.assert_not_called()
    model.rewrite.assert_not_called()


def test_plain_distinct_request_race_has_one_active_answer(world):
    sid, payload = question(world)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: world[0].post(f'/api/v1/sessions/{sid}/questions',
            json={**payload, 'request_id': str(uuid4())}), range(2)))
    assert sorted(reply.status_code for reply in replies) == [202, 409]
    assert next(reply for reply in replies if reply.status_code == 409).json()['code'] == 'session_busy'
    with Session(world[2]) as db:
        assert len(db.scalars(select(Message)).all()) == 2


def test_plain_expired_lease_manual_retry_remains_linked_and_idempotent(world):
    sid, payload = question(world)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    original = response.json()['assistant_message']
    rid = UUID(original['id'])
    async def expire():
        executor = Executor(world[0].app.state.session_factory, world[4])
        _, epoch = await executor.claim()
        with Session(world[2]) as db, db.begin():
            db.get(Message, rid).lease_until = service.now() - timedelta(seconds=1)
        assert await Executor(executor.factory, world[4]).claim() is None
        late = Execution(executor.factory, world[4], rid, executor.owner, epoch, models=FakeModels())
        with pytest.raises(LostLease):
            await late.write('answer_delta', {'delta': 'late'})
    world[0].portal.call(expire)
    assert world[0].get('/api/v1/runs/' + str(rid)).json()['run_state'] == 'interrupted'
    request = {'request_id': str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: world[0].post(f'/api/v1/runs/{rid}/retry', json=request), range(2)))
    assert [reply.status_code for reply in replies] == [202, 202]
    assert replies[0].json() == replies[1].json()
    new = replies[0].json()['assistant_message']
    assert new['execution_context'] == original['execution_context']
    assert new['user_message_id'] == original['user_message_id']
    assert new['retry_of_message_id'] == str(rid) and new['attempt_no'] == 2
    model = FakeModels()
    model.output = 'Hello after explicit retry.'
    world[0].portal.call(execute, world, new['id'], model, Mock(side_effect=AssertionError('No retrieval')))
    assert world[0].get('/api/v1/runs/' + new['id']).json()['run_state'] == 'succeeded'
