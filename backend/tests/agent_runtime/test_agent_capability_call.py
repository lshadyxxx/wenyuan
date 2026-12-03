"""Wire a registered MCP/Skill capability into the fenced reference-only agent
graph: choose a tool, approve via interrupt/resume, invoke the mock capability
through the registry facade, and flow the labelled result reference into the
filled checkpoint — under the reference-only + write-fence contract."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.registry import *  # noqa: F401,F403
from app.modules.conversations.models import QASession, Message
from app.modules.agent_runtime.checkpoints import FencedCheckpointSaver
from app.modules.agent_runtime.graph import build_agent_graph, build_capability_tool_node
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


@pytest.fixture(scope='module')
def invoked():
    return []


def test_agent_graph_invokes_mock_capability_under_approval(invoked):
    async def scenario():
        engine, factory, saver, rid = await _runtime()

        async def registry(name, args, run_id):
            invoked.append(name)
            return {
                'result_kind': 'mock',
                'result_ref': 'steps/' + name,
                'content': {'label': 'mock:erp.query_order', 'payload': 'erp.order.sample'},
            }

        capability_node = build_capability_tool_node(registry)
        graph = build_agent_graph(capability_node=capability_node).compile(checkpointer=saver)
        try:
            # First leg: drain the stream to the approval interrupt so its
            # checkpoint actually persists; then resume with approval drives the
            # capability node, which must invoke the registry and write out.
            [e async for e in graph.astream({'capability': 'erp.query_order'},
                                            alive(rid), stream_mode='updates', durability='sync')]
            [e async for e in graph.astream(Command(resume=True), alive(rid),
                                            stream_mode='updates', durability='sync')]
            assert invoked == ['erp.query_order']
            # The mock result reference must survive in the filled checkpoint.
            async with factory() as session:
                cps = (await session.execute(select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == rid))).scalars().all()
            assert any('steps/erp.query_order' in cp.checkpoint.get('channel_values', {}).get('tool_result_ref', '')
                       for cp in cps)
        finally:
            await engine.dispose()
    run_async(scenario())


def test_agent_graph_unregistered_capability_surfaces_gap(invoked):
    async def scenario():
        engine, factory, saver, rid = await _runtime()

        async def registry(name, args, run_id):
            invoked.append(name)
            return {'result_kind': 'capability_gap', 'result_ref': None,
                    'content': {'label': 'capability-gap', 'error': 'not_registered'}}

        graph = build_agent_graph(capability_node=build_capability_tool_node(registry)).compile(checkpointer=saver)
        try:
            [e async for e in graph.astream({'capability': 'missing.tool'},
                                            alive(rid), stream_mode='updates', durability='sync')]
            [e async for e in graph.astream(Command(resume=True), alive(rid),
                                            stream_mode='updates', durability='sync')]
            async with factory() as session:
                cps = (await session.execute(select(AgentCheckpoint).where(
                    AgentCheckpoint.thread_id == rid))).scalars().all()
            # A gap must be surfaced, not treated as a successful tool call.
            assert any(cp.checkpoint.get('channel_values', {}).get('out') == 'capability-gap'
                       for cp in cps)
        finally:
            await engine.dispose()
    run_async(scenario())