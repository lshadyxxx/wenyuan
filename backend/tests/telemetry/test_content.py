"""Optional full content goes to its own bucket; the replay script exports a run."""
import asyncio
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.integrations.models.chat import Models
from app.modules.telemetry.context import TraceScope, bind_trace, span_purpose
from app.modules.telemetry.models import TraceSpan
from app.modules.telemetry.sink import AsyncSpanSink

ROOT = Path(__file__).resolve().parents[3]


class Store:
    def __init__(self, fail=False):
        self.objects, self.fail = {}, fail

    def put_to(self, bucket, key, data):
        if self.fail:
            raise RuntimeError('minio down')
        self.objects[(bucket, key)] = data

    def read_from(self, bucket, key):
        return self.objects[(bucket, key)]

    def remove_from(self, bucket, key):
        del self.objects[(bucket, key)]


class Chat:
    max_tokens = 256

    async def ainvoke(self, messages, **options):
        return AIMessage(content='回答正文', response_metadata=dict(token_usage=dict(
            prompt_tokens=9, completion_tokens=2, total_tokens=11)))


def settings(path, **overrides):
    return Settings(_env_file=None, database_url='sqlite+aiosqlite:///' + path.as_posix(),
        chat_model_base_url='https://chat.example/v1', chat_model_name='unit-model',
        chat_model_api_key='sk-secret-never-stored', **overrides)


async def traced_calls(config, store, trace_id, count=2):
    engine = create_async_engine(config.database_url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(TraceSpan.__table__.create)
        model = Models(config)
        model.chat = Chat()
        sink = AsyncSpanSink(async_sessionmaker(engine, expire_on_commit=False), store, config)
        try:
            with bind_trace(TraceScope(trace_id=trace_id, account_id=uuid4(), sink=sink)):
                for purpose in ('plan', 'review')[:count]:
                    with span_purpose(purpose):
                        await model.invoke([SystemMessage(content='系统提示'), HumanMessage(content='用户问题')])
        finally:
            await model.close()
    finally:
        await engine.dispose()


def rows(config):
    engine = sa.create_engine(config.database_url.replace('sqlite+aiosqlite', 'sqlite+pysqlite'))
    try:
        with engine.connect() as connection:
            return connection.execute(sa.select(TraceSpan).order_by(TraceSpan.started_at)).all()
    finally:
        engine.dispose()


def test_capture_on_writes_separate_bucket_without_credentials(tmp_path):
    config = settings(tmp_path / 'content.sqlite', trace_capture_content=True, trace_content_bucket='trace-bucket')
    store = Store()
    asyncio.run(traced_calls(config, store, uuid4(), count=1))
    [row] = rows(config)
    assert row.content_captured is True and row.content_ref.startswith('trace/')
    assert row.content_ref.endswith(str(row.id) + '.json')
    [(bucket, key)] = store.objects
    assert (bucket, key) == ('trace-bucket', row.content_ref)
    body = store.objects[(bucket, key)].decode('utf-8')
    content = json.loads(body)
    assert [m['content'] for m in content['request']] == ['系统提示', '用户问题']
    assert content['response']['content'] == '回答正文'
    for secret in ('sk-secret-never-stored', 'Authorization', 'Bearer', 'api_key', 'headers'):
        assert secret not in body


def test_capture_off_by_default_and_store_failure_keeps_metadata(tmp_path):
    config = settings(tmp_path / 'off.sqlite')
    store = Store()
    asyncio.run(traced_calls(config, store, uuid4(), count=1))
    assert store.objects == {}
    assert [(row.content_captured, row.content_ref) for row in rows(config)] == [(False, None)]

    failing = settings(tmp_path / 'fail.sqlite', trace_capture_content=True)
    asyncio.run(traced_calls(failing, Store(fail=True), uuid4(), count=1))
    [row] = rows(failing)
    assert (row.content_captured, row.content_ref, row.input_tokens) == (False, None, 9)


def test_replay_exports_full_call_sequence(tmp_path):
    config = settings(tmp_path / 'replay.sqlite', trace_capture_content=True)
    store = Store()
    trace_id = uuid4()
    asyncio.run(traced_calls(config, store, trace_id))
    spec = importlib.util.spec_from_file_location('trace_replay', ROOT / 'backend/scripts/trace_replay.py')
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    result = replay.export(trace_id, config, store)
    assert result['trace_id'] == str(trace_id)
    assert [call['purpose'] for call in result['calls']] == ['plan', 'review']
    assert all(call['content']['response']['content'] == '回答正文' for call in result['calls'])
    assert replay.export(uuid4(), config, store)['calls'] == []
