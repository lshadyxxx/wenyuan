import asyncio
import json
import math
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.core.config import Settings
from app.integrations.models import chat_budget, deepseek_count
from app.integrations.models.chat import Models
from app.modules.qa import retrieval
from app.modules.qa.executor import Execution
from app.modules.qa.planning_contracts import PlanningCall


ENDPOINT = 'https://api.deepseek.com'
REPLAY = Path(__file__).resolve().parents[3] / 'docs/validation/qa-routing/p2-provider-count/authority/official-binding-replay.json'
CASES = [case for case in json.loads(REPLAY.read_bytes())['cases'] if case.get('official_binding_count') is not None]


def settings(**overrides):
    return Settings(_env_file=None, **{**dict(qa_chat_budget_admission='tokenizer',
        chat_model_base_url=ENDPOINT, chat_model_name='deepseek-flash', chat_model_api_key='test-key'), **overrides})


@pytest.fixture(autouse=True)
def fresh_gate(monkeypatch):
    monkeypatch.setattr(chat_budget, 'tokenizer_drift', chat_budget.TokenizerDrift())


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['label'])
def test_production_counts_match_authoritative_replay(case):
    report = deepseek_count.count_request({**case['local_payload'], 'model': 'deepseek-flash'}, ENDPOINT)
    assert (report['status'], report['method'], report['exact']) == (
        'supported', 'deepseek_v41_local_tokenizer', False)
    assert report['count'] == case['official_binding_count']
    assert report['rendered_prompt_sha256'] == case['rendered_prompt_sha256']
    assert report['token_ids_sha256'] == case['token_ids_sha256']


@pytest.mark.parametrize('corrupt', [False, True])
def test_bundled_asset_is_read_once_including_checksum_failure(monkeypatch, corrupt):
    original = Path.read_bytes
    reads = []

    def read(path):
        if path == deepseek_count.TOKENIZER_PATH:
            reads.append(path)
            if corrupt:
                return b'changed'
        return original(path)

    async def exercise():
        model = Models(settings())
        try:
            reports = await asyncio.gather(*(chat_budget.inspect_budget(model, model.settings,
                [HumanMessage(content='Hello!')], purpose='plan') for _ in range(2)))
            for report in reports:
                if corrupt:
                    assert report['admission'] == 'bounded_safe'
                    assert report['tokenizer_fallback_reason'] == 'tokenizer_checksum_mismatch'
                else:
                    assert report['admission'] == 'tokenizer_margin'
        finally:
            await model.close()

    deepseek_count._cached_tokenizer.cache_clear()
    monkeypatch.setattr(Path, 'read_bytes', read)
    try:
        asyncio.run(exercise())
        assert len(reads) == 1
    finally:
        deepseek_count._cached_tokenizer.cache_clear()


@pytest.mark.parametrize(('overrides', 'message', 'reason'), [
    ({'chat_model_base_url': 'https://example.invalid/v1'}, HumanMessage(content='测试'), 'unsupported_endpoint'),
    ({'chat_model_name': 'deepseek-pro'}, HumanMessage(content='测试'), 'unsupported_model'),
    ({}, HumanMessage(content='测试', name='unsupported'), 'unsupported_messages'),
    ({}, AIMessage(content='测试', additional_kwargs={'prefix': True}), 'unsupported_messages'),
])
def test_inspection_falls_back(overrides, message, reason):
    async def exercise():
        model = Models(settings(**overrides))
        try:
            report = await chat_budget.inspect_budget(model, model.settings, [message], purpose='plan')
            assert report['admission'] == 'bounded_safe'
            assert report['tokenizer_fallback_reason'] == reason
        finally:
            await model.close()

    asyncio.run(exercise())


