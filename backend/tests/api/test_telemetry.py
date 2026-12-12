"""Trace and usage reads: role scoping, no content, Beijing periods, paging and filters."""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.telemetry.models import TraceSpan
from support.accounts import login_admin

SECRET_QUESTION = '机密提问-不得出现在接口里'
SECRET_ANSWER = '机密回答-不得出现在接口里'


@pytest.fixture
def env(tmp_path):
    path = (tmp_path / 'telemetry.sqlite3').as_posix()
    settings = Settings(_env_file=None, database_url=f'sqlite+aiosqlite:///{path}', qa_executor_enabled=False,
        outbox_dispatch_enabled=False, redis_url='redis://127.0.0.1:1/0')
    engine = create_engine(f'sqlite+pysqlite:///{path}')
    Base.metadata.create_all(engine)
    with TestClient(create_app(settings)) as client:
        admin = login_admin(client)
        created = client.post('/api/v1/accounts', json={'username': 'member-a'}).json()
        admin_state = (dict(client.cookies), client.headers['X-CSRF-Token'])
        yield client, engine, UUID(admin['id']), created, admin_state
    engine.dispose()


def as_member(client, created):
    client.cookies.clear()
    auth = client.post('/api/v1/auth/login', json={'username': 'member-a', 'password': created['temporary_password']})
    assert auth.status_code == 200, auth.text
    client.headers['X-CSRF-Token'] = auth.json()['csrf_token']
    changed = client.post('/api/v1/auth/password', json={'current_password': created['temporary_password'],
        'password': 'member-changed-password'})
    assert changed.status_code == 200, changed.text
    client.headers['X-CSRF-Token'] = changed.json()['csrf_token']


def as_admin(client, state):
    client.cookies.clear()
    client.cookies.update(state[0])
    client.headers['X-CSRF-Token'] = state[1]


def add_run(engine, owner, created_at, *, state='succeeded', spans=(), skill=None, error=None):
    with Session(engine) as db, db.begin():
        session = QASession(id=uuid4(), principal_id=owner, title='t')
        db.add(session)
        db.flush()
        user = Message(id=uuid4(), session_id=session.id, request_id=uuid4(), role='user',
            content=SECRET_QUESTION, created_at=created_at)
        db.add(user)
        db.flush()
        context = {'question': SECRET_QUESTION}
        if skill:
            context.update(skill={'entry_id': str(uuid4()), 'name': skill}, skill_task={'id': str(uuid4())})
        run = Message(id=uuid4(), session_id=session.id, request_id=user.request_id, role='assistant',
            user_message_id=user.id, content=SECRET_ANSWER, run_state=state, execution_context=context, error=error or {},
            created_at=created_at + timedelta(seconds=1), updated_at=created_at + timedelta(seconds=4))
        db.add(run)
        db.flush()
        for values in spans:
            db.add(TraceSpan(**{**dict(id=uuid4(), trace_id=run.id, account_id=owner, kind='chat',
                operation='chat', purpose='answer', method='stream', started_at=created_at + timedelta(seconds=2),
                duration_ms=10, status='ok', input_tokens=100, output_tokens=20, cost_micro=300,
                currency='CNY'), **values}))
        return run.id


def account_id(engine, username):
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == username))


def no_content(response):
    assert SECRET_QUESTION not in response.text and SECRET_ANSWER not in response.text
    assert 'content_ref' not in response.text and 'request_sha256' not in response.text


def test_unauthenticated_requests_are_rejected(env):
    client = env[0]
    client.cookies.clear()
    for path in ('/api/v1/telemetry/runs', f'/api/v1/telemetry/runs/{uuid4()}/spans', '/api/v1/telemetry/usage'):
        assert client.get(path).status_code == 401


