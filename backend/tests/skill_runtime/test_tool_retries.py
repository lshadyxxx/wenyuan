import asyncio
from contextlib import AsyncExitStack
import time
from uuid import uuid4

import httpx
import httpx2
import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.db.base import Base
from app.db import registry as model_registry
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityCall, CapabilityEntry
from app.modules.capabilities.registry import CapabilityRegistry
from app.modules.skill_runtime.errors import exception_code
from app.modules.skill_runtime.mcp_client import McpConnections


class Remote:
    def __init__(self, failures):
        self.failures = list(failures)
        self.calls = 0

    async def call(self, *args, before_dispatch=None):
        if before_dispatch is not None:
            await before_dispatch()
        self.calls += 1
        value = self.failures.pop(0) if self.failures else ({'records': []}, False)
        if isinstance(value, Exception):
            raise value
        return value


def invoke(remote, monkeypatch, *, access='read', args=None, **options):
    monkeypatch.setattr('app.modules.capabilities.registry.RETRY_DELAYS', (0, 0))

    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                account = Account(id=uuid4(), username='retry-admin', role='admin',
                    password_hash='unused', enabled=True, must_change_password=False)
                entry = CapabilityEntry(id=uuid4(), source='mcp', name='erp.query',
                    server_id='erp', status='registered', access=access,
                    manifest={'inputSchema': {'type': 'object', 'required': ['sku'],
                        'properties': {'sku': {'type': 'string'}}}})
                db.add_all([account, entry])
                await db.commit()
                async with AsyncExitStack() as stack:
                    if isinstance(remote, McpConnections):
                        await stack.enter_async_context(remote)
                    result = await CapabilityRegistry(Settings(_env_file=None)).invoke(db,
                        entry_id=entry.id, args={'sku': 'LAMP-001'} if args is None else args,
                        account_id=account.id, connections=remote, **options)
                await db.commit()
                audit = (await db.scalars(select(CapabilityCall))).one()
                assert audit.status == result['status']
                assert audit.error_code == result['error_code']
                return result
        finally:
            await engine.dispose()

    return asyncio.run(scenario())


def http_error(status, library=httpx):
    request = library.Request('POST', 'https://fixture.invalid/mcp')
    return library.HTTPStatusError('private remote text', request=request,
        response=library.Response(status, request=request))


@pytest.mark.parametrize('disable_at', ['connection', 'success', 'failure'])
def test_disable_during_dispatch_honors_call_boundary(monkeypatch, disable_at):
    class DisableDuringCall(Remote):
        async def call(self, *args, before_dispatch=None):
            if disable_at == 'connection':
                await disable()
            if before_dispatch is not None:
                await before_dispatch()
            self.calls += 1
            await disable()
            if disable_at == 'failure':
                raise ConnectionError('first request already sent')
            return {'records': []}, False

    async def disable():
        async with async_sessionmaker(engine)() as db, db.begin():
            await db.execute(update(CapabilityEntry).values(enabled=False))

    async def scenario():
        nonlocal engine
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                account = Account(id=uuid4(), username='toggle-admin', role='admin',
                    password_hash='unused', enabled=True, must_change_password=False)
                entry = CapabilityEntry(id=uuid4(), source='mcp', name='erp.query',
                    server_id='erp', status='registered', access='read', manifest={})
                db.add_all([account, entry])
                await db.commit()
                remote = DisableDuringCall([])
                result = await CapabilityRegistry(Settings(_env_file=None)).invoke(db,
                    entry_id=entry.id, args={}, account_id=account.id, connections=remote, release_for_io=True)
                assert remote.calls == result['attempts'] == (0 if disable_at == 'connection' else 1)
                assert result['status'] == ('ran' if disable_at == 'success' else 'denied')
                assert result['error_code'] == (None if disable_at == 'success' else 'tool_disabled')
        finally:
            await engine.dispose()

    engine = None
    monkeypatch.setattr('app.modules.capabilities.registry.RETRY_DELAYS', (0, 0))
    asyncio.run(scenario())


