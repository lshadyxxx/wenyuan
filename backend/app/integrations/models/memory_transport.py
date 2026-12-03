"""Request-body boundaries for one private Chat call.

HTTP/1.1 body completion is reported by httpcore after its network writes.
The stream guard also requires admission before yielding any private bytes.
Only hashes and timestamps leave this request-local object.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import json
import time
from typing import Awaitable, Callable

import httpx


class MemoryTransportError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class RequestEvidence:
    expected_messages: list[dict] | None = field(default=None, repr=False)
    expected_model: str | None = None
    expected_stream: bool | None = None
    request_body_sha256: str | None = None
    network_started_at: str | None = None
    body_written_at: str | None = None
    response_started_at: str | None = None
    response_status: int | None = None
    admitted: bool = False
    claimed: bool = False

    def prepare(self, messages, model: str, stream: bool) -> None:
        from app.integrations.models.chat_budget import logical_messages
        if self.expected_messages is not None or self.claimed:
            raise MemoryTransportError('memory_call_already_prepared')
        self.expected_messages = logical_messages(messages)
        self.expected_model, self.expected_stream = model, stream

    def claim(self, request: httpx.Request) -> None:
        if self.claimed:
            raise MemoryTransportError('memory_call_cannot_replay')
        self.claimed = True
        if request.method != 'POST' or not request.url.path.endswith('/chat/completions'):
            raise MemoryTransportError('memory_transport_endpoint_unsupported')
        try:
            body = request.content
            payload = json.loads(body)
        except (httpx.RequestNotRead, ValueError) as error:
            raise MemoryTransportError('memory_transport_requires_buffered_json') from error
        if (not isinstance(payload, dict) or self.expected_messages is None
                or payload.get('messages') != self.expected_messages
                or payload.get('model') != self.expected_model
                or bool(payload.get('stream', False)) != self.expected_stream):
            raise MemoryTransportError('memory_request_changed')
        self.request_body_sha256 = hashlib.sha256(body).hexdigest()

    def summary(self) -> dict:
        return dict(version=1, protocol='http11',
                    request_body_sha256=self.request_body_sha256,
                    network_started_at=self.network_started_at,
                    body_written_at=self.body_written_at,
                    response_started_at=self.response_started_at,
                    response_status=self.response_status)


@dataclass
class AsyncMemoryBoundary(RequestEvidence):
    admit: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)
    release: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)

    async def trace(self, event: str, info: dict) -> None:
        if event == 'http11.send_request_headers.started':
            if self.admitted or self.admit is None:
                raise MemoryTransportError('memory_transport_admission_unavailable')
            await self.admit()
            self.admitted = True
        elif event == 'http11.send_request_body.complete':
            if not self.network_started_at or self.release is None:
                raise MemoryTransportError('memory_body_boundary_missing')
            self.body_written_at = _now()
            await self.release()
        elif event == 'http11.receive_response_headers.complete':
            self.response_started_at = _now()
            self.response_status = info['return_value'][1]


@dataclass
class SyncMemoryBoundary(RequestEvidence):
    admit: Callable[[], None] | None = field(default=None, repr=False)
    release: Callable[[], None] | None = field(default=None, repr=False)
    start_timeout_seconds: float = 1.0
    write_deadline: float | None = None
    call_deadline: float | None = None

    def trace(self, event: str, info: dict) -> None:
        if event == 'http11.send_request_headers.started':
            if self.admitted or self.admit is None:
                raise MemoryTransportError('memory_transport_admission_unavailable')
            self.admit()
            self.admitted = True
            self.write_deadline = time.monotonic() + self.start_timeout_seconds
        elif event == 'http11.send_request_body.started':
            remaining = self.write_deadline - time.monotonic()
            if remaining <= 0:
                raise MemoryTransportError('memory_body_write_timeout')
            request = info['request']
            request.extensions['timeout'] = {
                **request.extensions.get('timeout', {}), 'write': remaining,
            }
        elif event == 'http11.send_request_body.complete':
            if not self.network_started_at or self.release is None:
                raise MemoryTransportError('memory_body_boundary_missing')
            if time.monotonic() > self.write_deadline:
                raise MemoryTransportError('memory_body_write_timeout')
            self.body_written_at = _now()
            self.release()
        elif event == 'http11.receive_response_headers.complete':
            self.response_started_at = _now()
            self.response_status = info['return_value'][1]


async_boundary: ContextVar[AsyncMemoryBoundary | None] = ContextVar('memory_async_boundary', default=None)
sync_boundary: ContextVar[SyncMemoryBoundary | None] = ContextVar('memory_sync_boundary', default=None)


class _AsyncPrivateBody(httpx.AsyncByteStream):
    def __init__(self, stream, boundary: AsyncMemoryBoundary):
        self.stream, self.boundary = stream, boundary

    async def __aiter__(self):
        async for part in self.stream:
            if not self.boundary.admitted:
                raise MemoryTransportError('memory_body_without_admission')
            if self.boundary.network_started_at is None:
                self.boundary.network_started_at = _now()
            yield part

    async def aclose(self):
        await self.stream.aclose()


class _SyncPrivateBody(httpx.SyncByteStream):
    def __init__(self, stream, boundary: SyncMemoryBoundary):
        self.stream, self.boundary = stream, boundary

    def __iter__(self):
        for part in self.stream:
            if not self.boundary.admitted or time.monotonic() >= self.boundary.write_deadline:
                raise MemoryTransportError('memory_body_without_live_admission')
            if self.boundary.network_started_at is None:
                self.boundary.network_started_at = _now()
            yield part

    def close(self):
        self.stream.close()


class AsyncMemoryTransport(httpx.AsyncHTTPTransport):
    def __init__(self):
        super().__init__(http1=True, http2=False, retries=0)

    async def handle_async_request(self, request):
        boundary = async_boundary.get()
        if boundary is None:
            return await super().handle_async_request(request)
        boundary.claim(request)
        request.extensions['trace'] = boundary.trace
        request.stream = _AsyncPrivateBody(request.stream, boundary)
        response = await super().handle_async_request(request)
        if not boundary.body_written_at or 300 <= response.status_code < 400:
            await response.aclose()
            raise MemoryTransportError('memory_transport_incomplete_or_redirected')
        return response


class SyncMemoryTransport(httpx.HTTPTransport):
    def __init__(self):
        super().__init__(http1=True, http2=False, retries=0)
        import httpcore
        import ssl
        from app.integrations.models.memory_sync_network import DeadlineBackend
        self._pool.close()
        self._pool = httpcore.ConnectionPool(ssl_context=ssl.create_default_context(),
            max_connections=1, max_keepalive_connections=0, http1=True, http2=False,
            retries=0, network_backend=DeadlineBackend())

    def handle_request(self, request):
        boundary = sync_boundary.get()
        if boundary is None:
            return super().handle_request(request)
        boundary.claim(request)
        request.extensions['trace'] = boundary.trace
        timeouts = dict(request.extensions.get('timeout', {}))
        if boundary.call_deadline is not None:
            remaining = boundary.call_deadline - time.monotonic()
            if remaining <= 0:
                raise MemoryTransportError('memory_call_deadline_exceeded')
            for phase in ('pool','connect','read','write'):
                timeouts[phase] = min(timeouts.get(phase) or remaining, remaining)
        timeouts['write'] = min(timeouts.get('write') or boundary.start_timeout_seconds,
                                boundary.start_timeout_seconds)
        request.extensions['timeout'] = timeouts
        request.stream = _SyncPrivateBody(request.stream, boundary)
        response = super().handle_request(request)
        if not boundary.body_written_at or 300 <= response.status_code < 400:
            response.close()
            raise MemoryTransportError('memory_transport_incomplete_or_redirected')
        return response
