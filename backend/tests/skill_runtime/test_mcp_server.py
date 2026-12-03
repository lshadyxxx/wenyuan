import asyncio
from types import SimpleNamespace

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.modules.retrieval_agent.mcp_server import RetrievalMcp
from support.indexing import world


def test_app_mount_is_disabled_by_default_and_authenticated_when_enabled(world):
    from app.bootstrap import create_app
    from fastapi.testclient import TestClient
    assert world[0].get('/mcp').status_code == 404
    settings = world[4]
    settings.wenyuan_mcp_enabled = True
    settings.wenyuan_mcp_account = 'testadmin'
    settings.wenyuan_mcp_token = 'isolated-route-token'
    app = create_app(settings)
    with TestClient(app, backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
        assert client.get('/mcp').status_code == 401
        result = client.post('/mcp', headers={'Authorization':'Bearer isolated-route-token',
            'Accept':'application/json, text/event-stream'}, json={'jsonrpc':'2.0','id':1,'method':'initialize',
            'params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
        assert result.status_code == 200, result.text
        assert result.json()['result']['serverInfo']['name'] == 'Wenyuan knowledge retrieval'


def test_protocol_auth_list_required_scope_and_account_disable(world, monkeypatch):
    settings=world[4]
    settings.wenyuan_mcp_token='isolated-test-token'
    settings.wenyuan_mcp_account='testadmin'
    endpoint=RetrievalMcp(world[0].app,settings)
    async def search(query, kb_ids, top_k):
        assert kb_ids == ['00000000-0000-0000-0000-000000000001']
        return dict(standalone_question=query, subqueries=[], items=[], insufficient=['q1'], notices=[])
    monkeypatch.setattr(endpoint, 'search', search)
    async def run():
        transport=httpx2.ASGITransport(app=endpoint)
        async with endpoint.lifespan(), httpx2.AsyncClient(transport=transport) as client:
            response=await client.post('http://test/mcp')
            assert response.status_code==401
            client.headers['Authorization']='Bearer incorrect-token'
            assert (await client.post('http://test/mcp')).status_code == 401
            client.headers['Authorization']='Bearer isolated-test-token'
            async with streamable_http_client('http://test/mcp',http_client=client) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    tools=await session.list_tools()
                    assert {tool.name for tool in tools.tools}=={'kb_list','kb_search'}
                    result=await session.call_tool('kb_list',{})
                    assert not result.is_error
                    result=await session.call_tool('kb_search',{'query':'规则'})
                    assert result.is_error
                    result=await session.call_tool('kb_search',{'query':'规则', 'kb_ids':['00000000-0000-0000-0000-000000000001']})
                    assert not result.is_error
                    assert result.structured_content['insufficient'] == ['q1']
            from sqlalchemy import select
            from sqlalchemy.orm import Session
            from app.modules.accounts.models import Account
            with Session(world[2]) as db, db.begin():
                account = db.scalar(select(Account).where(Account.username == 'testadmin'))
                account.enabled = False
            assert (await client.post('http://test/mcp')).status_code == 401
    asyncio.run(run())


def test_concurrency_returns_busy(world):
    endpoint=RetrievalMcp(world[0].app,world[4])
    endpoint.settings.wenyuan_mcp_account='testadmin'
    async def run():
        release=asyncio.Event()
        entered=0
        async def slow():
            nonlocal entered
            entered+=1
            await release.wait()
            return {}
        first=asyncio.create_task(endpoint.invoke('kb_search',{},slow))
        second=asyncio.create_task(endpoint.invoke('kb_search',{},slow))
        while entered<2:
            await asyncio.sleep(.01)
        try:
            await endpoint.invoke('kb_search',{},slow)
        except ValueError as error:
            assert str(error)=='busy'
        else:
            raise AssertionError('third request admitted')
        release.set()
        await asyncio.gather(first,second)
    asyncio.run(run())
