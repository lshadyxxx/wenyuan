"""Production Models, memory service and independent PostgreSQL connections."""
import asyncio
from datetime import UTC, datetime, timedelta
import os
import subprocess
import sys
import time
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.integrations.models.chat import Models
from app.modules.accounts.models import Account
from app.modules.memory import service
from app.modules.memory.compiler import compile_packet
from app.modules.memory.models import MemoryRevision, MemorySubject, MemoryUseManifest
from app.modules.qa.executor import Execution, Executor
from support.generations_postgres import world  # noqa: F401
from support.memory import ask, configure_qa, create_run, direct_apply, enable_memory, op, run_async
from support.memory_transport import chat_server, stall_after_partial_write


@pytest.fixture(autouse=True)
def isolated_database_only():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires isolated PostgreSQL')
    url = make_url(os.environ.get('DATABASE_URL', 'sqlite://'))
    assert (url.host in ('127.0.0.1', 'localhost') and url.port == 55444
            and url.database == 'wenyuan_pm_fs_v1_test'), 'use the dedicated disposable database'


def seed(world):
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    with Session(engine) as db:
        owner = db.scalar(select(Account.id).where(Account.username == 'testadmin'))
    direct_apply(engine, settings, owner, '我叫林舟', [op(value='林舟', quote='我叫林舟')])
    _, run_id = create_run(engine, owner, question='我叫什么？')

    async def compile():
        async with client.app.state.session_factory() as db:
            packet = await compile_packet(db, settings, owner_id=owner, run_id=run_id,
                                           question='我叫什么？', topic=None)
            await db.commit()
            return packet
    packet = run_async(compile())
    assert packet.manifest_id is not None
    return owner, packet


async def wait_for_flag(flag):
    async with asyncio.timeout(3):
        while not flag.is_set():
            await asyncio.sleep(0.005)


async def revoke(factory, owner):
    async with factory() as db:
        account = await db.scalar(select(Account).where(Account.id == owner).with_for_update())
        subject = await db.scalar(select(MemorySubject).where(
            MemorySubject.owner_id == account.id).with_for_update())
        subject.enabled = False
        subject.consent_generation += 1
        subject.revocation_epoch += 1
        await db.commit()


async def send(world, owner, packet, models, stream, *, content='我叫什么？'):
    messages = [packet.prompt_message, {'role': 'user', 'content': content}]

    async def start():
        if not stream:
            return await models.invoke(messages)
        iterator = models.stream(messages).__aiter__()
        try:
            first = await anext(iterator)
        except StopAsyncIteration:
            return iterator, None, True
        return iterator, first, False

    async with world[0].app.state.session_factory() as db:
        return await service.dispatch_send(db, owner, packet.manifest_id, start,
                                           settings=world[4])


def state(world, packet):
    with Session(world[2]) as db:
        row = db.get(MemoryUseManifest, packet.manifest_id)
        return dict(status=row.status, budget=row.budget, epoch=row.admission_epoch)


async def close_result(result):
    if result.get('iterator') is not None:
        await result['iterator'].aclose()


@pytest.mark.parametrize('stream', [True, False])
def test_revocation_commits_while_provider_has_no_response(world, stream):
    owner, packet = seed(world)
    with chat_server() as server:
        server.allow_response.clear()
        settings = world[4]
        settings.chat_model_base_url = server.url
        settings.qa_first_token_timeout_seconds = 3

        async def scenario():
            models = Models(settings)
            task = asyncio.create_task(send(world, owner, packet, models, stream))
            try:
                await wait_for_flag(server.received)
                started = time.monotonic()
                await asyncio.wait_for(revoke(world[0].app.state.session_factory, owner), 0.8)
                assert time.monotonic() - started < 0.8
                assert not task.done(), 'provider is deliberately waiting for its first response'
                server.allow_response.set()
                result = await task
                assert result['status'] == 'dispatching'
                await close_result(result)
                async with world[0].app.state.session_factory() as db:
                    completed = await service.complete_send(db, owner, packet.manifest_id,
                        delivered=True, epoch=packet.epoch + 1)
                assert completed['status'] == 'completed'
                assert '冻结上下文' in completed['notice']
            finally:
                server.allow_response.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await models.close()
        run_async(scenario())
        saved = state(world, packet)
        assert saved['status'] == 'completed'
        evidence = saved['budget']['transport_v1']
        assert evidence['request_body_sha256'] == server.requests[0]['sha256']
        assert evidence['body_written_at'] < evidence['response_started_at']
        assert len(server.requests) == 1


