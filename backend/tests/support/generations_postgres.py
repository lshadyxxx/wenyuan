import os
import asyncio
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from app.main import create_app
from app.core.config import Settings
from support.documents import FakeStore


def isolated_settings(database_url):
    # Readiness is simulated; runners supply Provider/FakeModels explicitly.
    # Never inherit deployment credentials or start background provider work.
    return Settings(
        _env_file=None, database_url=str(database_url),
        mineru_base_url='https://mineru.example/api/v4', mineru_api_key='test-only',
        outbox_dispatch_enabled=False, qa_executor_enabled=False, indexing_enabled=False,
        redis_url='redis://127.0.0.1:1/0',
        upload_max_file_bytes=4096, upload_max_batch_bytes=8192, upload_max_files=3,
    )


@pytest.fixture
def world():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 to test a disposable schema on the configured local PostgreSQL')
    base=Settings()
    schema='qa04b_'+uuid4().hex
    admin=create_engine(base.database_url)
    with admin.begin() as conn:conn.execute(text(f'CREATE SCHEMA {schema}'))
    url=make_url(base.database_url).update_query_dict({'options':f'-csearch_path={schema}'})
    settings=isolated_settings(url.render_as_string(hide_password=False))
    engine=create_engine(url)
    try:
        from app.db.base import Base
        Base.metadata.create_all(engine)
        app=create_app(settings)
        with TestClient(app,backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
            from support.accounts import login_admin
            login_admin(client)
            store=FakeStore();app.state.object_store.close();app.state.object_store=store
            kb=client.post('/api/v1/knowledge-bases',json={'name':'PG隔离验收'}).json()
            yield client,store,engine,kb['id'],settings
    finally:
        engine.dispose()
        with admin.begin() as conn:conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()
