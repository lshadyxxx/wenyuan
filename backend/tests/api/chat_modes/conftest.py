"""Only this directory uses a new local SQLite database per test."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from support.documents import FakeStore


@pytest.fixture
def world(tmp_path):
    path = (tmp_path / 'chat-modes.sqlite3').as_posix()
    settings = Settings(_env_file=None, database_url=f'sqlite+aiosqlite:///{path}',
        qa_executor_enabled=False, outbox_dispatch_enabled=False, indexing_enabled=False,
        chat_model_base_url='https://chat.test/v1', chat_model_name='test', chat_model_api_key='test-only',
        embedding_model_base_url='', embedding_model_name='', embedding_model_api_key='', milvus_uri='',
        rerank_model_base_url='', rerank_model_name='', rerank_model_api_key='', redis_url='redis://127.0.0.1:1/0')
    engine = create_engine(f'sqlite+pysqlite:///{path}')
    Base.metadata.create_all(engine)
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            from support.accounts import login_admin
            login_admin(client)
            store = FakeStore()
            app.state.object_store.close()
            app.state.object_store = store
            kb = client.post('/api/v1/knowledge-bases', json={'name': 'Q1 scoped KB'}).json()['id']
            settings.qa_executor_enabled = True  # Manual executor only; no background provider work.
            yield client, store, engine, kb, settings
    finally:
        engine.dispose()
