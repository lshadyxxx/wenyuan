"""Skill tool calls write one tool span each, retries included in the same span."""
import asyncio
import json
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.capabilities.models import CapabilityEntry
from app.modules.conversations.models import Message
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.skill_runtime.models import SkillTask
from app.modules.telemetry.capture import sha256_json
from app.modules.telemetry.models import TraceSpan
from support.indexing import world  # noqa: F401
from support.qa import FakeModels, execute, ready
from support.telemetry import Traced

SCHEMA = {'type': 'object', 'properties': {'sku': {'type': 'string'}}}
RECORDS = {'records': [{'record_id': 'LAMP-001', 'record_type': 'product', 'sku': 'LAMP-001'}],
    'data_label': 'demo', 'as_of': '2026-11-11T00:00:00+08:00'}


class OneTool(FakeModels):
    def __init__(self):
        super().__init__()
        self.tool_rounds = 0

    async def invoke(self, messages, **kwargs):
        data = json.loads(messages[-1].content)
        if data.get('purpose') == 'skill_intent':
            return '{"intent":"start"}'
        if 'schema' in data:
            return '{"sku":"LAMP-001","site":"demomart-us","price":19.99}'
        return 'LAMP-001 演示数据已整理。'

    async def invoke_tools(self, messages, tools, **kwargs):
        self.tool_rounds += 1
        if self.tool_rounds == 1:
            return AIMessage(content='', tool_calls=[dict(name='demo_erp__get_product',
                args={'sku': 'LAMP-001'}, id='p1', type='tool_call')])
        return AIMessage(content='Collected.')


def skill_run(world, tmp_path, monkeypatch, remote):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_compaction_enabled = False
    with Session(world[2]) as db, db.begin():
        skill = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
        skill_id = str(skill.id)
        for name in skill.manifest['tools']:
            db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id='demo-erp',
                access='read', status='registered', manifest={'inputSchema': SCHEMA}))
    monkeypatch.setattr(McpConnections, 'call', remote)
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='核算 LAMP-001，19.99 美元美国站', knowledge_base_ids=[], skill_id=skill_id))
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, Traced(OneTool()), search), loop_factory=asyncio.SelectorEventLoop)
    with Session(world[2]) as db:
        steps = db.get(Message, UUID(rid)).turn_context['skill_trace']['steps']
        task = db.scalar(select(SkillTask).where(SkillTask.session_id == UUID(sid)))
        tools = db.scalars(select(TraceSpan).where(TraceSpan.trace_id == UUID(rid),
            TraceSpan.kind == 'tool')).all()
    return rid, steps, task, tools


def check_common(rid, steps, task, tools):
    [step] = steps
    [span] = tools
    assert (span.operation, span.purpose, span.tool_name) == ('execute_tool', 'skill_act', step['tool'])
    assert (span.trace_id, span.task_id) == (UUID(rid), task.id)
    assert span.duration_ms == step['elapsed_ms']
    assert span.response_sha256 == step['result_sha256']
    assert span.tool_schema_sha256 == sha256_json(SCHEMA)
    assert span.input_tokens is None and span.method is None
    return step, span


def test_successful_tool_call(world, tmp_path, monkeypatch):
    async def remote(self, server_id, name, args, **kwargs):
        return RECORDS, False
    step, span = check_common(*skill_run(world, tmp_path, monkeypatch, remote))
    assert (step['status'], step['attempts']) == ('ran', 1)
    assert (span.status, span.error_code) == ('ok', None)


def test_retry_then_success_is_one_span(world, tmp_path, monkeypatch):
    calls = []

    async def remote(self, server_id, name, args, **kwargs):
        calls.append(name)
        if len(calls) == 1:
            raise TimeoutError()
        return RECORDS, False
    step, span = check_common(*skill_run(world, tmp_path, monkeypatch, remote))
    assert len(calls) == 2 and (step['status'], step['attempts']) == ('ran', 2)
    assert (span.status, span.error_code) == ('ok', None)
    assert span.duration_ms >= 250  # includes the first retry delay


def test_final_failure_records_error(world, tmp_path, monkeypatch):
    async def remote(self, server_id, name, args, **kwargs):
        raise TimeoutError()
    step, span = check_common(*skill_run(world, tmp_path, monkeypatch, remote))
    assert step['status'] != 'ran' and step['attempts'] == 3
    assert span.status == 'error' and span.error_code == 'tool_timeout'