@pytest.mark.parametrize('failure', [ConnectionError('private'), TimeoutError('private'),
    http_error(503), http_error(429, httpx2)])
def test_transient_failure_attempts_three_then_succeeds(monkeypatch, failure):
    remote = Remote([failure, failure])
    result = invoke(remote, monkeypatch)
    assert result['status'] == 'ran'
    assert result['attempts'] == remote.calls == 3
    assert [row['status'] for row in result['attempt_history']] == ['failed', 'failed', 'ran']


def test_retry_exhaustion_is_bounded_and_has_actionable_details(monkeypatch):
    remote = Remote([ConnectionError('private token')] * 5)
    result = invoke(remote, monkeypatch)
    error = result['content']['error']
    assert remote.calls == error['attempts'] == 3
    assert error['code'] == 'connector_unavailable'
    assert error['message'] and error['detail'] and error['suggestion']
    assert 'private token' not in str(result)


@pytest.mark.parametrize(('failure', 'code'), [(http_error(401), 'remote_authentication_failed'),
    (http_error(403, httpx2), 'remote_permission_denied'),
    (RuntimeError('private'), 'tool_execution_failed'), (http_error(400), 'tool_failed')])
def test_permanent_failures_are_not_retried(monkeypatch, failure, code):
    remote = Remote([failure])
    result = invoke(remote, monkeypatch)
    assert remote.calls == 1
    assert result['content']['error']['code'] == code
    assert not result['content']['error']['retryable']


def test_permission_exception_inside_task_group_keeps_its_classification():
    assert exception_code(ExceptionGroup('transport', [http_error(403)])) == 'remote_permission_denied'


@pytest.mark.parametrize(('access', 'args', 'code'), [('write', None, 'tool_write_forbidden'),
    ('read', {}, 'schema_validation_failed')])
def test_rejected_requests_do_not_call_remote(monkeypatch, access, args, code):
    remote = Remote([])
    result = invoke(remote, monkeypatch, access=access, args=args)
    assert remote.calls == result['attempts'] == 0
    assert result['content']['error']['code'] == code


def test_retries_respect_remaining_call_budget(monkeypatch):
    remote = Remote([TimeoutError()] * 4)
    result = invoke(remote, monkeypatch, max_attempts=2)
    assert remote.calls == result['attempts'] == 2


def test_expired_deadline_prevents_remote_call(monkeypatch):
    remote = Remote([])
    result = invoke(remote, monkeypatch, deadline=time.monotonic() - 1)
    assert remote.calls == 0
    assert result['content']['error']['code'] == 'tool_budget_exhausted'


def test_database_failure_propagates_without_repeating_remote_call(monkeypatch):
    remote = Remote([OperationalError('private SQL', {}, RuntimeError())])
    with pytest.raises(OperationalError):
        invoke(remote, monkeypatch)
    assert remote.calls == 1


def test_business_error_preserves_safe_detail_and_does_not_retry(monkeypatch):
    remote = Remote([({'error': {'code': 'supplier_inactive', 'message': '供应商已停用。'}}, True)])
    result = invoke(remote, monkeypatch)
    assert remote.calls == 1
    assert result['content']['error']['remote_detail'] == '供应商已停用。'


def test_real_mcp_transport_connection_refusal_retries_three_times(monkeypatch):
    import socket
    # Reserve a port without listening so the OS deterministically refuses it.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        settings = Settings(_env_file=None, mcp_servers=[{'id': 'erp',
            'url': f'http://127.0.0.1:{port}/mcp', 'timeout_seconds': 0.2}])
        result = invoke(McpConnections(settings), monkeypatch)
    assert result['attempts'] == 3, result
    assert result['error_code'] in ('connector_unavailable', 'tool_timeout')