def test_admin_sees_all_member_sees_own_and_not_found_for_others(env):
    client, engine, admin_id, created, admin_state = env
    member_id = UUID(created['account']['id'])
    now = datetime.now(UTC)
    admin_run = add_run(engine, admin_id, now - timedelta(minutes=5), spans=[{}])
    member_run = add_run(engine, member_id, now - timedelta(minutes=3), spans=[{},
        dict(kind='tool', operation='execute_tool', purpose='skill_act', method=None, tool_name='demo.get',
            input_tokens=None, output_tokens=None, cost_micro=None, currency=None,
            started_at=now - timedelta(minutes=2))], skill='new-product-profit')
    response = client.get('/api/v1/telemetry/runs')
    assert response.status_code == 200, response.text
    no_content(response)
    items = {item['id']: item for item in response.json()['items']}
    assert set(items) == {str(admin_run), str(member_run)}
    member_item = items[str(member_run)]
    assert (member_item['username'], member_item['kind'], member_item['skill_name']) == (
        'member-a', 'skill', 'new-product-profit')
    assert (member_item['model_calls'], member_item['tool_calls'], member_item['input_tokens'],
        member_item['output_tokens'], member_item['cost_micro'], member_item['currency']) == (1, 1, 100, 20, 300, 'CNY')
    assert (member_item['status'], member_item['duration_ms'], member_item['missing_usage']) == ('succeeded', 3000, 0)
    assert items[str(admin_run)]['kind'] == 'qa' and items[str(admin_run)]['skill_name'] is None
    filtered = client.get('/api/v1/telemetry/runs', params={'account_id': str(member_id)}).json()['items']
    assert [item['id'] for item in filtered] == [str(member_run)]
    spans = client.get(f'/api/v1/telemetry/runs/{member_run}/spans')
    no_content(spans)
    assert [item['kind'] for item in spans.json()['items']] == ['chat', 'tool']

    as_member(client, created)
    own = client.get('/api/v1/telemetry/runs', params={'account_id': str(admin_id)})
    assert [item['id'] for item in own.json()['items']] == [str(member_run)]
    assert client.get(f'/api/v1/telemetry/runs/{member_run}/spans').status_code == 200
    hidden = client.get(f'/api/v1/telemetry/runs/{admin_run}/spans')
    assert hidden.status_code == 404 and hidden.json()['code'] == 'run_not_found'
    assert client.get(f'/api/v1/telemetry/runs/{uuid4()}/spans').status_code == 404
    usage = client.get('/api/v1/telemetry/usage').json()
    assert usage['day']['workspace_tokens'] is None and usage['day']['workspace_missing_usage'] is None
    assert [(item['username'], item['tokens']) for item in usage['day']['accounts']] == [('member-a', 120)]
    as_admin(client, admin_state)


def test_background_span_is_in_run_detail_and_counts_for_the_account(env):
    client, engine, admin_id, created, _ = env
    member_id = UUID(created['account']['id'])
    now = datetime.now(UTC) - timedelta(minutes=2)
    run = add_run(engine, member_id, now, spans=[{}, dict(purpose='memory_extract', method='invoke_sync',
        background=True, started_at=now + timedelta(minutes=1), input_tokens=40, output_tokens=5)])
    spans = client.get(f'/api/v1/telemetry/runs/{run}/spans').json()['items']
    assert [(item['purpose'], item['background']) for item in spans] == [('answer', False), ('memory_extract', True)]
    day = client.get('/api/v1/telemetry/usage').json()['day']
    assert day['workspace_tokens'] == 165
    assert [(item['username'], item['tokens']) for item in day['accounts']] == [('member-a', 165)]


def test_beijing_day_and_month_boundaries(env):
    client, engine, admin_id, _, _ = env
    # 2026-11-30 23:59 and 2026-12-01 00:01 Beijing time, i.e. 15:59 and 16:01 UTC.
    before = datetime(2026, 11, 30, 15, 59, tzinfo=UTC)
    after = datetime(2026, 11, 30, 16, 1, tzinfo=UTC)
    add_run(engine, admin_id, before - timedelta(seconds=10), spans=[dict(started_at=before, input_tokens=10,
        output_tokens=1)])
    add_run(engine, admin_id, before - timedelta(seconds=5), spans=[dict(started_at=after, input_tokens=20,
        output_tokens=2)])
    november = client.get('/api/v1/telemetry/usage', params={'date': '2026-11-30'}).json()
    december = client.get('/api/v1/telemetry/usage', params={'date': '2026-12-01'}).json()
    assert (november['day']['start'], november['day']['end']) == ('2026-11-30', '2026-12-01')
    assert (november['day']['workspace_tokens'], november['month']['workspace_tokens']) == (11, 11)
    assert (december['day']['workspace_tokens'], december['month']['workspace_tokens']) == (22, 22)
    assert (december['month']['start'], december['month']['end']) == ('2026-12-01', '2027-01-01')


