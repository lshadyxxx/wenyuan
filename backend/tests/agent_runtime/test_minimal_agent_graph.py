"""The minimal agent graph sitting on the fenced reference-only checkpointer.

Compiles the graph, drives it through astream(durability="sync"), verifies the
approval interrupt persists and a Command(resume=...) restarts from the durable
checkpoint, and that a stale run's resume is rejected by the fence.  Uses SQLite
in-memory with the real ORM, one event loop per test (aiosqlite connections are
loop-bound)."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.registry import *  # noqa: F401,F403
from app.modules.conversations.models import QASession, Message
from app.modules.agent_runtime.checkpoints import (
    FencedCheckpointSaver,
    FrozenCheckpointError,
    MissingLeaseError,
)
from app.modules.agent_runtime.graph import build_agent_graph
from app.modules.agent_runtime.models import AgentCheckpoint


def run_async(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


async def _runtime():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    from app.db.base import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    saver = FencedCheckpointSaver(session_factory=factory)
    sid, rid = uuid4(), uuid4()
    async with factory() as session:
        session.add(QASession(id=sid, title='agent'))
        session.add(Message(
            id=rid, session_id=sid, request_id=uuid4(), role='assistant',
            content='', run_state='running', owner='worker-1', lease_epoch=1,
            lease_until=datetime.now(UTC) + timedelta(minutes=5),
        ))
        await session.commit()
    return engine, factory, saver, rid


def alive(rid):
    return {'configurable': {
        'thread_id': str(rid), 'owner': 'worker-1', 'epoch': 1,
        'lease_until': datetime.now(UTC) + timedelta(minutes=5),
    }}


def test_agent_graph_interrupt_approve_resume():
    async def scenario():
        engine, factory, saver, rid = await _runtime()
        graph = build_agent_graph().compile(checkpointer=saver)
        try:
            # First leg pauses at the approval interrupt.
            paused = [e async for e in graph.astream(
                {'plan': None}, alive(rid), stream_mode='updates', durability='sync')]
            assert paused, 'expected an approval interrupt'
            # An interrupt checkpoint must exist (durable wall-clock stop).
            async with factory() as session:
                n_cps = len((await session.execute(select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == rid))).scalars().all())
            assert n_cps >= 2  # input + the loop checkpoint that holds the interrupt

            # Resume with approval.
            resumed = [e async for e in graph.astream(
                Command(resume=True), alive(rid), stream_mode='updates', durability='sync')]
            last = resumed[-1]
            assert 'finish' in last and 'ok-' in last['finish']['out']
        finally:
            await engine.dispose()
    run_async(scenario())


def test_agent_graph_resume_rejected_when_run_frozen():
    async def scenario():
        engine, factory, saver, rid = await _runtime()
        graph = build_agent_graph().compile(checkpointer=saver)
        try:
            await graph.astream({'plan': None}, alive(rid), stream_mode='updates', durability='sync').__anext__()
            async with factory() as session:
                row = await session.get(Message, rid)
                row.run_state = 'cancelled'
                row.lease_until = None
                await session.commit()
            with pytest.raises((FrozenCheckpointError, MissingLeaseError)):
                await graph.astream(Command(resume=True), alive(rid),
                                    stream_mode='updates', durability='sync').__anext__()
        finally:
            await engine.dispose()
    run_async(scenario())