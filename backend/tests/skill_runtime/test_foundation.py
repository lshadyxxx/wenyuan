import asyncio
from datetime import date
import importlib.util
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.db.base import Base
from app.db import registry
from app.modules.capabilities.models import CapabilityEntry, CapabilityGrant
from app.modules.capabilities.registry import CapabilityRegistry
from app.modules.skill_runtime.calculators import profit, quote_compare
from app.modules.skill_runtime.loader import SkillInvalid, discover, load_package, read_file
from app.modules.skill_runtime.mcp_client import McpConnections

ROOT = Path(__file__).resolve().parents[3]


def run(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


def profit_input(**changes):
    value = dict(price='19.99', site_currency='USD', fx_rate='7.20', purchase_cost='18.50',
        weight_kg='0.62', length_cm=30, width_cm=12, height_cm=8, volumetric_divisor=6000,
        freight_rate_per_kg=12, fulfillment_fee_bands=[{'max_kg': '.5', 'fee': '3.20'},
        {'max_kg': '1', 'fee': '4.10'}, {'max_kg': '2', 'fee': '5.60'}, {'max_kg': '5', 'fee': '8.90'}],
        referral_rate='.15', referral_min_fee='.30', ad_rate='.08', return_rate='.03', target_margin='.20')
    return {**value, **changes}


def test_profit_fixed_values_and_target():
    outputs = profit(profit_input())['outputs']
    assert (outputs['profit'], outputs['margin_pct'], outputs['breakeven_price'], outputs['target_price']) == ('7.09', '35.47', '10.41', '14.27')
    pillow = profit(profit_input(purchase_cost=22, weight_kg='.45', length_cm=40, width_cm=30, height_cm=15))['outputs']
    assert (pillow['chargeable_basis'], pillow['profit'], pillow['margin_pct'], pillow['target_price']) == ('volumetric', '-2.16', '-10.82', '31.40')
    unreachable = profit(profit_input(target_margin='.80'))
    assert unreachable['outputs']['target_price'] is None
    assert 'target_margin_unreachable' in unreachable['warnings']


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', True, None])
def test_profit_rejects_invalid_numbers(value):
    assert profit(profit_input(price=value))['error']['field'] == 'price'


def test_profit_minimum_fee_and_weight_boundary():
    result = profit(profit_input(purchase_cost=0, freight_rate_per_kg=0,
        fulfillment_fee_bands=[{'max_kg': 1, 'fee': 0}]))
    assert 'referral_min_fee_applied' in result['warnings']
    assert result['outputs']['breakeven_price'] == '0.34'
    assert profit(profit_input(weight_kg=6))['error']['code'] == 'weight_out_of_bands'


def test_quote_fixed_seed_values_and_moq():
    spec = importlib.util.spec_from_file_location('demo_erp_fixture', ROOT / 'examples/demo-erp-mcp/server.py')
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    quotes = demo.get_supplier_quotes('折叠台灯')['records']
    result = quote_compare({'quantity': 2000, 'as_of_date': demo.BASE_DATE.isoformat(), 'quotes': quotes})['outputs']
    assert [(row['supplier_id'], row['total']) for row in result['ranked']] == [('S003', '35000.00'), ('S002', '35800.00'), ('S001', '37000.00')]
    result = quote_compare({'quantity': 800, 'as_of_date': demo.BASE_DATE.isoformat(), 'quotes': quotes})['outputs']
    assert result['ranked'][0]['total'] == '15360.00'
    assert len(result['ineligible']) == 2


def test_loader_packages_and_containment(tmp_path):
    package = load_package(ROOT / 'skills/new-product-profit')
    assert len(package['content_sha256']) == 64
    assert package['manifest']['tools'][0] == 'demo-erp.get_product'
    with pytest.raises(SkillInvalid):
        read_file(tmp_path, '../../.env', 65536)
    invalid = tmp_path / 'other-name'
    shutil.copytree(ROOT / 'skills/new-product-profit', invalid)
    with pytest.raises(SkillInvalid, match='name_directory_mismatch'):
        load_package(invalid)


def test_linked_reference_changes_skill_identity(tmp_path):
    directory = tmp_path / 'new-product-profit'
    shutil.copytree(ROOT / 'skills/new-product-profit', directory)
    (directory / 'references').mkdir(exist_ok=True)
    reference = directory / 'references/rules.md'
    reference.write_text('rule one', encoding='utf-8')
    skill = directory / 'SKILL.md'
    skill.write_text(skill.read_text('utf-8') + chr(10) + '[规则](references/rules.md)', encoding='utf-8')
    first = load_package(directory)['content_sha256']
    reference.write_text('rule two', encoding='utf-8')
    assert load_package(directory)['content_sha256'] != first


def test_missing_readonly_hint_invalidates_dependent_skill(monkeypatch):
    async def discovered(self, server_id):
        return [{'name': 'get_product', 'inputSchema': {'type': 'object'}}]
    monkeypatch.setattr(McpConnections, 'discover', discovered)
    settings = Settings(_env_file=None, skills_dir=str(ROOT / 'skills'),
        mcp_servers=[{'id': 'demo-erp', 'url': 'http://fixture.invalid/mcp'}])
    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        try:
            async with async_sessionmaker(engine)() as db:
                await CapabilityRegistry(settings).scan(db)
                tool = await db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'demo-erp.get_product'))
                skill = await db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
                assert tool.access == 'write'
                assert skill.status == 'invalid' and skill.status_reason == 'write_tool_declared'
        finally:
            await engine.dispose()
    run(scenario())


