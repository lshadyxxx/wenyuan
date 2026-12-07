import asyncio
import importlib.util
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest


@pytest.fixture
def demo_hub(monkeypatch):
    monkeypatch.setenv('DEMO_HUB_BASE_DATE', '2026-12-07')
    monkeypatch.delenv('DEMO_HUB_TOKEN', raising=False)
    path = Path(__file__).resolve().parents[3] / 'examples/demo-hub-mcp/server.py'
    spec = importlib.util.spec_from_file_location('wenyuan_demo_hub', path)
    hub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hub)
    yield hub
    hub.DB.close()


def test_demo_hub_protocol_and_read_only_tools(demo_hub):
    async def run():
        endpoint = demo_hub.app.app
        transport = httpx2.ASGITransport(app=demo_hub.app)
        async with endpoint.router.lifespan_context(endpoint), httpx2.AsyncClient(transport=transport) as client:
            async with streamable_http_client('http://test/mcp', http_client=client) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    calls = [
                        ('pur_list_reorders', {'keyword': 'SOFA-M3'}),
                        ('wms_get_stock_turnover', {'sku': 'SOFA-M3-GRY'}),
                        ('scm_get_replenish_params', {'sku': 'SOFA-M3-GRY'}),
                        ('fac_get_quotes', {'reorder_id': 'RO-2605'}),
                        ('fin_get_reorder_accounting', {'reorder_id': 'RO-2601'}),
                        ('fin_get_fx_rate', {'from_currency': 'USD', 'to_currency': 'CNY'}),
                        ('pur_get_contract_batches', {'sku': 'SOFA-M3-BEI'}),
                        ('pur_get_contract_batches', {'sku': 'UNKNOWN'}),
                    ]
                    assert {tool.name for tool in tools} == {name for name, _ in calls}
                    fx = next(tool for tool in tools if tool.name == 'fin_get_fx_rate')
                    assert 'from_currency 取 fin_get_reorder_accounting' in fx.description
                    assert 'to_currency 取 fac_get_quotes' in fx.description
                    assert 'USD→CNY' in fx.description
                    for tool in tools:
                        assert tool.title and tool.description
                        annotations = tool.annotations.model_dump(by_alias=True)
                        assert annotations['readOnlyHint'] is True
                        assert annotations['destructiveHint'] is False
                        assert annotations['idempotentHint'] is True
                        assert annotations['openWorldHint'] is False
                    rows = []
                    for name, args in calls:
                        result = await session.call_tool(name, args)
                        assert not result.is_error
                        payload = result.structured_content
                        assert payload['as_of'] == '2026-12-07T00:00:00+08:00'
                        assert payload['data_label'] == 'demo'
                        assert payload['truncated'] is False
                        rows.append(payload['records'])
                    reorders, stock, plan, quotes, accounting, rates, batches, unknown_batches = rows
                    assert [row['record_id'] for row in reorders] == ['RO-2601', 'RO-2602', 'RO-2606']
                    assert reorders[1]['suggested_quantity'] is None
                    assert reorders[2]['state_label'] == '翻单成功'
                    assert stock[0]['avg_sale_7d'] == '12.4'
                    assert plan[0]['target_coverage_days'] == 90
                    assert quotes == []
                    assert [row['record_id'] for row in accounting] == ['RO-2601:Amazon', 'RO-2601:Wayfair']
                    assert rates[0]['fx_rate'] == '7.20'
                    for records in (batches, unknown_batches):
                        assert len(records) == 1
                        assert records[0]['batch_numbers'] == []
                        assert records[0]['contract_count'] == 0

    asyncio.run(run())


def test_demo_hub_requires_bearer_when_configured(demo_hub, monkeypatch):
    monkeypatch.setenv('DEMO_HUB_TOKEN', 'isolated-test-token')

    async def run():
        transport = httpx2.ASGITransport(app=demo_hub.app)
        async with httpx2.AsyncClient(transport=transport) as client:
            assert (await client.post('http://test/mcp')).status_code == 401

    asyncio.run(run())
