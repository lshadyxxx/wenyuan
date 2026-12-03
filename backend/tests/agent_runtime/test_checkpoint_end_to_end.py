"""End-to-end: a reference-only fenced checkpointer compiled into a real
LangGraph, driven through astream(durability="sync").  Covers interrupt/resume
and the write fence rejecting an execution whose live claim no longer matches.

Async is driven with asyncio.run + SelectorEventLoop, matching the integration
suite's convention.  The engine and every session live inside one event loop per
test; aiosqlite connections cannot be reused across loops."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from typing_extensions import TypedDict

from app.db.registry import *  # noqa: F401,F403 registers all mapped tables
from app.modules.conversations.models import QASession, Message
from app.modules.agent_runtime.checkpoints import (
    FencedCheckpointSaver,
    FrozenCheckpointError,
    MissingLeaseError,
)
from app.modules.agent_runtime.models import AgentCheckpoint, AgentCheckpointWrite


def run_async(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


class GraphState(TypedDict):
    count: int
    approved: bool | None
    out: str | None


def build_graph():
    def upto_one(state):
        return {'count': state.get('count', 0) + 1}

    def maybe_pause(state):
        decided = interrupt({'q': 'proceed?', 'count': state.get('count', 0)})
        return {'approved': decided}

    def finish(state):
        return {'out': f"done-{state.get('approved')}-{state.get('count', 0)}"}

    g = StateGraph(GraphState)
    g.add_node('upto_one', upto_one)
    g.add_node('maybe_pause', maybe_pause)
    g.add_node('finish', finish)
    g.add_edge(START, 'upto_one')
    g.add_edge('upto_one', 'maybe_pause')
    g.add_edge('maybe_pause', 'finish')
    g.add_edge('finish', END)
    return g


def alive_config(rid):
    return {
        'configurable': {
            'thread_id': str(rid),
            'owner': 'worker-1',
            'epoch': 1,
            'lease_until': datetime.now(UTC) + timedelta(minutes=5),
        }
    }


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


def test_interrupt_resume_roundtrip():
    async def scenario():
        engine, factory, saver, rid = await _runtime()
        graph = build_graph().compile(checkpointer=saver)
        try:
            events = [e async for e in graph.astream(
                {'count': 0}, alive_config(rid), stream_mode='updates', durability='sync')]
            assert events, 'expected an interrupt'
            resume_events = [e async for e in graph.astream(
                Command(resume=True), alive_config(rid), stream_mode='updates', durability='sync')]
            last = resume_events[-1]
            assert 'finish' in last and last['finish'] == {'out': 'done-True-1'}
            async with factory() as session:
                n_cps = len((await session.execute(select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == rid))).scalars().all())
                n_writes = len((await session.execute(select(AgentCheckpointWrite).where(
                    AgentCheckpointWrite.thread_id == rid))).scalars().all())
            assert n_cps >= 3
            assert n_writes >= 1  # the __resume__ hook write
        finally:
            await engine.dispose()
    run_async(scenario())


def test_write_fence_rejects_when_run_lapses():
    async def scenario():
        engine, factory, saver, rid = await _runtime()
        graph = build_graph().compile(checkpointer=saver)
        try:
            await graph.ainvoke({'count': 0}, alive_config(rid))
            async with factory() as session:
                row = await session.get(Message, rid)
                row.run_state = 'cancelled'
                row.lease_until = None
                await session.commit()
            with pytest.raises((FrozenCheckpointError, MissingLeaseError)):
                await graph.astream(Command(resume=True), alive_config(rid),
                                    stream_mode='updates', durability='sync').__anext__()
        finally:
            await engine.dispose()
    run_async(scenario())