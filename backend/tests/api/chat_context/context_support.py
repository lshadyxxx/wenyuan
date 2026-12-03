"""Q2 isolated persistence, real A1 TXT worker and zero external providers."""
import asyncio
from contextlib import contextmanager
import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from unit.chat_attachments.attachment_support import Store, run as parse_attachment


class ContextStore(Store):
    def put(self, key, stream, size):
        return Store.put_artifact(self, key, stream, size, 'application/octet-stream')
    def ready(self):
        return True


@contextmanager
def application(settings, engine):
    app = create_app(settings)
    with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
        from support.accounts import login_admin
        login_admin(client)
        store = ContextStore()
        app.state.object_store.close()
        app.state.object_store = store
        kb = client.post('/api/v1/knowledge-bases', json={'name': 'Q2 isolated KB'}).json()['id']
        # Executor is run manually; background loop was disabled at lifespan start.
        settings.qa_executor_enabled = True
        yield client, store, engine, kb, settings


@pytest.fixture
def world(tmp_path, monkeypatch):
    path = (tmp_path / 'q2-context.sqlite').as_posix()
    settings = Settings(_env_file=None, database_url=f'sqlite+aiosqlite:///{path}',
        attachment_enabled=True, qa_executor_enabled=False, outbox_dispatch_enabled=False, indexing_enabled=False,
        chat_model_base_url='https://chat.invalid/v1', chat_model_name='controlled', chat_model_api_key='test-only',
        embedding_model_base_url='', embedding_model_name='', embedding_model_api_key='', milvus_uri='',
        mineru_base_url='https://fixture.invalid', mineru_api_key='test-only', parser_retry_limit=0,
        redis_url='redis://127.0.0.1:1/0', attachment_wait_timeout_seconds=0.1)
    engine = create_engine(f'sqlite+pysqlite:///{path}')
    Base.metadata.create_all(engine)
    try:
        with application(settings, engine) as value:
            monkeypatch.setattr('app.integrations.minio.MinioObjectStore', lambda _: value[1])
            yield value
    finally:
        engine.dispose()


def uploaded(world, files=None, sid=None, ready=True):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    files = files or [('policy.txt', b'Attachment policy requires green packaging.') ]
    manifest = {'request_id': str(uuid4()), 'client_ids': [str(uuid4()) for _ in files]}
    result = client.post(f'/api/v1/sessions/{sid}/attachments',
        data={'manifest': json.dumps(manifest)}, files=[('files', (name, body)) for name, body in files])
    assert result.status_code == 202, result.text
    items = [item['attachment'] for item in result.json()['items']]
    assert all(items), result.text
    if ready:
        for item in items:
            parse_attachment(world, item['id'])
    return sid, items


def submit(world, *, sid=None, attachments=(), kbs=(), question='What does the policy require?', request_id=None):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    payload = dict(request_id=request_id or str(uuid4()), question=question,
        knowledge_base_ids=list(kbs), attachment_ids=[item['id'] for item in attachments])
    result = client.post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert result.status_code == 202, result.text
    return result.json()['assistant_message']['id'], payload
