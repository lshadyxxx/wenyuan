"""Account behavior through HTTP, with persisted revocation and ownership checks."""
import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.accounts.models import Account, LoginSession
from app.modules.conversations.models import QASession, Message
from app.modules.qa.models import RunEvent
from app.modules.qa.executor import Execution, Executor, LostLease
from support.accounts import BOOTSTRAP_PASSWORD, PASSWORD
from support.documents import FakeStore


@pytest.fixture(params=['sqlite'] + (['postgres'] if os.environ.get('WENYUAN_TEST_POSTGRES') == '1' else []))
def env(tmp_path, request):
    path = (tmp_path / 'accounts.sqlite3').as_posix()
    database_url = f'sqlite+aiosqlite:///{path}'
    admin_engine = None
    if request.param == 'postgres':
        base = Settings()
        schema = 'accounts_' + uuid4().hex
        admin_engine = create_engine(base.database_url)
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
        database_url = make_url(base.database_url).update_query_dict({'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    settings = Settings(_env_file=None, database_url=database_url,
        redis_url='redis://127.0.0.1:1/0', outbox_dispatch_enabled=False,
        attachment_enabled=True, qa_executor_enabled=False,
        chat_model_base_url='https://fixture.invalid/v1', chat_model_name='fixture', chat_model_api_key='fixture')
    engine = create_engine(database_url.replace('+aiosqlite', '+pysqlite'))
    Base.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        old = QASession(id=uuid4(), title='匿名旧对话')
        db.add(old); db.flush(); old_id = old.id
        historical = Message(session_id=old.id, request_id=uuid4(), role='assistant', run_state='succeeded',
            content='原始回答', execution_context={'principal_id': None, 'proof': 'unchanged'})
        db.add(historical)
    app = create_app(settings)
    try:
        with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
            app.state.object_store.close(); app.state.object_store = FakeStore()
            yield client, app, engine, settings, old_id
    finally:
        engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
            admin_engine.dispose()


def signin(client, username='testadmin', password=BOOTSTRAP_PASSWORD, change=None):
    client.cookies.clear(); client.headers.pop('X-CSRF-Token', None)
    response = client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    if change:
        response = client.post('/api/v1/auth/password', json={'current_password': password, 'password': change})
        assert response.status_code == 200, response.text
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


def snapshot(client):
    return dict(client.cookies), client.headers.get('X-CSRF-Token', '')


def restore(client, state):
    client.cookies.clear(); client.cookies.update(state[0]); client.headers['X-CSRF-Token'] = state[1]


def create(client, username):
    response = client.post('/api/v1/accounts', json={'username': username})
    assert response.status_code == 201, response.text
    return response.json()


def test_bootstrap_forced_password_csrf_and_30_day_login(env):
    client, app, engine, settings, old_id = env
    assert client.get('/api/v1/sessions').status_code == 401
    assert client.get('/api/v1/health/live').status_code == 200
    response = signin(client)
    assert response.json()['account']['must_change_password']
    assert 'HttpOnly' in response.headers['set-cookie']
    assert 'Max-Age=2592000' in response.headers['set-cookie']
    assert 'SameSite=strict' in response.headers['set-cookie']
    expiry = datetime.fromisoformat(response.json()['expires_at'].replace('Z', '+00:00'))
    assert timedelta(days=29, hours=23) < expiry-datetime.now(UTC) <= timedelta(days=30)
    assert client.get('/api/v1/knowledge-bases').json()['code'] == 'password_change_required'
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/v1/auth/password', json={'current_password': BOOTSTRAP_PASSWORD, 'password': PASSWORD}).json()['code'] == 'csrf_invalid'
    signin(client, change=PASSWORD)
    assert client.get('/api/v1/sessions').json()['items'][0]['id'] == str(old_id)
    with Session(engine) as db:
        frozen = db.scalar(select(Message).where(Message.session_id == old_id))
        assert frozen.execution_context == {'principal_id': None, 'proof': 'unchanged'}
        assert db.scalar(select(QASession).where(QASession.id == old_id)).principal_id is not None
        for account in db.scalars(select(Account)):
            assert account.password_hash.startswith('scrypt$') and PASSWORD not in account.password_hash
        persisted_tokens = set(db.scalars(select(LoginSession.token_hash)))
        assert client.cookies.get('wenyuan_session') not in persisted_tokens
    # The cookie survives a new client; persisted server expiry stays authoritative.
    state = snapshot(client)
    with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as restarted:
        restore(restarted, state)
        assert restarted.get('/api/v1/auth/me').json()['account']['username'] == 'testadmin'
    restore(client, state)
    assert client.post('/api/v1/auth/logout').status_code == 204
    restore(client, state)
    assert client.get('/api/v1/auth/me').status_code == 401


def test_history_title_search_is_private_literal_and_paginated(env):
    client = env[0]
    signin(client, change=PASSWORD)
    member = create(client, 'history_member')
    endpoint = '/api/v1/sessions'
    client.post(endpoint, json={'title': 'SKU 10%_报价 管理员'})
    signin(client, 'history_member', member['temporary_password'], 'history-member-password')
    for title in ['SKU 10%_报价 一', 'SKU 10%_报价 二', 'SKU 100 报价']:
        assert client.post(endpoint, json={'title': title}).status_code == 201
    params = {'title': '  sku 10%_报价 ', 'limit': 1}
    first = client.get(endpoint, params=params).json()
    assert len(first['items']) == 1 and first['next_cursor']
    second = client.get(endpoint, params={**params, 'cursor': first['next_cursor']}).json()
    assert second['next_cursor'] is None
    assert {row['title'] for row in first['items'] + second['items']} == {'SKU 10%_报价 一', 'SKU 10%_报价 二'}
    assert client.get(endpoint, params={'title': '管理员'}).json()['items'] == []
    assert client.get(endpoint, params={'title': ' '}).json() == client.get(endpoint).json()


def test_shared_read_only_knowledge_private_chats_and_attachments(env):
    client, app, engine, settings, old_id = env
    signin(client, change=PASSWORD)
    alice, bob = create(client, 'alice'), create(client, 'bob')
    admin = snapshot(client)
    kb = client.post('/api/v1/knowledge-bases', json={'name': '全员知识库'}).json()['id']
    signin(client, 'alice', alice['temporary_password'], 'alice-private-password')
    alice_state = snapshot(client)
    assert client.get('/api/v1/sessions').json()['items'] == []
    sid = client.post('/api/v1/sessions', json={'title': 'Alice 私有'}).json()['id']
    assert client.get('/api/v1/sessions/'+str(old_id)).status_code == 404
    assert client.get('/api/v1/knowledge-bases').json()[0]['id'] == kb
    assert client.post('/api/v1/knowledge-bases', json={'name': '越权'}).status_code == 403
    assert client.patch('/api/v1/knowledge-bases/'+kb, json={'name': '越权', 'expected_edit_version': 1}).status_code == 403
    assert client.get('/api/v1/accounts').status_code == 403
    assert client.get('/api/v1/health/ready').status_code == 403
    assert client.get('/api/v1/tasks').status_code == 403
    # Inspect upload schema through the same OpenAPI contract as the frontend.
    from app.modules.attachments.contracts import AttachmentUploadManifest
    manifest = {'request_id': str(uuid4()), 'client_ids': [str(uuid4())]}
    parsed = AttachmentUploadManifest.model_validate(manifest)
    result = client.post(f'/api/v1/sessions/{sid}/attachments', data={'manifest': parsed.model_dump_json()}, files=[('files', ('private.txt', b'private source text', 'text/plain'))])
    assert result.status_code == 202, result.text
    items = client.get(f'/api/v1/sessions/{sid}/attachments').json()['items']
    assert len(items) == 1, result.text
    aid = items[0]['id']
    # Persist a queued request through the actual product API.
    settings.qa_executor_enabled = True
    result = client.post(f'/api/v1/sessions/{sid}/questions', json={'request_id': str(uuid4()), 'question': 'hello', 'knowledge_base_ids': []})
    assert result.status_code == 202, result.text
    rid = result.json()['assistant_message']['id']
    assert result.json()['assistant_message']['execution_context']['principal_id'] == alice['account']['id']
    for user_state in [admin]:
        restore(client, user_state)
        for path in [f'/api/v1/sessions/{sid}',f'/api/v1/sessions/{sid}/messages',f'/api/v1/sessions/{sid}/attachments',f'/api/v1/sessions/{sid}/attachments/{aid}',f'/api/v1/runs/{rid}',f'/api/v1/runs/{rid}/context',f'/api/v1/runs/{rid}/events']:
            assert client.get(path).status_code == 404, path
        assert client.post(f'/api/v1/runs/{rid}/stop').status_code == 404
        assert client.delete(f'/api/v1/sessions/{sid}').status_code == 404
    signin(client, 'bob', bob['temporary_password'], 'bob-private-password')
    assert client.get(f'/api/v1/sessions/{sid}').status_code == 404
    assert client.get(f'/api/v1/sessions/{sid}/attachments/{aid}/original?version='+items[0]['source_hash']).status_code == 404
    assert client.head(f'/api/v1/sessions/{sid}/attachments/{aid}/original?version='+items[0]['source_hash']).status_code == 404
    restore(client, alice_state)
    assert client.get(f'/api/v1/sessions/{sid}').status_code == 200


def test_disable_cancels_runs_revokes_all_devices_and_reenable_preserves_data(env):
    client, app, engine, settings, old_id = env
    signin(client, change=PASSWORD); member = create(client, 'member'); admin = snapshot(client)
    signin(client, 'member', member['temporary_password'], 'member-private-password'); device_one = snapshot(client)
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    signin(client, 'member', 'member-private-password'); device_two = snapshot(client)
    settings.qa_executor_enabled = True
    question = client.post(f'/api/v1/sessions/{sid}/questions', json={'request_id':str(uuid4()),'question':'hello','knowledge_base_ids':[]})
    assert question.status_code == 202, question.text
    rid = question.json()['assistant_message']['id']
    restore(client, admin)
    account_id = member['account']['id']
    assert client.patch('/api/v1/accounts/'+account_id, json={'enabled': False}).status_code == 200
    for device in [device_one, device_two]:
        restore(client, device)
        assert client.get('/api/v1/auth/me').status_code == 401
        assert client.get(f'/api/v1/runs/{rid}/events').status_code == 401
    with Session(engine) as db:
        run = db.get(Message, UUID(rid))
        assert run.run_state == 'cancelled' and run.error['code'] == 'account_disabled'
        assert db.scalar(select(RunEvent).where(RunEvent.run_id==UUID(rid),RunEvent.event_type=='run_finished'))
    restore(client, admin)
    assert client.patch('/api/v1/accounts/'+account_id, json={'enabled':True}).status_code == 200
    restore(client, device_two); assert client.get('/api/v1/auth/me').status_code == 401
    signin(client, 'member', 'member-private-password')
    assert client.get(f'/api/v1/sessions/{sid}').status_code == 200


def test_reset_password_expiry_role_and_validation(env):
    client, app, engine, settings, old_id = env
    signin(client, change=PASSWORD); admin = snapshot(client); member = create(client, 'resetuser')
    assert client.post('/api/v1/accounts', json={'username':'resetuser'}).status_code == 409
    assert client.post('/api/v1/accounts', json={'username':'another','role':'admin'}).status_code == 422
    assert client.post('/api/v1/accounts', json={'username':'../x'}).status_code == 422
    assert client.post('/api/v1/auth/register', json={}).status_code == 404
    admin_id = client.get('/api/v1/auth/me').json()['account']['id']
    assert client.patch('/api/v1/accounts/'+admin_id,json={'enabled':False}).json()['code']=='admin_protected'
    signin(client,'resetuser',member['temporary_password'],'resetuser-private-password'); previous=snapshot(client)
    restore(client,admin)
    reset=client.post('/api/v1/accounts/'+member['account']['id']+'/reset-password')
    assert reset.status_code==200 and 'no-store' in reset.headers['cache-control']
    temporary=reset.json()['temporary_password']
    restore(client,previous); assert client.get('/api/v1/auth/me').status_code==401
    signin(client,'resetuser',temporary)
    assert client.get('/api/v1/knowledge-bases').json()['code']=='password_change_required'
    signin(client,'resetuser',temporary,'new-private-password')
    with Session(engine) as db,db.begin():
        db.execute(update(LoginSession).where(LoginSession.account_id==UUID(member['account']['id'])).values(expires_at=datetime.now(UTC)-timedelta(seconds=1)))
    assert client.get('/api/v1/auth/me').status_code==401
    response=client.post('/api/v1/auth/login',json={'username':'resetuser','password':temporary})
    assert response.status_code==401


def test_login_budget_survives_valid_login_and_errors_hide_passwords(env):
    client, app, engine, settings, old_id = env
    for _ in range(10):
        response = client.post('/api/v1/auth/login', json={'username': 'missing', 'password': 'never-echo-this-secret'})
        assert response.status_code == 401 and 'never-echo-this-secret' not in response.text
    assert client.post('/api/v1/auth/login', json={'username': 'missing', 'password': 'x'}).status_code == 429
    signin(client, change=PASSWORD)
    from app.modules.accounts.models import LoginThrottle
    from app.modules.accounts.service import digest
    with Session(engine) as db:
        assert db.get(LoginThrottle, digest('ip:testclient')).attempts == 11
    response = client.post('/api/v1/auth/password', json={'current_password': PASSWORD, 'password': 'tiny-secret'})
    assert response.status_code == 422 and 'tiny-secret' not in response.text
    assert client.post('/api/v1/auth/login', headers={'Sec-Fetch-Site': 'cross-site'}, json={'username':'testadmin','password':PASSWORD}).status_code == 403


def test_disable_fences_late_output_and_reset_cancels_queued_work(env):
    client, app, engine, settings, _ = env
    signin(client, change=PASSWORD)
    member = create(client, 'fenced'); admin = snapshot(client)
    signin(client, 'fenced', member['temporary_password'], 'fenced-private-password')
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    settings.qa_executor_enabled = True
    def submit():
        response = client.post(f'/api/v1/sessions/{sid}/questions', json={'request_id':str(uuid4()),'question':'test','knowledge_base_ids':[]})
        assert response.status_code == 202, response.text
        return UUID(response.json()['assistant_message']['id'])
    rid = submit()
    executor = Executor(app.state.session_factory, settings)
    claim = client.portal.call(executor.claim)
    assert claim[0] == rid
    execution = Execution(executor.factory, settings, rid, executor.owner, claim[1])
    client.portal.call(execution.write, 'answer_delta', {'delta': 'before disable'})
    restore(client, admin)
    assert client.patch('/api/v1/accounts/'+member['account']['id'],json={'enabled':False}).status_code == 200
    with pytest.raises(LostLease):
        client.portal.call(execution.write, 'answer_delta', {'delta': 'must never persist'})
    with Session(engine) as db:
        run = db.get(Message, rid)
        assert run.content == 'before disable' and run.run_state == 'cancelled'
    assert client.patch('/api/v1/accounts/'+member['account']['id'],json={'enabled':True}).status_code == 200
    signin(client, 'fenced', 'fenced-private-password')
    queued = submit()
    restore(client, admin)
    assert client.post('/api/v1/accounts/'+member['account']['id']+'/reset-password').status_code == 200
    assert client.portal.call(executor.claim) is None
    with Session(engine) as db:
        assert db.get(Message, queued).error['code'] == 'password_reset'


def test_postgres_disable_waits_for_inflight_commit_then_fences_all_writes(env):
    client, app, engine, settings, _ = env
    if engine.dialect.name != 'postgresql':
        pytest.skip('Row lock race requires PostgreSQL')
    signin(client, change=PASSWORD)
    member = create(client, 'racer')
    signin(client, 'racer', member['temporary_password'], 'racer-private-password')
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    settings.qa_executor_enabled = True
    response = client.post(f'/api/v1/sessions/{sid}/questions', json={'request_id':str(uuid4()),'question':'test','knowledge_base_ids':[]})
    assert response.status_code == 202, response.text
    rid = UUID(response.json()['assistant_message']['id'])
    async def race():
        from app.modules.accounts.service import set_enabled
        executor = Executor(app.state.session_factory, settings)
        claim = await executor.claim()
        execution = Execution(executor.factory, settings, rid, executor.owner, claim[1])
        async with executor.factory() as writer, writer.begin():
            message = await execution.locked(writer)
            message.content = 'committed before disable'
            async def disable():
                async with executor.factory() as db:
                    await set_enabled(db, UUID(member['account']['id']), False)
            pending = asyncio.create_task(disable())
            # Observe the actual blocked PG lock, rather than relying on a sleep.
            for _ in range(100):
                async with executor.factory() as probe:
                    blocked = await probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE '%accounts%' AND pid <> pg_backend_pid()"))
                if blocked:
                    break
                await asyncio.sleep(0.02)
            assert blocked
        await asyncio.wait_for(pending, 5)
        with pytest.raises(LostLease):
            await execution.write('answer_delta', {'delta':'late output'})
        async with executor.factory() as db:
            row = await db.get(Message, rid)
            assert row.content == 'committed before disable' and row.run_state == 'cancelled'
    client.portal.call(race)