def test_margin_and_context_boundaries():
    async def exercise():
        config = settings()
        model = Models(config)
        messages = [HumanMessage(content='库存和订单状态。' * 1000)]
        try:
            report = await chat_budget.inspect_budget(model, config, messages, purpose='answer', stream=True)
            assert report['admission'] == 'tokenizer_margin'
            assert report['count'] == math.ceil(report['tokenizer_count'] * 1.05) + 256
            config.qa_model_context_tokens = report['total_reserved']
            assert (await chat_budget.inspect_budget(model, config, messages, purpose='answer', stream=True))['status'] == 'ready'
            config.qa_chat_budget_admission = 'bounded'
            assert (await chat_budget.inspect_budget(model, config, messages, purpose='answer'))['status'] == 'exceeded'
            config.qa_chat_budget_admission = 'tokenizer'
            config.qa_model_context_tokens -= 1
            assert (await chat_budget.inspect_budget(model, config, messages, purpose='answer', stream=True))['status'] == 'exceeded'
        finally:
            await model.close()

    asyncio.run(exercise())


def install_mock(monkeypatch, handler):
    class MockClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', MockClient)


def completion(prompt_tokens=None):
    body = dict(id='unit', model='deepseek-flash', object='chat.completion', choices=[{
        'index': 0, 'message': {'role': 'assistant', 'content': 'OK'}, 'finish_reason': 'stop'}])
    if prompt_tokens is not None:
        body['usage'] = dict(prompt_tokens=prompt_tokens, completion_tokens=1, total_tokens=prompt_tokens+1)
    return httpx.Response(200, json=body)


def test_invoke_detects_five_percent_drift_and_counts_missing_usage_once(monkeypatch, caplog):
    sent = []

    def handler(request):
        payload = json.loads(request.content)
        sent.append(payload)
        count = deepseek_count.count_request(payload, ENDPOINT)['count']
        return completion(None if len(sent) == 1 else math.ceil(count * 1.05))

    install_mock(monkeypatch, handler)

    async def exercise():
        model = Models(settings())
        messages = [HumanMessage(content='私密占位的中文内容。' * 500)]
        try:
            expected = await chat_budget.inspect_budget(model, model.settings, messages, purpose='plan')
            await model.invoke(messages, max_output_tokens=expected['output_reserved'])
            gate = chat_budget.tokenizer_drift
            assert gate.status() == dict(disabled=False, missing_usage=1, recent=[])
            await model.invoke(messages, max_output_tokens=expected['output_reserved'])
            state = gate.status()
            assert state['disabled'] and state['missing_usage'] == 1
            assert state['recent'][0]['request_hash'] == expected['request_hash']
            assert state['recent'][0]['drift_ratio'] > 0.03
            report = await chat_budget.inspect_budget(model, model.settings, messages, purpose='plan')
            assert (report['admission'], report['tokenizer_fallback_reason']) == ('bounded_safe', 'tokenizer_drift_disabled')
        finally:
            await model.close()

    asyncio.run(exercise())
    assert sent[0]['thinking'] == {'type': 'disabled'}
    assert 'Tokenizer drift gate disabled' in caplog.text
    assert '私密占位' not in caplog.text


def test_gate_also_trips_when_margin_is_insufficient():
    config = settings(qa_tokenizer_drift_ratio=0.5)
    gate = chat_budget.tokenizer_drift
    gate.observe(config, dict(admission='tokenizer_margin', tokenizer_count=100,
        count=101, request_hash='hash'), 102)
    assert gate.status()['disabled']