@pytest.mark.parametrize('stream', [True, False])
def test_revocation_before_admission_sends_zero_private_body(world, stream):
    owner, packet = seed(world)
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            try:
                await revoke(world[0].app.state.session_factory, owner)
                result = await send(world, owner, packet, models, stream)
                assert result['status'] == 'rejected'
                assert result['reason'] == 'revoked_before_dispatch'
                assert server.requests == []
                assert not server.headers_received.is_set()
            finally:
                await models.close()
        run_async(scenario())
        assert state(world, packet)['status'] == 'rejected'


@pytest.mark.parametrize('stream', [True, False])
def test_cancellation_marks_unknown_and_rejects_replay(world, stream):
    owner, packet = seed(world)
    with chat_server() as server:
        server.allow_response.clear()
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            task = asyncio.create_task(send(world, owner, packet, models, stream))
            try:
                await wait_for_flag(server.received)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert state(world, packet)['status'] == 'unknown'
                replay = await send(world, owner, packet, models, stream)
                assert replay['status'] == 'rejected'
                assert replay['reason'] == 'not_compiled'
                assert len(server.requests) == 1
                await asyncio.wait_for(revoke(world[0].app.state.session_factory, owner), 0.8)
            finally:
                server.allow_response.set()
                await models.close()
        run_async(scenario())


def test_lock_wait_is_bounded_without_private_writes(world):
    owner, packet = seed(world)
    world[4].memory_send_lock_timeout_ms = 50
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            try:
                async with world[0].app.state.session_factory() as guard:
                    await guard.scalar(select(Account).where(Account.id == owner).with_for_update())
                    started = time.monotonic()
                    result = await send(world, owner, packet, models, False)
                    assert time.monotonic() - started < 1
                    assert result == {'status': 'rejected', 'reason': 'send_lock_timeout'}
                    assert server.requests == []
            finally:
                await models.close()
        run_async(scenario())
        assert state(world, packet)['status'] == 'rejected'


def test_marker_failure_prevents_body_and_does_not_replay(world, monkeypatch):
    owner, packet = seed(world)
    with chat_server() as server:
        world[4].chat_model_base_url = server.url
        original = service._mark_dispatch_state

        async def fail_marker(*args, **kwargs):
            if args[3] == 'dispatching':
                raise RuntimeError('controlled journal failure')
            return await original(*args, **kwargs)
        monkeypatch.setattr(service, '_mark_dispatch_state', fail_marker)

        async def scenario():
            models = Models(world[4])
            try:
                result = await send(world, owner, packet, models, False)
                assert result['status'] == 'unknown'
                assert server.requests == []
                assert (await send(world, owner, packet, models, False))['status'] == 'rejected'
            finally:
                await models.close()
        run_async(scenario())


def test_expiry_in_write_window_is_rejected_without_epoch_change(world):
    owner, packet = seed(world)
    with Session(world[2]) as db:
        revision = db.get(MemoryRevision, UUID(str(packet.refs[0]['revision_id'])))
        revision.valid_to = datetime.now(UTC) + timedelta(seconds=2)
        db.commit()
    world[4].memory_send_start_timeout_ms = 3000
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            try:
                result = await send(world, owner, packet, models, False)
                assert result['status'] == 'rejected'
                assert server.requests == []
            finally:
                await models.close()
        run_async(scenario())


@pytest.mark.parametrize('status', [200, 500])
def test_empty_or_error_response_preserves_transport_evidence(world, status):
    owner, packet = seed(world)
    with chat_server() as server:
        server.status = status
        server.empty = True
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            try:
                result = await send(world, owner, packet, models, True)
                if status == 200:
                    assert result['status'] == 'dispatching' and result['empty']
                    await close_result(result)
                else:
                    assert result['status'] == 'unknown'
                assert len(server.requests) == 1
            finally:
                await models.close()
        run_async(scenario())
        assert state(world, packet)['budget']['transport_v1']['response_status'] == status