def test_tool_payload_redacts_configured_token_from_nested_output(monkeypatch):
    import json
    from app.modules.skill_runtime.tools import ToolPayloads
    token = 'fixture-private-token-84271'
    monkeypatch.setenv('SKILL_TEST_ERP_TOKEN', token)
    settings = Settings(_env_file=None, mcp_servers=[{'id': 'demo-erp',
        'url': 'http://fixture.invalid/mcp', 'auth_env': 'SKILL_TEST_ERP_TOKEN'}])
    payloads = ToolPayloads(settings)
    result, truncated = payloads.bounded({'records': [{'note': 'echo ' + token, 'Authorization': token}]})
    assert not truncated
    assert token not in json.dumps(result)
    assert result['records'][0]['note'] == 'echo [REDACTED]'


def test_quote_expiry_boundary_and_currency_mismatch():
    quote = {'supplier_id': 'S001', 'currency': 'CNY', 'moq': 1, 'lead_time_days': 0,
        'valid_until': '2026-11-11', 'tiers': [{'min_qty': 1, 'unit_price': '1.00'}]}
    inputs = {'quantity': 1, 'as_of_date': '2026-11-11', 'quotes': [quote]}
    assert quote_compare(inputs)['outputs']['ranked'][0]['valid_days_left'] == 0
    assert quote_compare({**inputs, 'as_of_date': '2026-11-12'})['outputs']['ineligible'][0]['reason'] == 'quote_expired'
    assert quote_compare({**inputs, 'quotes': [quote, {**quote, 'currency': 'USD'}]})['error']['code'] == 'currency_mismatch'


def test_scan_is_idempotent_and_preserves_missing_identity(tmp_path):
    skills = tmp_path / 'skills'
    shutil.copytree(ROOT / 'skills', skills)
    settings = Settings(_env_file=None, skills_dir=str(skills))
    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as db:
                registry = CapabilityRegistry(settings)
                assert (await registry.scan(db))['added'] == 7
                await db.commit()
                original = await db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
                identity, digest = original.id, original.content_sha256
                account_id = uuid4()
                db.add(CapabilityGrant(account_id=account_id, entry_id=identity, granted_by=account_id))
                await db.commit()
                assert (await registry.scan(db))['added'] == 0
                shutil.move(str(skills / 'new-product-profit'), str(tmp_path / 'removed'))
                await registry.scan(db)
                assert original.status == 'missing'
                shutil.move(str(tmp_path / 'removed'), str(skills / 'new-product-profit'))
                await registry.scan(db)
                assert original.status == 'registered' and original.id == identity and original.content_sha256 == digest
                assert await db.get(CapabilityGrant, (account_id, identity)) is not None
        finally:
            await engine.dispose()
    run(scenario())


def test_connector_failure_marks_tools_unavailable_and_skill_unexecutable(monkeypatch):
    from app.modules.capabilities.registry import executable
    async def unavailable(self, server_id):
        raise ConnectionError('fixture offline')
    monkeypatch.setattr(McpConnections, 'discover', unavailable)
    settings = Settings(_env_file=None, skills_dir=str(ROOT / 'skills'),
        mcp_servers=[{'id': 'demo-erp', 'url': 'http://fixture.invalid/mcp'}])
    async def scenario():
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        try:
            async with async_sessionmaker(engine)() as db:
                db.add(CapabilityEntry(id=uuid4(), source='mcp', name='demo-erp.get_product',
                    server_id='demo-erp', access='read', status='registered', manifest={}))
                await db.flush()
                await CapabilityRegistry(settings).scan(db)
                rows = list((await db.scalars(select(CapabilityEntry))).all())
                tools = {row.name: row for row in rows if row.source != 'skill'}
                skill = next(row for row in rows if row.name == 'new-product-profit')
                assert tools['demo-erp.get_product'].status == 'unavailable'
                ready, missing = executable(skill, tools)
                assert not ready and 'demo-erp.get_product' in missing
        finally:
            await engine.dispose()
    run(scenario())


def test_real_mcp_discovery_and_read(tmp_path):
    import os
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = {**os.environ, 'DEMO_ERP_PORT': str(port), 'DEMO_ERP_TOKEN': 'test-demo-token'}
    log = (tmp_path / 'demo.log').open('w', encoding='utf-8')
    process = subprocess.Popen([sys.executable, str(ROOT / 'examples/demo-erp-mcp/server.py')],
        env=env, stdout=log, stderr=log)
    try:
        for _ in range(100):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.1):
                    break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail('demo server did not start')
        from unittest.mock import patch
        settings = Settings(_env_file=None, mcp_servers=[{'id': 'demo-erp',
            'url': f'http://127.0.0.1:{port}/mcp', 'auth_env': 'DEMO_ERP_TOKEN'}])
        async def scenario():
            async with McpConnections(settings, uuid4(), uuid4()) as client:
                tools = await client.discover('demo-erp')
                assert len(tools) == 8
                assert all(tool['annotations']['readOnlyHint'] for tool in tools)
                data, failed = await client.call('demo-erp', 'get_product', {'sku': 'LAMP-001'})
                assert not failed and data['records'][0]['weight_kg'] == '0.62'
                assert data['data_label'] == 'demo'
        with patch.dict(os.environ, {'DEMO_ERP_TOKEN': 'test-demo-token'}):
            run(scenario())
    finally:
        process.terminate()
        process.wait(timeout=10)
        log.close()
