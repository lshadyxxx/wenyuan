"""OS socket operations, no model responses or provider simulators."""
import socket
import threading
import time

import httpcore
import pytest

from app.integrations.models.memory_sync_network import DeadlineStream
from app.integrations.models.memory_transport import SyncMemoryBoundary, sync_boundary


def test_partial_socket_writes_share_one_deadline():
    a,b=socket.socketpair()
    class OneByteSocket:
        def settimeout(self,value): a.settimeout(value)
        def send(self,buffer):
            time.sleep(.015)
            return a.send(buffer[:1])
    boundary=SyncMemoryBoundary(call_deadline=time.monotonic()+1,
        write_deadline=time.monotonic()+.065)
    token=sync_boundary.set(boundary)
    started=time.monotonic()
    try:
        with pytest.raises(httpcore.WriteTimeout):
            DeadlineStream(OneByteSocket()).write(b'x'*100,timeout=.3)
        assert time.monotonic()-started < .2
        assert 0<len(b.recv(100))<100
    finally:
        sync_boundary.reset(token);a.close();b.close()


def test_dripping_real_socket_reads_cannot_reset_call_deadline():
    a,b=socket.socketpair()
    stop=threading.Event()
    def drip():
        while not stop.wait(.01):
            try:b.send(b'x')
            except OSError:return
    thread=threading.Thread(target=drip);thread.start()
    token=sync_boundary.set(SyncMemoryBoundary(call_deadline=time.monotonic()+.08))
    received=0;started=time.monotonic()
    try:
        with pytest.raises(httpcore.ReadTimeout):
            while True:
                received+=len(DeadlineStream(a).read(1,timeout=1))
        assert received>1 and time.monotonic()-started<.2
    finally:
        stop.set();thread.join(1);sync_boundary.reset(token);a.close();b.close()


def test_dns_timeout_reaps_real_child_and_does_not_inherit_secret_env(monkeypatch):
    from app.integrations.models import memory_sync_network as network
    import subprocess
    original=subprocess.Popen
    children=[];child_env=[]
    def observe(*args,**kwargs):
        child_env.append(kwargs['env'])
        child=original(*args,**kwargs);children.append(child);return child
    monkeypatch.setattr(network.subprocess,'Popen',observe)
    monkeypatch.setattr(network,'_RESOLVE','import time; time.sleep(10)')
    monkeypatch.setenv('SYNTHETIC_MODEL_SECRET','must-not-enter-resolver')
    token=sync_boundary.set(SyncMemoryBoundary(call_deadline=time.monotonic()+.1))
    started=time.monotonic()
    try:
        with pytest.raises(httpcore.ConnectTimeout):network.resolve('example.test',443,1)
        assert time.monotonic()-started<1
        assert children and children[0].poll() is not None
        assert 'SYNTHETIC_MODEL_SECRET' not in child_env[0]
    finally:sync_boundary.reset(token)


def test_stalled_tls_handshake_obeys_call_deadline_and_closes_socket():
    import ssl
    a, b = socket.socketpair()
    stream = DeadlineStream(a)
    token = sync_boundary.set(SyncMemoryBoundary(call_deadline=time.monotonic() + .12))
    started = time.monotonic()
    try:
        with pytest.raises(httpcore.ConnectTimeout):
            stream.start_tls(ssl.create_default_context(), 'localhost', timeout=2)
        assert time.monotonic() - started < .6
        assert stream.sock.fileno() == -1
    finally:
        sync_boundary.reset(token)
        stream.close()
        b.close()


def test_real_refused_connection_never_admits_body():
    from app.integrations.models.memory_sync_network import DeadlineBackend
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    port = listener.getsockname()[1]
    listener.close()
    boundary = SyncMemoryBoundary(call_deadline=time.monotonic() + 1)
    token = sync_boundary.set(boundary)
    started = time.monotonic()
    try:
        with pytest.raises(httpcore.ConnectError):
            DeadlineBackend().connect_tcp('127.0.0.1', port, timeout=2)
        assert not boundary.admitted and boundary.network_started_at is None
        assert time.monotonic() - started < 1.5
    finally:
        sync_boundary.reset(token)


def test_actual_pool_starvation_is_bounded_before_private_admission():
    import httpx
    from app.integrations.models.memory_transport import SyncMemoryTransport
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    listener.settimeout(2)
    stop = threading.Event()
    accepted = []
    def hold_connection():
        connection, _ = listener.accept()
        accepted.append(connection)
        try:
            connection.recv(4096)
            connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\n')
            stop.wait(3)
        finally:
            connection.close()
    worker = threading.Thread(target=hold_connection)
    worker.start()
    transport = SyncMemoryTransport()
    client = httpx.Client(transport=transport, timeout=2)
    url = f'http://127.0.0.1:{listener.getsockname()[1]}'
    first = None
    token = None
    try:
        first = client.send(client.build_request('GET', url + '/hold'), stream=True)
        boundary = SyncMemoryBoundary(admit=lambda: None, release=lambda: None)
        messages = [{'role': 'user', 'content': 'synthetic boundary probe'}]
        boundary.prepare(messages, 'boundary-probe', False)
        boundary.call_deadline = time.monotonic() + .1
        token = sync_boundary.set(boundary)
        started = time.monotonic()
        with pytest.raises(httpx.PoolTimeout):
            client.post(url + '/chat/completions', json=dict(model='boundary-probe', messages=messages))
        assert time.monotonic() - started < .5
        assert not boundary.admitted and boundary.network_started_at is None
        assert len(accepted) == 1
    finally:
        if token is not None:
            sync_boundary.reset(token)
        if first is not None:
            first.close()
        client.close()
        stop.set()
        listener.close()
        worker.join(3)
        assert not worker.is_alive()