def test_stream_reads_usage_only_chunk_and_keeps_default_thinking(monkeypatch):
    def handler(request):
        payload = json.loads(request.content)
        assert payload['stream_options'] == {'include_usage': True}
        assert 'thinking' not in payload
        count = deepseek_count.count_request(payload, ENDPOINT)['count']
        base = dict(id='unit', model='deepseek-flash', object='chat.completion.chunk')
        chunks = [dict(base, choices=[dict(index=0, delta={'role': 'assistant', 'content': 'OK'}, finish_reason='stop')]),
                  dict(base, choices=[], usage=dict(prompt_tokens=count, completion_tokens=1, total_tokens=count+1))]
        wire = ''.join('data: ' + json.dumps(chunk) + '\n\n' for chunk in chunks) + 'data: [DONE]\n\n'
        return httpx.Response(200, text=wire, headers={'Content-Type': 'text/event-stream'})

    install_mock(monkeypatch, handler)

    async def exercise():
        model = Models(settings())
        messages = [HumanMessage(content='你好')]
        try:
            budget = await chat_budget.inspect_budget(model, model.settings, messages, purpose='answer', stream=True)
            assert [part async for part in model.stream(messages)] == ['OK']
            state = chat_budget.tokenizer_drift.status()
            assert not state['disabled'] and state['missing_usage'] == 0
            assert state['recent'][0]['drift_ratio'] == 0
            assert state['recent'][0]['request_hash'] == budget['request_hash']
        finally:
            await model.close()

    asyncio.run(exercise())


def test_tool_history_uses_real_request_including_null_content_and_disabled_thinking(monkeypatch):
    sent = []

    def handler(request):
        payload = json.loads(request.content)
        sent.append(payload)
        report = deepseek_count.count_request(payload, ENDPOINT)
        return completion(report['count'])

    install_mock(monkeypatch, handler)

    async def exercise():
        model = Models(settings())
        tools = next(case['local_payload']['tools'] for case in CASES if case['label'] == 'new_tools')
        messages = [HumanMessage(content='查询订单'), AIMessage(content='', tool_calls=[
            {'name': 'lookup_order', 'args': {'order_id': 'TEST-001'}, 'id': '1'}]),
            ToolMessage(content='运输中', tool_call_id='1')]
        try:
            report = chat_budget.require_tool_budget(model.chat, model.settings, messages, tools, 64,
                options=model.structured_options)
            assert report['admission'] == 'tokenizer_margin'
            await model.invoke_tools(messages, tools, max_output_tokens=64)
            assert sent[0]['thinking'] == {'type': 'disabled'}
            assert sent[0]['messages'][1]['content'] is None
            assert chat_budget.tokenizer_drift.status()['recent'][0]['request_hash'] == report['request_hash']
        finally:
            await model.close()

    asyncio.run(exercise())


def test_planning_call_accepts_local_method():
    call = PlanningCall(purpose='plan', input_messages=[], input_hash='hash', config_fingerprints={},
        output=None, error=None, elapsed_ms=0, count_method=deepseek_count.LOCAL_METHOD)
    assert call.model_dump()['count_method'] == 'deepseek_v41_local_tokenizer'


def test_context_costs_switch_modes_and_fall_back_after_drift():
    config = settings(qa_evidence_max_tokens=8192, qa_model_context_tokens=16384)
    bounded = config.model_copy(update={'qa_chat_budget_admission': 'bounded'})
    text = '这一段包含库存与订单的详细交付信息。' * 60
    records = [dict(chunk_id=i, text=text, actual_text=text, document_name=f'订单{i}',
        knowledge_base_name='测试库') for i in range(8)]
    question = '交付状态如何？'
    history = [(text * 2, text * 2)] * 2
    window = [dict(question=q, answer=a) for q, a in history]

    def costs(settings):
        joint = retrieval.joint_budget(records, history, question, settings, mode='knowledge_base')
        retrieved = retrieval.budget(records, history, question, settings)
        context = type('Context', (), {'settings': settings,
            'memory_messages': lambda self: [{'content': text}]})()
        pressure = Execution._pressure(context, {'question': question}, window, '')
        memory = Execution.memory_reserve_cost(context)
        return len(joint[0]), len(retrieved[0]), pressure, memory

    tokens, byte_cost = costs(config), costs(bounded)
    assert tokens[0] > byte_cost[0] and tokens[1] > byte_cost[1]
    assert tokens[2] < byte_cost[2] and tokens[3] < byte_cost[3]
    chat_budget.tokenizer_drift.observe(config, dict(admission='tokenizer_margin', tokenizer_count=100,
        count=356, request_hash='hash'), 105)
    assert costs(config) == byte_cost
