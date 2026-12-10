"""Span sinks commit independently and never raise."""
import asyncio
import logging
from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.modules.telemetry.models import TraceSpan
from app.modules.telemetry.sink import AsyncSpanSink, SyncSpanSink


def span(**values):
    return dict(trace_id=uuid4(), account_id=uuid4(), kind='chat', operation='chat',
        purpose='plan', method='invoke', started_at=datetime.now(UTC), duration_ms=12,
        status='ok', input_tokens=10, output_tokens=3) | values


def test_async_sink_writes_row(tmp_path):
    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'spans.sqlite').as_posix())
        try:
            async with engine.begin() as connection:
                await connection.run_sync(TraceSpan.__table__.create)
            sink = AsyncSpanSink(async_sessionmaker(engine, expire_on_commit=False))
            await sink.write(span(purpose='review'))
            async with engine.connect() as connection:
                rows = (await connection.execute(sa.select(TraceSpan.purpose, TraceSpan.background,
                    TraceSpan.content_captured))).all()
            assert rows == [('review', False, False)]
        finally:
            await engine.dispose()
    asyncio.run(scenario())


def test_sync_sink_writes_row(tmp_path):
    engine = sa.create_engine('sqlite:///' + (tmp_path / 'spans.sqlite').as_posix())
    try:
        TraceSpan.__table__.create(engine)
        SyncSpanSink(engine).write(span(purpose='memory_extract', background=True))
        with engine.connect() as connection:
            assert connection.execute(sa.select(TraceSpan.purpose, TraceSpan.background)).all() == [
                ('memory_extract', True)]
    finally:
        engine.dispose()


def test_async_sink_swallows_database_failure(tmp_path, caplog):
    async def scenario():
        # The table does not exist: the insert fails inside the sink.
        engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'missing.sqlite').as_posix())
        try:
            await AsyncSpanSink(async_sessionmaker(engine)).write(span())
        finally:
            await engine.dispose()
    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert 'Trace span write failed' in caplog.text


def test_async_sink_swallows_unreachable_database(caplog):
    async def scenario():
        engine = create_async_engine('postgresql+psycopg://nobody:none@127.0.0.1:1/none',
            connect_args={'connect_timeout': 1})
        try:
            await AsyncSpanSink(async_sessionmaker(engine)).write(span())
        finally:
            await engine.dispose()
    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert 'Trace span write failed' in caplog.text


def test_sync_sink_swallows_unreachable_database(caplog):
    engine = sa.create_engine('postgresql+psycopg://nobody:none@127.0.0.1:1/none',
        connect_args={'connect_timeout': 1})
    try:
        with caplog.at_level(logging.WARNING):
            SyncSpanSink(engine).write(span())
    finally:
        engine.dispose()
    assert 'Trace span write failed' in caplog.text
