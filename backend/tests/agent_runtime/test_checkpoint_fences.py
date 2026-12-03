"""Write-fenced reference-only checkpointer: put/get round-trip, parent chaining,
pending writes, reference rejection, and the lease/claim fences.  Uses SQLite
in-memory with the real ORM so the storage contract is exercised exactly as it
will run against Postgres (via the shared registry metadata).

Async is driven with asyncio.run + SelectorEventLoop, matching the integration
suite's convention rather than depending on a pytest-asyncio plugin.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.registry import *  # noqa: F401,F403 registers all mapped tables
from app.modules.conversations.models import QASession, Message
from app.modules.agent_runtime.checkpoints import (
    FencedCheckpointSaver,
    FrozenCheckpointError,
    NonReferenceValueError,
)
from app.modules.agent_runtime.models import AgentCheckpoint, AgentCheckpointWrite


def run_async(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture(scope='module')
def engine():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    from app.db.base import Base
    async def create():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    run_async(create())
    yield engine
    run_async(engine.dispose())


def new_store(engine):
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def scenario():
        sid, rid = uuid4(), uuid4()
        async with factory() as session:
            session.add(QASession(id=sid, title='agent'))
            session.add(Message(
                id=rid, session_id=sid, request_id=uuid4(), role='assistant',
                content='', run_state='running', owner='worker-1', lease_epoch=1,
                lease_until=datetime.now(UTC) + timedelta(minutes=5),
            ))
            await session.commit()
        saver = FencedCheckpointSaver(session_factory=factory)
        return factory, rid, saver
    return run_async(scenario())


def blank_checkpoint(run_id, checkpoint_id):
    return {
        'v': 1,
        'id': checkpoint_id,
        'ts': datetime.now(UTC).isoformat(),
        'channel_values': {'step': 0, 'refs': []},
        'channel_versions': {'step': 0},
        'versions_seen': {},
    }


def fence_config(run_id, owner='worker-1', epoch=1, lease_until=None):
    return {
        'configurable': {
            'thread_id': str(run_id),
            'owner': owner,
            'epoch': epoch,
            'lease_until': lease_until or (datetime.now(UTC) + timedelta(minutes=5)),
        }
    }


def write_config(run_id, checkpoint_id, owner='worker-1', epoch=1, lease_until=None):
    return {
        'configurable': {
            'thread_id': str(run_id),
            'checkpoint_id': checkpoint_id,
            'owner': owner,
            'epoch': epoch,
            'lease_until': lease_until or (datetime.now(UTC) + timedelta(minutes=5)),
        }
    }


def test_put_get_roundtrip_and_parent_chain(engine):
    factory, run_id, saver = new_store(engine)
    cid1, cid2 = uuid4().hex, uuid4().hex

    async def scenario():
        out = await saver.aput(fence_config(run_id), blank_checkpoint(run_id, cid1),
                               {'source': 'input', 'step': -1}, {})
        assert out['configurable']['checkpoint_id'] == cid1
        cp2 = blank_checkpoint(run_id, cid2)
        cp2['channel_values'] = {'step': 1, 'refs': ['artifact:1']}
        await saver.aput(write_config(run_id, cid1), cp2, {'source': 'loop', 'step': 0}, {})
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id), 'checkpoint_id': cid2}})
        assert t is not None
        assert t.checkpoint['channel_values']['step'] == 1
        assert t.checkpoint['channel_values']['refs'] == ['artifact:1']
        assert t.metadata['step'] == 0
        assert t.parent_config['configurable']['checkpoint_id'] == cid1
        assert t.config['configurable']['checkpoint_id'] == cid2
    run_async(scenario())


def test_latest_fetch_when_no_checkpoint_id(engine):
    factory, run_id, saver = new_store(engine)

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, 'a' * 32), {'step': -1}, {})
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, 'b' * 32), {'step': 0}, {})
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id)}})
        return t
    t = run_async(scenario())
    assert t.config['configurable']['checkpoint_id'] == 'b' * 32


def test_pending_writes_roundtrip(engine):
    factory, run_id, saver = new_store(engine)
    cid = 'c' * 32

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, cid), {'step': -1}, {})
        await saver.aput_writes(write_config(run_id, cid), [('step', 2), ('refs', ['artifact:2'])], task_id='task-1')
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id), 'checkpoint_id': cid}})
        assert t.pending_writes == [('task-1', 'step', 2), ('task-1', 'refs', ['artifact:2'])]
    run_async(scenario())


def test_writes_dedup_by_channel_idx(engine):
    factory, run_id, saver = new_store(engine)
    cid = 'd' * 32

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, cid), {'step': -1}, {})
        wcfg = write_config(run_id, cid)
        await saver.aput_writes(wcfg, [('step', 2)], task_id='t')
        await saver.aput_writes(wcfg, [('step', 9)], task_id='t')  # replay must not duplicate
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id), 'checkpoint_id': cid}})
        assert len(t.pending_writes) == 1
    run_async(scenario())


def test_non_reference_value_rejected(engine):
    factory, run_id, saver = new_store(engine)
    cid = 'e' * 32

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, cid), {'step': -1}, {})
        with pytest.raises(NonReferenceValueError):
            await saver.aput_writes(write_config(run_id, cid), [('refs', object())], task_id='t')
    run_async(scenario())


def test_frozen_run_rejects_write(engine):
    factory, run_id, saver = new_store(engine)

    async def scenario():
        async with factory() as session:
            row = await session.get(Message, run_id)
            row.run_state = 'succeeded'
            await session.commit()
        with pytest.raises(FrozenCheckpointError):
            await saver.aput(fence_config(run_id), blank_checkpoint(run_id, 'f' * 32), {'step': -1}, {})
    run_async(scenario())


def test_claim_mismatch_rejects_write(engine):
    factory, run_id, saver = new_store(engine)

    async def scenario():
        bad = fence_config(run_id, owner='stale-worker', epoch=7)  # row has epoch 1
        with pytest.raises(FrozenCheckpointError):
            await saver.aput(bad, blank_checkpoint(run_id, 'g' * 32), {'step': -1}, {})
    run_async(scenario())


def test_read_does_not_require_fence(engine):
    factory, run_id, saver = new_store(engine)

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, 'h' * 32), {'step': -1}, {})
        async with factory() as session:
            row = await session.get(Message, run_id)
            row.run_state = 'succeeded'
            await session.commit()
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id)}})
        return t
    t = run_async(scenario())
    assert t.config['configurable']['checkpoint_id'] == 'h' * 32


def test_delete_thread_removes_checkpoints_and_writes(engine):
    factory, run_id, saver = new_store(engine)
    cid = 'i' * 32

    async def scenario():
        await saver.aput(fence_config(run_id), blank_checkpoint(run_id, cid), {'step': -1}, {})
        await saver.aput_writes(write_config(run_id, cid), [('step', 1)], task_id='t')
        await saver.adelete_thread(str(run_id))
        t = await saver.aget_tuple({'configurable': {'thread_id': str(run_id)}})
        assert t is None
        async with factory() as session:
            # Only the deleted thread must be gone; other threads from earlier
            # tests in this module share the same engine/table.
            remaining_writes = (await session.execute(
                select(AgentCheckpointWrite).where(AgentCheckpointWrite.thread_id == run_id))).scalars().all()
            remaining_cps = (await session.execute(
                select(AgentCheckpoint).where(AgentCheckpoint.thread_id == run_id))).scalars().all()
            assert not remaining_writes and not remaining_cps
    run_async(scenario())


def test_owner_claim_validator_hook(engine):
    factory, run_id, _ = new_store(engine)

    class Denylist(Exception):
        pass

    async def nobody(session, thread_id, config):
        raise Denylist('denied by custom fence')

    saver = FencedCheckpointSaver(session_factory=factory, check_fence=nobody)

    async def scenario():
        with pytest.raises(Denylist):
            await saver.aput(fence_config(run_id), blank_checkpoint(run_id, 'j' * 32), {'step': -1}, {})
    run_async(scenario())