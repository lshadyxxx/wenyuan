"""DNS preflight can retry; provider mutations never replay automatically."""
import socket
import pytest
import urllib3
from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.integrations.mineru import MinerUClient


def install_transport(monkeypatch, resolutions, *, request_error=None):
    calls = {"dns": 0, "http": [], "sleeps": []}
    def resolve(*args, **kwargs):
        calls["dns"] += 1
        value = resolutions[min(calls["dns"] - 1, len(resolutions) - 1)]
        if isinstance(value, Exception):
            raise value
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (value, 443))]
    class Response:
        status = 200
        def read(self, amount): return b""
        def close(self): pass
        def release_conn(self): pass
    class Pool:
        def __init__(self, *args, **kwargs): pass
        def urlopen(self, method, path, **kwargs):
            calls["http"].append(method)
            if request_error:
                raise request_error
            return Response()
        def close(self): pass
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(urllib3, "HTTPSConnectionPool", Pool)
    monkeypatch.setattr("app.integrations.mineru.time.sleep", calls["sleeps"].append)
    return calls


@pytest.mark.parametrize("method", ["POST", "PUT", "GET"])
def test_transient_dns_sends_exactly_one_http_request(monkeypatch, method):
    calls = install_transport(monkeypatch, [socket.gaierror(-3, "temporary"), socket.gaierror(-3, "temporary"), "8.8.8.8"])
    assert MinerUClient(Settings(_env_file=None))._request(method, "https://provider.example/signed?token=private", body=b"payload") == b""
    assert calls == {"dns": 3, "http": [method], "sleeps": [0.2, 0.4]}


def test_exhausted_resolution_sends_nothing_and_redacts_error(monkeypatch, caplog):
    calls = install_transport(monkeypatch, [socket.gaierror(-3, "private-token")])
    with pytest.raises(ParserError) as caught:
        MinerUClient(Settings(_env_file=None)).upload("https://provider.example/signed?token=private-token", b"data")
    assert caught.value.code == "provider_dns_error"
    assert calls["dns"] == 3 and calls["http"] == []
    assert "private-token" not in caplog.text + str(caught.value)


def test_private_resolved_address_still_rejected(monkeypatch):
    calls = install_transport(monkeypatch, [socket.gaierror(-3, "temporary"), "127.0.0.1"])
    with pytest.raises(ParserError) as caught:
        MinerUClient(Settings(_env_file=None)).upload("https://provider.example/signed", b"data")
    assert caught.value.code == "unsafe_provider_url" and calls["http"] == []


def test_http_failure_never_retries_request_or_dns(monkeypatch):
    calls = install_transport(monkeypatch, ["8.8.8.8"], request_error=urllib3.exceptions.ReadTimeoutError(None, "/signed", "private"))
    with pytest.raises(ParserError) as caught:
        MinerUClient(Settings(_env_file=None)).upload("https://provider.example/signed", b"data")
    assert caught.value.code == "provider_timeout"
    assert calls == {"dns": 1, "http": ["PUT"], "sleeps": []}
