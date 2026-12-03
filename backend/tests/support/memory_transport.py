"""Loopback Chat server for real SDK/HTTP memory-boundary tests."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time


async def simulate_memory_body_send(messages, *, before_body=None):
    """Application-test seam only; it supplies no actual HTTP proof."""
    from datetime import UTC, datetime
    from app.integrations.models.memory_transport import async_boundary
    boundary = async_boundary.get()
    if boundary is None:
        return
    await boundary.trace('http11.send_request_headers.started', {})
    if before_body is not None:
        await before_body()
    boundary.network_started_at = datetime.now(UTC).isoformat()
    await boundary.trace('http11.send_request_body.complete', {})


def stall_after_partial_write(monkeypatch):
    """Fault injection at httpcore's real network boundary, after 64 bytes.

    Windows loopback queues even very large bodies, so a paused server alone
    does not reliably stall a client write. This deliberately stalls the actual
    backend write coroutine after a real partial socket write. Sync calls get
    an explicit WriteTimeout; they do not prove OS timeout timing.
    """
    import asyncio
    from httpcore import WriteTimeout
    from httpcore._backends.anyio import AnyIOStream
    from httpcore._backends.sync import SyncStream
    async_write, sync_write = AnyIOStream.write, SyncStream.write

    async def blocked(self, buffer, timeout=None):
        if len(buffer) > 65536:
            await async_write(self, buffer[:64], timeout)
            await asyncio.Event().wait()
        else:
            await async_write(self, buffer, timeout)

    def failed(self, buffer, timeout=None):
        if len(buffer) > 65536:
            sync_write(self, buffer[:64], timeout)
            raise WriteTimeout('controlled partial-write timeout')
        sync_write(self, buffer, timeout)

    monkeypatch.setattr(AnyIOStream, 'write', blocked)
    monkeypatch.setattr(SyncStream, 'write', failed)


class ChatServer:
    def __init__(self):
        self.received = threading.Event()
        self.headers_received = threading.Event()
        self.allow_response = threading.Event()
        self.allow_response.set()
        self.allow_read = threading.Event()
        self.allow_read.set()
        self.requests = []
        self.expected_bytes = None
        self.status = 200
        self.disconnect = False
        self.empty = False
        self.port = None

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}/v1'


@contextmanager
def chat_server():
    state = ChatServer()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_args):
            pass

        def do_POST(self):
            state.headers_received.set()
            state.allow_read.wait(5)
            self.connection.settimeout(2)
            size = int(self.headers['Content-Length'])
            state.expected_bytes = size
            try:
                # Keep partial reads observable when a blocked writer closes.
                chunks = []
                remaining = size
                while remaining:
                    chunk = self.rfile.read1(min(65536, remaining))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                body = b''.join(chunks)
            except (TimeoutError, ConnectionError):
                body = b''
            try:
                payload = json.loads(body)
            except ValueError:
                payload = {}
            state.requests.append(dict(
                bytes=len(body), sha256=hashlib.sha256(body).hexdigest(),
                received_at=time.monotonic(), path=self.path,
                stream=payload.get('stream', False),
            ))
            state.received.set()
            state.allow_response.wait(5)
            if state.disconnect:
                self.close_connection = True
                return
            if state.status == 307:
                result = b''
                content_type = 'application/json'
            elif state.status >= 400:
                result = json.dumps({'error': {'message': 'controlled failure', 'type': 'server_error'}}).encode()
                content_type = 'application/json'
            elif payload.get('stream'):
                choice = {'index': 0, 'delta': {'content': '' if state.empty else '合成回答。'},
                          'finish_reason': 'stop'}
                chunk = {'id': 'synthetic-call', 'object': 'chat.completion.chunk',
                         'created': 0, 'model': 'test-chat', 'choices': [choice]}
                result = ('data: ' + json.dumps(chunk, ensure_ascii=False)
                          + '\n\ndata: [DONE]\n\n').encode()
                content_type = 'text/event-stream'
            else:
                result = json.dumps({
                    'id': 'synthetic-call', 'object': 'chat.completion', 'created': 0,
                    'model': 'test-chat', 'choices': [{'index': 0, 'finish_reason': 'stop',
                    'message': {'role': 'assistant', 'content': '' if state.empty else '合成回答。'}}],
                    'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
                }, ensure_ascii=False).encode()
                content_type = 'application/json'
            try:
                self.send_response(state.status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(result)))
                self.send_header('Connection', 'close')
                if state.status == 307:
                    self.send_header('Location', state.url + '/chat/completions')
                self.end_headers()
                self.wfile.write(result)
            except (ConnectionError, OSError):
                pass
            self.close_connection = True

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    state.port = server.server_port
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield state
    finally:
        state.allow_read.set()
        state.allow_response.set()
        server.shutdown()
        server.server_close()
        worker.join(5)
