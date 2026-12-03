import asyncio
import threading
import time

import httpx
import pytest

from app.core.config import Settings
from app.integrations.models.chat import Models
from app.integrations.models.memory_transport import (
    AsyncMemoryBoundary, AsyncMemoryTransport, MemoryTransportError,
    SyncMemoryBoundary, async_boundary, sync_boundary,
)
from support.memory_transport import chat_server, stall_after_partial_write


MESSAGES = [{'role': 'user', 'content': '合成私人偏好🌱\n"先说明条件"'}]


def run(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


def settings(server):
    return Settings(_env_file=None, chat_model_name='test-chat',
                    chat_model_base_url=server.url, chat_model_api_key='test-only',
                    qa_first_token_timeout_seconds=3)


@pytest.mark.parametrize('stream', [True, False])
def test_real_sdk_releases_at_body_write_before_first_response(stream):
    with chat_server() as server:
        server.allow_response.clear()

        async def scenario():
            released = asyncio.Event()
            events = []

            async def admit():
                events.append('admitted')

            async def release():
                events.append('body_written')
                released.set()

            boundary = AsyncMemoryBoundary(admit=admit, release=release)
            models = Models(settings(server))

            async def request():
                token = async_boundary.set(boundary)
                try:
                    if stream:
                        return ''.join([part async for part in models.stream(MESSAGES)])
                    return (await models.invoke(MESSAGES)).content
                finally:
                    async_boundary.reset(token)

            task = asyncio.create_task(request())
            try:
                await asyncio.wait_for(released.wait(), 2)
                assert not task.done()
                assert boundary.response_started_at is None
                server.allow_response.set()
                assert await task == '合成回答。'
                assert events == ['admitted', 'body_written']
                assert boundary.response_started_at is not None
                assert boundary.summary()['request_body_sha256'] == server.requests[0]['sha256']
                assert MESSAGES[0]['content'] not in str(boundary.summary())
            finally:
                server.allow_response.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await models.close()

        run(scenario())


def test_sync_sdk_releases_guard_before_inference():
    with chat_server() as server:
        server.allow_response.clear()
        released = threading.Event()
        events = []

        def admit():
            events.append('admitted')

        def release():
            events.append('body_written')
            released.set()

        boundary = SyncMemoryBoundary(admit=admit, release=release)
        models = Models(settings(server))
        result = []

        def request():
            token = sync_boundary.set(boundary)
            try:
                result.append(models.invoke_sync(MESSAGES).content)
            finally:
                sync_boundary.reset(token)
                models.close_sync()

        worker = threading.Thread(target=request)
        worker.start()
        try:
            assert released.wait(2)
            assert worker.is_alive()
            assert boundary.response_started_at is None
            server.allow_response.set()
            worker.join(5)
            assert result == ['合成回答。']
            assert events == ['admitted', 'body_written']
            assert boundary.request_body_sha256 == server.requests[0]['sha256']
        finally:
            server.allow_response.set()
            worker.join(5)


def test_same_boundary_cannot_send_twice():
    with chat_server() as server:
        async def scenario():
            async def noop():
                pass

            boundary = AsyncMemoryBoundary(admit=noop, release=noop)
            models = Models(settings(server))
            token = async_boundary.set(boundary)
            try:
                await models.invoke(MESSAGES)
                with pytest.raises(MemoryTransportError, match='already_prepared'):
                    await models.invoke(MESSAGES)
                assert len(server.requests) == 1
            finally:
                async_boundary.reset(token)
                await models.close()
        run(scenario())


@pytest.mark.parametrize('status', [307, 429, 500])
@pytest.mark.parametrize('stream', [True, False])
def test_redirect_and_provider_errors_have_no_hidden_retries(status, stream):
    with chat_server() as server:
        server.status = status

        async def scenario():
            async def noop():
                pass

            boundary = AsyncMemoryBoundary(admit=noop, release=noop)
            models = Models(settings(server))
            token = async_boundary.set(boundary)
            try:
                with pytest.raises(Exception):
                    if stream:
                        [part async for part in models.stream(MESSAGES)]
                    else:
                        await models.invoke(MESSAGES)
                assert boundary.body_written_at is not None
                assert boundary.response_status == status
                assert len(server.requests) == 1
            finally:
                async_boundary.reset(token)
                await models.close()
        run(scenario())


def test_cancelled_response_has_no_late_request_or_retry():
    with chat_server() as server:
        server.allow_response.clear()

        async def scenario():
            released = asyncio.Event()

            async def admit():
                pass

            async def release():
                released.set()

            boundary = AsyncMemoryBoundary(admit=admit, release=release)
            models = Models(settings(server))

            async def request():
                token = async_boundary.set(boundary)
                try:
                    await models.invoke(MESSAGES)
                finally:
                    async_boundary.reset(token)

            task = asyncio.create_task(request())
            try:
                await asyncio.wait_for(released.wait(), 2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                server.allow_response.set()
                await asyncio.sleep(0.05)
                assert len(server.requests) == 1
                assert boundary.response_started_at is None
            finally:
                server.allow_response.set()
                await models.close()
        run(scenario())


def test_payload_drift_is_rejected_before_network():
    async def scenario():
        boundary = AsyncMemoryBoundary()
        boundary.prepare(MESSAGES, 'test-chat', False)
        token = async_boundary.set(boundary)
        transport = AsyncMemoryTransport()
        try:
            request = httpx.Request('POST', 'http://127.0.0.1:1/v1/chat/completions',
                                    json={'model': 'other', 'messages': MESSAGES})
            with pytest.raises(MemoryTransportError, match='request_changed'):
                await transport.handle_async_request(request)
            assert boundary.request_body_sha256 is None
        finally:
            async_boundary.reset(token)
            await transport.aclose()
    run(scenario())


@pytest.mark.parametrize('stream', [True, False])
def test_cancel_during_blocked_body_closes_writer_without_complete_or_replay(stream, monkeypatch):
    stall_after_partial_write(monkeypatch)
    with chat_server() as server:
        server.allow_read.clear()
        server.disconnect = True

        async def scenario():
            async def noop():
                pass
            boundary = AsyncMemoryBoundary(admit=noop, release=noop)
            models = Models(settings(server))

            async def request():
                token = async_boundary.set(boundary)
                try:
                    messages = [{'role': 'user', 'content': 'x' * (256 * 1024)}]
                    if stream:
                        return [part async for part in models.stream(messages)]
                    return await models.invoke(messages)
                finally:
                    async_boundary.reset(token)

            task = asyncio.create_task(request())
            try:
                async with asyncio.timeout(3):
                    while not server.headers_received.is_set():
                        await asyncio.sleep(0.005)
                assert not task.done() and boundary.body_written_at is None
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert boundary.network_started_at is not None
                server.allow_read.set()
                async with asyncio.timeout(3):
                    while not server.received.is_set():
                        await asyncio.sleep(0.005)
                assert 0 < server.requests[0]['bytes'] < server.expected_bytes
                assert boundary.body_written_at is None
                await asyncio.sleep(0.05)
                assert len(server.requests) == 1
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await models.close()
        run(scenario())


def test_sync_partial_write_timeout_has_no_completion_or_retry(monkeypatch):
    stall_after_partial_write(monkeypatch)
    with chat_server() as server:
        server.allow_read.clear()
        server.disconnect = True
        boundary = SyncMemoryBoundary(admit=lambda: None, release=lambda: None,
                                      start_timeout_seconds=0.1)
        models = Models(settings(server))
        token = sync_boundary.set(boundary)
        started = time.monotonic()
        try:
            with pytest.raises(Exception):
                models.invoke_sync([{'role': 'user', 'content': 'x' * (256 * 1024)}])
            assert time.monotonic() - started < 3
            assert boundary.network_started_at is not None
            assert boundary.body_written_at is None
            server.allow_read.set()
            assert server.received.wait(3)
            assert 0 < server.requests[0]['bytes'] < server.expected_bytes
            assert len(server.requests) == 1
        finally:
            sync_boundary.reset(token)
            models.close_sync()


@pytest.mark.parametrize('status', [307, 429, 500])
def test_sync_provider_failure_does_not_replay(status):
    with chat_server() as server:
        server.status = status
        boundary = SyncMemoryBoundary(admit=lambda: None, release=lambda: None)
        models = Models(settings(server))
        token = sync_boundary.set(boundary)
        try:
            with pytest.raises(Exception):
                models.invoke_sync(MESSAGES)
            assert len(server.requests) == 1
            assert boundary.body_written_at is not None
            assert boundary.response_status == status
        finally:
            sync_boundary.reset(token)
            models.close_sync()
