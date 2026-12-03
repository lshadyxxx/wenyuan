import asyncio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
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
    assert {item['name'] for item in items} == {'new-product-profit', 'supplier-quote-compare'}
    entry_id = items[0]['id']
    detail = client.get(f'/api/v1/capabilities/{entry_id}').json()
    assert detail['body'] and detail['manifest']['inputs']
    assert client.put(f'/api/v1/capabilities/{entry_id}/grants', json={'account_ids': [admin['id']]}).json() == {'account_ids': []}
    assert client.put(f'/api/v1/capabilities/{entry_id}/knowledge-bases', json={'knowledge_base_ids': []}).status_code == 200
    assert client.post(f'/api/v1/capabilities/{entry_id}/test', json={'args': {}}).status_code == 422
