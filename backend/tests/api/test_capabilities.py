import asyncio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from uuid import uuid4
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.modules.capabilities.models import CapabilityEntry
from tests.support.accounts import login_admin


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{(tmp_path / 'capabilities.sqlite3').as_posix()}",
        redis_url='redis://127.0.0.1:1/0', outbox_dispatch_enabled=False, qa_executor_enabled=False,
        chat_model_base_url='https://fixture.invalid/v1', chat_model_name='fixture', chat_model_api_key='fixture')
    engine = create_engine(settings.database_url.replace('+aiosqlite', '+pysqlite'))
    Base.metadata.create_all(engine)
    app = create_app(settings)
    try:
        with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
            app.state.object_store.close()
            yield client, settings
    finally:
        engine.dispose()


def test_scan_then_list_and_test_builtin(env):
    client, _ = env
    login_admin(client)
    scanned = client.post('/api/v1/capabilities/scan')
    assert scanned.status_code == 200, scanned.text
    assert scanned.json()['scanned'] >= 3
    items = client.get('/api/v1/capabilities').json()['items']
    entry = next(row for row in items if row['name'] == 'calc.quote_compare')
    assert entry['source'] == 'builtin' and entry['access'] == 'read'
    response = client.post(f"/api/v1/capabilities/{entry['id']}/test", json={'args': {
        'quantity': 800, 'as_of_date': '2026-11-11', 'quotes': []}})
    assert response.status_code == 200, response.text
    assert response.json()['result_kind'] == 'calc'
    assert response.json()['content']['outputs']['ranked'] == []
    assert client.post('/api/v1/capabilities/scan').json()['added'] == 0


def test_capabilities_require_admin(env):
    client, _ = env
    assert client.get('/api/v1/capabilities').status_code == 401
    assert client.post('/api/v1/capabilities/scan').status_code == 401


def test_member_sees_granted_disabled_skill_but_cannot_enable_it(env):
    client, _ = env
    login_admin(client)
    created = client.post('/api/v1/accounts', json={'username': 'toggle-member'}).json()
    skill = client.get('/api/v1/skills').json()['items'][0]
    path = f"/api/v1/capabilities/{skill['id']}"
    assert client.put(f'{path}/grants', json={'account_ids': [created['account']['id']]}).status_code == 200
    assert client.put(f'{path}/enabled', json={'enabled': False}).status_code == 200
    auth = client.post('/api/v1/auth/login', json={'username': 'toggle-member', 'password': created['temporary_password']})
    assert auth.status_code == 200
    client.headers['X-CSRF-Token'] = auth.json()['csrf_token']
    password = client.post('/api/v1/auth/password', json={'current_password': created['temporary_password'], 'password': 'member-changed-password'})
    assert password.status_code == 200
    client.headers['X-CSRF-Token'] = password.json()['csrf_token']
    catalog = client.get('/api/v1/skills').json()['items']
    assert [(item['id'], item['enabled'], item['executable']) for item in catalog] == [(skill['id'], False, False)]
    denied = client.put(f'{path}/enabled', json={'enabled': True})
    assert denied.status_code == 403 and denied.json()['code'] == 'admin_required'


def test_unknown_capability_test_surfaces_gap(env):
    client, _ = env
    login_admin(client)
    response = client.post('/api/v1/capabilities/00000000-0000-0000-0000-000000000000/test', json={'args': {}})
    assert response.status_code == 200, response.text
    assert response.json()['result_kind'] == 'capability_gap'


def test_skill_details_grants_and_bindings(env):
    client, _ = env
    admin = login_admin(client)
    client.post('/api/v1/capabilities/scan')
    items = client.get('/api/v1/skills').json()['items']
    assert {item['name'] for item in items} == {'new-product-profit', 'supplier-quote-compare', 'reorder-final-review'}
    entry_id = items[0]['id']
    detail = client.get(f'/api/v1/capabilities/{entry_id}').json()
    assert detail['body'] and detail['manifest']['inputs']
    assert client.put(f'/api/v1/capabilities/{entry_id}/grants', json={'account_ids': [admin['id']]}).json() == {'account_ids': []}
    assert client.put(f'/api/v1/capabilities/{entry_id}/knowledge-bases', json={'knowledge_base_ids': []}).status_code == 200
    assert client.post(f'/api/v1/capabilities/{entry_id}/test', json={'args': {}}).status_code == 422


def test_manual_disable_survives_discovery_and_blocks_tool_test(env, monkeypatch):
    client, settings = env
    login_admin(client)
    tool_id = uuid4()
    with create_engine(settings.database_url.replace('+aiosqlite', '+pysqlite')).begin() as db:
        db.execute(CapabilityEntry.__table__.insert(), dict(id=tool_id, source='mcp',
            name='demo-erp.get_fx_rate', server_id='demo-erp', access='read', status='registered',
            manifest={'title': '查询汇率'}))

    from app.modules.capabilities import registry
    original_discover = registry.discover_sources

    async def discover(config):
        entries, unavailable = await original_discover(config)
        return [*entries, dict(source='mcp', name='demo-erp.get_fx_rate', server_id='demo-erp',
            manifest={'title': '查询汇率'})], unavailable

    async def unexpected_call(*args, **kwargs):
        pytest.fail('A disabled tool reached the remote invocation path')

    monkeypatch.setattr(registry, 'discover_sources', discover)
    monkeypatch.setattr(registry.CapabilityRegistry, 'call_remote', unexpected_call)
    path = f'/api/v1/capabilities/{tool_id}'
    assert client.put(f'{path}/enabled', json={'enabled': False}).json() == {'enabled': False}
    assert client.post('/api/v1/capabilities/scan').status_code == 200
    result = client.post(f'{path}/test', json={'args': {}}).json()
    assert result['status'] == 'denied'
    assert result['content']['error']['code'] == 'tool_disabled'
    tool = client.get(path).json()
    assert tool['status'] == 'registered' and tool['enabled'] is False
    profit = next(item for item in client.get('/api/v1/skills').json()['items'] if item['name'] == 'new-product-profit')
    assert profit['executable'] is False and profit['unavailable_reason'] == '查询汇率已停用'
    assert client.put(f'{path}/enabled', json={'enabled': True}).json() == {'enabled': True}
    skill_path = f"/api/v1/capabilities/{profit['id']}/enabled"
    assert client.put(skill_path, json={'enabled': False}).json() == {'enabled': False}
    disabled_skill = next(item for item in client.get('/api/v1/skills').json()['items'] if item['id'] == profit['id'])
    assert disabled_skill['enabled'] is False and disabled_skill['unavailable_reason'] == '此 Skill 已被管理员停用'
    assert client.get(path).json()['enabled'] is True