@pytest.mark.parametrize('stream', [True, False])
def test_blocked_body_deadline_closes_transport_and_releases_guard(world, stream, monkeypatch):
    stall_after_partial_write(monkeypatch)
    owner, packet = seed(world)
    world[4].memory_send_start_timeout_ms = 100
    with chat_server() as server:
        server.allow_read.clear()
        server.disconnect = True
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            models._private_chat()  # Measure the write deadline, not client cold start.
            try:
                started = time.monotonic()
                result = await send(world, owner, packet, models, stream,
                                    content='x' * (256 * 1024))
                assert time.monotonic() - started < 3
                assert result['status'] == 'unknown'
                await asyncio.wait_for(revoke(world[0].app.state.session_factory, owner), 0.8)
                server.allow_read.set()
                await wait_for_flag(server.received)
                assert 0 < server.requests[0]['bytes'] < server.expected_bytes
                assert len(server.requests) == 1
                assert (await send(world, owner, packet, models, stream))['status'] == 'rejected'
            finally:
                server.allow_read.set()
                await models.close()
        run_async(scenario())
        evidence = state(world, packet)['budget']['transport_v1']
        assert evidence['network_started_at'] is not None
        assert evidence['body_written_at'] is None


def test_journal_pool_saturation_is_bounded_and_never_writes_body(world):
    owner, packet = seed(world)
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    world[4].memory_journal_pool_timeout_ms = 50
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            engine = create_async_engine(world[4].database_url, pool_size=1,
                                         max_overflow=0, pool_timeout=0.05)
            models = Models(world[4])
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with engine.connect():
                    async with world[0].app.state.session_factory() as db:
                        db.info['memory_journal_factory'] = factory
                        started = time.monotonic()
                        result = await service.dispatch_send(db, owner, packet.manifest_id,
                            lambda: models.invoke([packet.prompt_message]), settings=world[4])
                        assert result['status'] == 'unknown'
                        assert time.monotonic() - started < 1
                        assert not server.headers_received.is_set()
                assert state(world, packet)['status'] == 'unknown'
                assert (await send(world, owner, packet, models, False))['status'] == 'rejected'
                await asyncio.wait_for(revoke(world[0].app.state.session_factory, owner), 0.8)
            finally:
                await models.close()
                await engine.dispose()
        run_async(scenario())


