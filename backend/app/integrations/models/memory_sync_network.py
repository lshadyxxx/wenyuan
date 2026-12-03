"""Direct HTTP/1.1 socket I/O with a shared monotonic deadline.

httpcore's default sync stream resets a full timeout after every partial send.
This backend recalculates the remaining allowance before each OS operation.
DNS uses an owned short-lived process so a stuck resolver cannot outlive the
call. No request, credential, database handle or model output enters it.
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import sys
import time

import httpcore


def remaining(timeout, *, writing=False):
    from app.integrations.models.memory_transport import sync_boundary
    boundary = sync_boundary.get()
    limits = [timeout] if timeout is not None else []
    if boundary is not None:
        if boundary.call_deadline is not None:
            limits.append(boundary.call_deadline - time.monotonic())
        if writing and boundary.write_deadline is not None:
            limits.append(boundary.write_deadline - time.monotonic())
    result = min(limits) if limits else None
    if result is not None and result <= 0:
        raise (httpcore.WriteTimeout if writing else httpcore.ReadTimeout)('memory_deadline_exceeded')
    return result


_RESOLVE = ('import json,socket,sys; host,port=json.loads(sys.stdin.read()); '
            'print(json.dumps(socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)))')


def resolve(host, port, timeout):
    process = subprocess.Popen([sys.executable, '-I', '-c', _RESOLVE],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={key: os.environ[key] for key in ('SystemRoot','WINDIR','SYSTEMDRIVE','TEMP','TMP')
             if key in os.environ},
        text=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    try:
        output, _ = process.communicate(json.dumps([host, port]), timeout=remaining(timeout))
        if process.returncode != 0:
            raise httpcore.ConnectError('memory_dns_failed')
        return json.loads(output)
    except subprocess.TimeoutExpired:
        raise httpcore.ConnectTimeout('memory_dns_deadline_exceeded') from None
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=1)


class DeadlineStream(httpcore.NetworkStream):
    def __init__(self, sock):
        self.sock = sock

    def read(self, max_bytes, timeout=None):
        try:
            self.sock.settimeout(remaining(timeout))
            result = self.sock.recv(max_bytes)
            remaining(timeout)
            return result
        except (socket.timeout, TimeoutError):
            raise httpcore.ReadTimeout('memory_read_deadline_exceeded') from None
        except OSError:
            raise httpcore.ReadError('memory_read_failed') from None

    def write(self, buffer, timeout=None):
        # A single slow partial write cannot restart the aggregate allowance.
        until = time.monotonic() + timeout if timeout is not None else None
        view = memoryview(buffer)
        try:
            while view:
                allowance = None if until is None else until - time.monotonic()
                self.sock.settimeout(remaining(allowance, writing=True))
                sent = self.sock.send(view)
                if sent <= 0:
                    raise httpcore.WriteError('memory_socket_closed')
                view = view[sent:]
            remaining(None if until is None else until - time.monotonic(), writing=True)
        except (socket.timeout, TimeoutError):
            raise httpcore.WriteTimeout('memory_write_deadline_exceeded') from None
        except OSError:
            raise httpcore.WriteError('memory_write_failed') from None

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        if isinstance(self.sock, ssl.SSLSocket):
            raise httpcore.ConnectError('memory_nested_tls_unsupported')
        try:
            self.sock.settimeout(remaining(timeout))
            upgraded = ssl_context.wrap_socket(self.sock, server_hostname=server_hostname)
            self.sock = upgraded
            remaining(timeout)
            return self
        except (socket.timeout, TimeoutError):
            self.close()
            raise httpcore.ConnectTimeout('memory_tls_deadline_exceeded') from None
        except OSError:
            self.close()
            raise httpcore.ConnectError('memory_tls_failed') from None

    def close(self):
        self.sock.close()

    def get_extra_info(self, info):
        if info == 'socket': return self.sock
        if info == 'ssl_object': return getattr(self.sock, '_sslobj', None)
        if info == 'client_addr': return self.sock.getsockname()
        if info == 'server_addr': return self.sock.getpeername()
        if info == 'is_readable':
            from httpcore._utils import is_socket_readable
            return is_socket_readable(self.sock)
        return None


class DeadlineBackend(httpcore.NetworkBackend):
    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        until = time.monotonic() + timeout if timeout is not None else None
        allowance = lambda: remaining(None if until is None else until - time.monotonic())
        try:
            addresses = resolve(host, port, allowance())
            for family, kind, proto, _, address in addresses:
                sock = socket.socket(family, kind, proto)
                try:
                    sock.settimeout(allowance())
                    if local_address is not None: sock.bind((local_address, 0))
                    for option in socket_options or []: sock.setsockopt(*option)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.connect(tuple(address))
                    allowance()
                    return DeadlineStream(sock)
                except (OSError, httpcore.TimeoutException):
                    sock.close()
            raise httpcore.ConnectError('memory_connect_failed')
        except (httpcore.ReadTimeout, socket.timeout, TimeoutError):
            raise httpcore.ConnectTimeout('memory_connect_deadline_exceeded') from None

    def connect_unix_socket(self, *args, **kwargs):
        raise httpcore.ConnectError('memory_unix_socket_unsupported')
