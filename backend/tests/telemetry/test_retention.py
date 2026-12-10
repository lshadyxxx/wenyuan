"""Content expires after its own window; metadata rows expire later."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.modules.telemetry.models import TraceSpan
from app.modules.telemetry.retention import sweep

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class Store:
    def __init__(self, keys):
        self.objects = {('wenyuan-trace-content', key) for key in keys}

    def remove_from(self, bucket, key):
        self.objects.remove((bucket, key))


def row(age_days, content_ref=None):
    return dict(id=uuid4(), trace_id=uuid4(), kind='chat', operation='chat', purpose='plan',
        started_at=NOW - timedelta(days=age_days), duration_ms=1, status='ok',
        content_captured=content_ref is not None, content_ref=content_ref)


def test_sweep_clears_content_then_deletes_old_rows(tmp_path):
    settings = Settings(_env_file=None)
    fresh, old_content, ancient = row(1, 'trace/a.json'), row(8, 'trace/b.json'), row(181, 'trace/c.json')
    plain = row(181)
    store = Store(['trace/a.json', 'trace/b.json', 'trace/c.json'])

    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'retention.sqlite').as_posix())
        try:
            async with engine.begin() as connection:
                await connection.run_sync(TraceSpan.__table__.create)
                await connection.execute(sa.insert(TraceSpan), [fresh, old_content, ancient, plain])
            factory = async_sessionmaker(engine, expire_on_commit=False)
            result = await sweep(factory, settings, lambda: store, now=NOW)
            async with engine.connect() as connection:
                remaining = (await connection.execute(sa.select(TraceSpan.id, TraceSpan.content_captured,
                    TraceSpan.content_ref))).all()
            return result, {item.id: (item.content_captured, item.content_ref) for item in remaining}
        finally:
            await engine.dispose()
    result, remaining = asyncio.run(scenario())
    assert remaining == {fresh['id']: (True, 'trace/a.json'), old_content['id']: (True, None)}
    assert store.objects == {('wenyuan-trace-content', 'trace/a.json')}
    assert result['metadata_deleted'] == 2


def test_sweep_without_expired_content_never_builds_a_store(tmp_path):
    def forbidden():
        raise AssertionError('no object store needed')

    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'empty.sqlite').as_posix())
        try:
            async with engine.begin() as connection:
                await connection.run_sync(TraceSpan.__table__.create)
                await connection.execute(sa.insert(TraceSpan), [row(1), row(200)])
            return await sweep(async_sessionmaker(engine), Settings(_env_file=None), forbidden, now=NOW)
        finally:
            await engine.dispose()
    assert asyncio.run(scenario()) == dict(content_cleared=0, metadata_deleted=1)
