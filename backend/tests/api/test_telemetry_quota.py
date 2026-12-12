"""Quota and alert endpoints: admin only, CSRF on writes, field errors, and acknowledgement flow."""
from datetime import UTC, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.telemetry import usage as periods
from app.modules.telemetry.models import TraceSpan
from support.accounts import login_admin

QUOTA = '/api/v1/telemetry/quota'
ALERTS = '/api/v1/telemetry/alerts'
EMPTY = dict(workspace_day=None, workspace_month=None, account_day=None, account_month=None, warn_ratio=80)


@pytest.fixture
def env(tmp_path):
    path = (tmp_path / 'quota.sqlite3').as_posix()
    settings = Settings(_env_file=None, database_url=f'sqlite+aiosqlite:///{path}', qa_executor_enabled=False,
        outbox_dispatch_enabled=False, redis_url='redis://127.0.0.1:1/0')
    engine = create_engine(f'sqlite+pysqlite:///{path}')
    Base.metadata.create_all(engine)
    with TestClient(create_app(settings)) as client:
        login_admin(client)
        created = client.post('/api/v1/accounts', json={'username': 'member-q'}).json()
        admin_state = (dict(client.cookies), client.headers['X-CSRF-Token'])
        yield client, engine, created, admin_state
    engine.dispose()


def as_member(client, created):
    client.cookies.clear()
    auth = client.post('/api/v1/auth/login', json={'username': 'member-q', 'password': created['temporary_password']})
    client.headers['X-CSRF-Token'] = auth.json()['csrf_token']
    changed = client.post('/api/v1/auth/password', json={'current_password': created['temporary_password'],
        'password': 'member-changed-password'})
    assert changed.status_code == 200, changed.text
    client.headers['X-CSRF-Token'] = changed.json()['csrf_token']


def add_tokens(engine, account_id, tokens):
    # Just after Beijing midnight today, so the span is inside today's and this month's windows.
    started = periods.day_start(periods.today()).astimezone(UTC) + timedelta(seconds=1)
    with Session(engine) as db, db.begin():
        db.add(TraceSpan(id=uuid4(), trace_id=uuid4(), account_id=account_id, kind='chat', operation='chat',
            purpose='answer', started_at=started, duration_ms=1, status='ok', input_tokens=tokens - 10,
            output_tokens=10))
    return started


def test_member_and_anonymous_are_rejected(env):
    client, _, created, _ = env
    as_member(client, created)
    calls = [('get', QUOTA, None), ('put', QUOTA, EMPTY), ('get', ALERTS, None), ('get', f'{ALERTS}/summary', None),
        ('post', f'{ALERTS}/{uuid4()}/ack', None), ('post', f'{ALERTS}/ack-all', None)]
    for method, path, body in calls:
        response = getattr(client, method)(path, **({'json': body} if body is not None else {}))
        assert (response.status_code, response.json()['code']) == (403, 'admin_required'), (method, path)
    client.cookies.clear()
    for method, path, body in calls:
        assert getattr(client, method)(path, **({'json': body} if body is not None else {})).status_code == 401


def test_writes_require_csrf(env):
    client, _, _, _ = env
    token = client.headers.pop('X-CSRF-Token')
    for response in (client.put(QUOTA, json={**EMPTY, 'workspace_day': 10}), client.post(f'{ALERTS}/ack-all')):
        assert (response.status_code, response.json()['code']) == (403, 'csrf_invalid')
    client.headers['X-CSRF-Token'] = token
    assert client.get(QUOTA).json()['workspace_day'] is None


def test_quota_defaults_validation_and_save(env):
    client, _, _, _ = env
    assert client.get(QUOTA).json() == {**EMPTY, 'updated_by': None, 'updated_at': None}
    invalid = client.put(QUOTA, json={**EMPTY, 'workspace_day': 1000, 'workspace_month': 10, 'warn_ratio': 100})
    assert invalid.status_code == 422
    assert invalid.json()['code'] == 'invalid_quota'
    assert [item['field'] for item in invalid.json()['details']['fields']] == ['workspace_month', 'warn_ratio']
    typed = client.put(QUOTA, json={**EMPTY, 'workspace_day': '1000'})
    assert (typed.status_code, typed.json()['code']) == (422, 'validation_error')
    assert client.put(QUOTA, json={**EMPTY, 'surprise': 1}).status_code == 422
    saved = client.put(QUOTA, json={**EMPTY, 'account_day': 5000, 'warn_ratio': 70})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body['account_day'], body['warn_ratio'], body['updated_by']) == (5000, 70, 'testadmin')
    assert client.get(QUOTA).json() == body


def test_save_judges_immediately_and_ack_clears_unread(env):
    client, engine, created, _ = env
    member_id = UUID(created['account']['id'])
    started = add_tokens(engine, member_id, 900)
    add_tokens(engine, None, 50)  # counts only towards the workspace
    assert client.get(f'{ALERTS}/summary').json() == {'unread': 0}
    assert client.put(QUOTA, json={**EMPTY, 'account_day': 1000, 'workspace_day': 900}).status_code == 200
    assert client.get(f'{ALERTS}/summary').json() == {'unread': 2}
    alerts = client.get(ALERTS).json()
    assert [(item['scope'], item['level'], item['used_tokens'], item['username']) for item in alerts['open']] == [
        ('workspace', 'alert', 950, None), ('account', 'warn', 900, 'member-q')]
    account_item = alerts['open'][1]
    assert account_item['account_id'] == str(member_id)
    assert account_item['triggered_at'].replace('Z', '+00:00') == started.isoformat()
    acked = client.post(f'{ALERTS}/{account_item["id"]}/ack')
    assert acked.status_code == 200, acked.text
    assert [item['scope'] for item in acked.json()['open']] == ['workspace']
    assert acked.json()['acknowledged'][0]['acknowledged_by'] == 'testadmin'
    assert client.get(f'{ALERTS}/summary').json() == {'unread': 1}
    missing = client.post(f'{ALERTS}/{uuid4()}/ack')
    assert (missing.status_code, missing.json()['code']) == (404, 'alert_not_found')
    everything = client.post(f'{ALERTS}/ack-all')
    assert everything.status_code == 200 and everything.json()['open'] == []
    assert len(everything.json()['acknowledged']) == 2
    assert client.get(f'{ALERTS}/summary').json() == {'unread': 0}