def test_missing_usage_is_excluded_and_counted(env):
    client, engine, admin_id, _, _ = env
    now = datetime.now(UTC) - timedelta(minutes=1)
    run = add_run(engine, admin_id, now, spans=[{}, dict(input_tokens=None, output_tokens=None),
        dict(kind='tool', operation='execute_tool', input_tokens=None, output_tokens=None)])
    day = client.get('/api/v1/telemetry/usage').json()['day']
    assert (day['workspace_tokens'], day['workspace_missing_usage']) == (120, 1)
    only_missing = client.get('/api/v1/telemetry/runs', params={'missing_usage': 'true'}).json()['items']
    assert [(item['id'], item['missing_usage']) for item in only_missing] == [(str(run), 1)]


def test_cursor_paging_and_filters(env):
    client, engine, admin_id, _, _ = env
    base = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)  # 10:00 Beijing on 12-09
    ids = [add_run(engine, admin_id, base + timedelta(minutes=index)) for index in range(5)]
    failed = add_run(engine, admin_id, base + timedelta(minutes=10), state='failed')
    running = add_run(engine, admin_id, base + timedelta(minutes=11), state='running')
    interrupted = add_run(engine, admin_id, base + timedelta(minutes=12), state='interrupted')
    earlier = add_run(engine, admin_id, base - timedelta(days=2))
    seen, cursor = [], None
    while True:
        params = {'from': '2026-12-09', 'to': '2026-12-09', 'limit': 3}
        if cursor:
            params['cursor'] = cursor
        page = client.get('/api/v1/telemetry/runs', params=params).json()
        seen += [item['id'] for item in page['items']]
        cursor = page['next_cursor']
        if not cursor:
            break
    expected = [interrupted, running, failed, *reversed(ids)]
    assert seen == [str(value) for value in expected]
    assert str(earlier) not in seen
    statuses = {status: [item['id'] for item in client.get('/api/v1/telemetry/runs',
        params={'status': status, 'from': '2026-12-09'}).json()['items']]
        for status in ('failed', 'running', 'interrupted')}
    assert statuses == {'failed': [str(failed)], 'running': [str(running)], 'interrupted': [str(interrupted)]}
    detail = client.get('/api/v1/telemetry/runs', params={'status': 'running'}).json()['items'][0]
    assert detail['duration_ms'] is None
    assert client.get('/api/v1/telemetry/runs', params={'limit': 101}).status_code == 422
    assert client.get('/api/v1/telemetry/runs', params={'cursor': 'bad'}).json()['code'] == 'invalid_cursor'


def test_runs_carry_the_stored_failure_reason(env):
    client, engine, admin_id, _, _ = env
    base = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
    failed = add_run(engine, admin_id, base, state='failed',
        error={'code': 'plan_invalid', 'message': '本轮任务规划未完成，请重试。'})
    cancelled = add_run(engine, admin_id, base + timedelta(minutes=1), state='cancelled',
        error={'code': 'user_cancelled', 'message': '回答已停止，已保存内容保留；可手动重试。'})
    ok = add_run(engine, admin_id, base + timedelta(minutes=2))
    no_code = add_run(engine, admin_id, base + timedelta(minutes=3), state='failed', error={'message': SECRET_ANSWER})
    interrupted = add_run(engine, admin_id, base + timedelta(minutes=4), state='interrupted',
        error={'code': 'execution_lost', 'message': '执行已中断。'})
    response = client.get('/api/v1/telemetry/runs', params={'from': '2026-12-09', 'to': '2026-12-09'})
    items = {item['id']: (item['error_code'], item['error_message']) for item in response.json()['items']}
    assert items == {str(failed): ('plan_invalid', '本轮任务规划未完成，请重试。'),
        str(cancelled): ('user_cancelled', '回答已停止，已保存内容保留；可手动重试。'),
        str(interrupted): ('execution_lost', '执行已中断。'), str(ok): (None, None), str(no_code): (None, None)}
    no_content(response)