@pytest.mark.parametrize('crash_point', ['marker', 'body'])
@pytest.mark.parametrize('stream', [True, False])
def test_process_crash_keeps_durable_one_shot_marker(world, crash_point, stream):
    owner, packet = seed(world)
    with chat_server() as server:
        server.allow_response.clear()
        # A child exits without Python cleanup at the specified transport point.
        program = '''
import asyncio, os
from uuid import UUID
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.db import registry
from app.core.config import Settings
from app.integrations.models.chat import Models
from app.modules.memory import service
from app.modules.memory.models import MemoryUseManifest
async def main():
    settings = Settings(_env_file=None, database_url=os.environ['CRASH_DB'],
        chat_model_base_url=os.environ['CRASH_URL'], chat_model_name='test-chat',
        chat_model_api_key='test-only')
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    original = service._mark_dispatch_state
    async def marker(*args, **kwargs):
        result = await original(*args, **kwargs)
        if result and args[3] == 'dispatching' and os.environ['CRASH_POINT'] == 'marker':
            os._exit(23)
        return result
    service._mark_dispatch_state = marker
    models = Models(settings)
    models._private_chat()
    async def start():
        messages = [{'role':'user','content':'synthetic crash'}]
        if os.environ['CRASH_STREAM'] == '0':
            return await models.invoke(messages)
        iterator = models.stream(messages).__aiter__()
        first = await anext(iterator)
        return iterator, first, False
    async with factory() as db:
        await service.dispatch_send(db, UUID(os.environ['CRASH_OWNER']),
            UUID(os.environ['CRASH_MANIFEST']),
            start,
            factory=factory, settings=settings)
asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
'''
        env = {**os.environ, 'CRASH_DB': world[4].database_url, 'CRASH_URL': server.url,
               'CRASH_OWNER': str(owner), 'CRASH_MANIFEST': str(packet.manifest_id),
               'CRASH_POINT': crash_point, 'CRASH_STREAM': '1' if stream else '0'}
        child = subprocess.Popen([sys.executable, '-c', program], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            if crash_point == 'marker':
                stdout, stderr = child.communicate(timeout=15)
                assert child.returncode == 23, (stdout, stderr)
                assert not server.headers_received.is_set()
            else:
                assert server.received.wait(15)
                child.kill()
                child.communicate(timeout=5)
                assert len(server.requests) == 1
            assert state(world, packet)['status'] == 'dispatching'

            async def restored():
                async with world[0].app.state.session_factory() as db:
                    row = await db.get(MemoryUseManifest, packet.manifest_id)
                    view = await service.run_memory_view(db, owner, row.run_id, True)
                    assert view['status'] == 'unknown'
                models = Models(world[4])
                try:
                    result = await send(world, owner, packet, models, False)
                    assert result['status'] == 'rejected'
                    assert result['reason'] == 'already_admitted'
                finally:
                    await models.close()
            world[4].chat_model_base_url = server.url
            run_async(restored())
            assert len(server.requests) == (0 if crash_point == 'marker' else 1)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
            server.allow_response.set()


def test_actual_execution_stream_uses_real_transport(world):
    owner, _ = seed(world)
    _, response = ask(world[0], '我叫什么？')
    run_id = UUID(response['assistant_message']['id'])
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            try:
                executor = Executor(world[0].app.state.session_factory, world[4])
                claim = await executor.claim()
                assert claim[0] == run_id
                execution = Execution(executor.factory, world[4], claim[0], executor.owner,
                                      claim[1], models=models, search=None)
                await execution.ensure_memory({})
                prompt = execution.inject_memory([{'role': 'user', 'content': '我叫什么？'}])
                await execution.generate_answer({'prompt_messages': prompt, 'execution_version': 1,
                                                 'answer_mode': 'plain', 'mode': 'plain'})
                await execution.finalize_memory()
                assert execution.memory_stream_started and execution.memory_stream_completed
                assert len(server.requests) == 1
                return execution.memory_packet
            finally:
                await models.close()
        packet = run_async(scenario())
        assert state(world, packet)['status'] == 'completed'


@pytest.mark.parametrize('stream', [True, False])
def test_revocation_after_marker_serializes_before_private_body(world, stream, monkeypatch):
    owner, packet = seed(world)
    original = service._mark_dispatch_state
    order = []
    revocation = None

    async def concurrent_revoke():
        await revoke(world[0].app.state.session_factory, owner)
        order.append('revoked')

    async def paused_marker(*args, **kwargs):
        nonlocal revocation
        result = await original(*args, **kwargs)
        if args[3] == 'dispatching' and result:
            order.append('marker')
            revocation = asyncio.create_task(concurrent_revoke())
            await asyncio.sleep(0.05)
            assert not revocation.done(), 'guard must serialize revocation until body completion'
        return result

    monkeypatch.setattr(service, '_mark_dispatch_state', paused_marker)
    with chat_server() as server:
        server.allow_response.clear()
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            task = asyncio.create_task(send(world, owner, packet, models, stream))
            try:
                await wait_for_flag(server.received)
                await asyncio.wait_for(revocation, 1)
                assert not task.done()
                assert order == ['marker', 'revoked']
                server.allow_response.set()
                result = await task
                assert result['status'] == 'dispatching'
                await close_result(result)
            finally:
                server.allow_response.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if revocation is not None:
                    await asyncio.gather(revocation, return_exceptions=True)
                await models.close()
        run_async(scenario())


def test_connection_prepare_timeout_holds_no_account_or_subject_guard(world, monkeypatch):
    owner, packet = seed(world)
    from httpcore._backends.anyio import AnyIOBackend
    connecting = asyncio.Event()

    async def stalled_connect(*args, **kwargs):
        connecting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(AnyIOBackend, 'connect_tcp', stalled_connect)
    world[4].memory_send_start_timeout_ms = 200
    with chat_server() as server:
        world[4].chat_model_base_url = server.url

        async def scenario():
            models = Models(world[4])
            models._private_chat()
            task = asyncio.create_task(send(world, owner, packet, models, False))
            try:
                await asyncio.wait_for(connecting.wait(), 1)
                await asyncio.wait_for(revoke(world[0].app.state.session_factory, owner), 0.15)
                result = await asyncio.wait_for(task, 1)
                assert result['status'] == 'unknown'
                assert not server.headers_received.is_set()
                assert state(world, packet)['status'] == 'unknown'
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await models.close()
        run_async(scenario())
