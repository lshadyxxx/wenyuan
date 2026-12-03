"""Public Chat counting/QA admission contracts; provider doubles only."""
import asyncio
import pytest
from langchain_core.messages import SystemMessage, HumanMessage
from app.core.config import Settings
from app.core.qa_errors import QAFailure
from app.integrations.models.chat import Models
from app.integrations.models.chat_budget import inspect_budget, require_budget
from support.chat_counting import CountedProvider


def settings(**changes):
    return Settings(_env_file=None, chat_model_base_url='https://chat.invalid/v1',
        chat_model_name='controlled', chat_model_api_key='secret-not-in-report', **changes)


def test_unverified_chat_counter_blocks_new_call_without_sending_prompt():
    async def scenario():
        model = Models(settings())
        try:
            report = await inspect_budget(model, model.settings, [
                SystemMessage(content='只按资料'), HumanMessage(content='ACOS 是什么？')], purpose='answer')
            with pytest.raises(QAFailure) as error:
                require_budget(report)
            assert error.value.code == 'chat_token_count_unverified'
            assert report['method'] == 'utf8_bytes_guard_not_exact'
            assert report['exact'] is False and report['status'] == 'blocked'
            assert report['count'] > 0 and len(report['model_fingerprint']) == 64
            assert 'secret-not-in-report' not in str(report)
        finally:
            await model.close()
    asyncio.run(scenario())


def test_bounded_admission_uses_byte_upper_bound_without_claiming_exact():
    class NoCounter:
        async def invoke(self, messages, **kwargs):
            pytest.fail('budget inspection must not send a model request')
    config = settings(qa_chat_budget_admission='bounded')
    report = asyncio.run(inspect_budget(NoCounter(), config,
        [{'role': 'user', 'content': '短问题'}], purpose='answer'))
    assert require_budget(report)['status'] == 'ready'
    assert report['exact'] is False and report['admission'] == 'bounded_safe'
    assert report['method'] == 'utf8_bytes_guard_not_exact'
    assert report['count'] > len('短问题') and report['reason'] is None


def test_bounded_admission_still_rejects_overflow_before_generation():
    class NoCounter:
        pass
    config = settings(qa_chat_budget_admission='bounded', qa_model_context_tokens=4096,
        qa_evidence_max_tokens=64, qa_output_max_tokens=1024, qa_safety_tokens=512)
    report = asyncio.run(inspect_budget(NoCounter(), config,
        [{'role': 'user', 'content': '超' * 1000}], purpose='answer'))
    with pytest.raises(QAFailure) as error:
        require_budget(report)
    assert error.value.code == 'chat_context_budget_exceeded'
    assert report['status'] == 'exceeded' and report['admission'] == 'bounded_safe'


def test_verified_complete_input_is_admitted_at_inclusive_context_boundary():
    config = settings(qa_model_context_tokens=4096, qa_evidence_max_tokens=64,
        qa_output_max_tokens=1024, qa_safety_tokens=512)
    provider = CountedProvider(config, 2560)
    messages = [SystemMessage(content='提示'), HumanMessage(content='正文和来源定位')]
    report = asyncio.run(inspect_budget(provider, config, messages, purpose='answer'))
    assert require_budget(report)['status'] == 'ready'
    assert report['count'] == 2560 and report['total_reserved'] == 4096
    assert report['output_reserved'] == 1024 and report['safety_reserved'] == 512
    assert provider.inputs == [[{'role': 'system', 'content': '提示'},
        {'role': 'user', 'content': '正文和来源定位'}]]


def test_output_and_safety_reserves_block_overflow_before_generation():
    config = settings(qa_model_context_tokens=4096, qa_evidence_max_tokens=64,
        qa_output_max_tokens=1024, qa_safety_tokens=512)
    report = asyncio.run(inspect_budget(CountedProvider(config, 2561), config,
        [{'role': 'user', 'content': '短问题'}], purpose='answer'))
    with pytest.raises(QAFailure) as error:
        require_budget(report)
    assert error.value.code == 'chat_context_budget_exceeded'
    assert report['status'] == 'exceeded' and report['total_reserved'] == 4097


def test_counter_for_another_model_cannot_grant_exact_admission():
    config = settings()
    other = config.model_copy(update={'chat_model_name': 'different-model'})
    report = asyncio.run(inspect_budget(CountedProvider(other), config,
        [{'role': 'user', 'content': '问题'}], purpose='answer'))
    with pytest.raises(QAFailure) as error:
        require_budget(report)
    assert error.value.code == 'chat_token_count_unverified'
    assert report['status'] == 'blocked'


def test_planning_repair_counts_its_own_final_input_and_records_both_budgets():
    import json
    from app.modules.qa.planning import plan_request
    from qa_routing.planning_fixtures import facts, concept
    class Repair(CountedProvider):
        async def invoke(self, messages, *, max_output_tokens=None):
            assert max_output_tokens == 4096
            self.reserves.append(max_output_tokens)
            return json.dumps({'version': 1, 'tasks': []} if len(self.reserves) == 1 else concept())
    provider = Repair(settings())
    provider.reserves = []
    plan = asyncio.run(plan_request(facts('ACOS 是什么？'), provider))
    assert len(provider.inputs) == 2 and len(plan.calls) == 2
    assert len(provider.inputs[1]) == len(provider.inputs[0]) + 1
    for call, counted in zip(plan.calls, provider.inputs):
        assert call.budget['status'] == 'ready' and call.budget['output_reserved'] == 4096
        assert call.input_messages == counted and call.count_method == 'provider_exact'
        assert call.model_dump().get('budget') == call.budget
        assert 'schema' in json.loads(counted[1]['content'])


def test_planner_does_not_retry_when_exact_counting_is_unavailable():
    from app.modules.qa.planning import plan_request, PlanningFailure
    from qa_routing.planning_fixtures import facts
    class Unverified:
        async def invoke(self, messages, **kwargs):
            pytest.fail('unverified budget must not send a planning request')
    with pytest.raises(PlanningFailure) as error:
        asyncio.run(plan_request(facts('ACOS 是什么？'), Unverified(), settings=settings()))
    assert error.value.code == 'chat_token_count_unverified'
    assert len(error.value.calls) == 1
    assert error.value.calls[0].budget['status'] == 'blocked'
    assert '准确 Token 计数尚未核验' in error.value.message


def test_rewrite_checks_full_history_prompt_and_uses_its_output_limit():
    from app.modules.qa.query import rewrite_query
    class Rewrite(CountedProvider):
        async def invoke(self, messages, *, max_output_tokens=None):
            assert max_output_tokens == 1024
            return type('Response', (), {'content': '德国站退货规则'})()
    provider = Rewrite(settings())
    diagnostics = {}
    result = asyncio.run(rewrite_query(provider, '那退货呢？', [('德国站', '已选德国站')],
        settings=provider.settings, diagnostics=diagnostics))
    assert result == '德国站退货规则'
    assert '德国站' in provider.inputs[0][1]['content']
    assert '那退货呢？' in provider.inputs[0][1]['content']
    assert diagnostics['rewrite_budget']['status'] == 'ready'


def test_rewrite_unverified_counter_is_a_budget_failure_not_silent_fallback():
    from app.modules.qa.query import rewrite_query
    class Unverified:
        async def invoke(self, messages, **kwargs):
            pytest.fail('budget failure must not send rewrite input')
    with pytest.raises(QAFailure) as error:
        asyncio.run(rewrite_query(Unverified(), '退货呢？', [('德国站', '好的')], settings=settings()))
    assert error.value.code == 'chat_token_count_unverified'


def test_new_output_limits_change_foundation_identity_but_preserve_legacy_identity():
    from app.modules.qa.planning_context import base_config_hash
    from app.modules.qa.service import config_hash
    config = settings()
    legacy, foundation = config_hash(config, 'plain'), base_config_hash(config)
    config.qa_planning_output_max_tokens += 1
    config.qa_rewrite_output_max_tokens += 1
    assert base_config_hash(config) != foundation
    assert config_hash(config, 'plain') == legacy


def test_review_protocol_changes_foundation_identity_without_changing_retrieval_mode():
    from app.modules.qa.planning_context import base_config_hash
    from app.modules.qa.service import config_hash
    config = settings()
    before, legacy = base_config_hash(config), config_hash(config, 'plain')
    config.qa_review_protocol = 'compact'
    assert base_config_hash(config) != before
    assert config_hash(config, 'plain') == legacy
    assert not config.retrieval_agent_enabled


@pytest.mark.parametrize('bad', ['wrong_hash', 'boolean_count', 'missing_proof', 'negative', 'not_exact', 'unavailable'])
def test_invalid_or_unavailable_counter_cannot_admit_input(bad):
    class Invalid(CountedProvider):
        async def count_input(self, messages):
            result = await super().count_input(messages)
            if bad == 'wrong_hash': result['input_hash'] = 'b' * 64
            if bad == 'boolean_count': result['count'] = True
            if bad == 'missing_proof': result.pop('verification')
            if bad == 'negative': result['count'] = -1
            if bad == 'not_exact': result['exact'] = False
            if bad == 'unavailable': raise RuntimeError('secret-not-in-report')
            return result
    config = settings()
    report = asyncio.run(inspect_budget(Invalid(config), config,
        [{'role': 'user', 'content': '问题'}], purpose='answer'))
    with pytest.raises(QAFailure) as error:
        require_budget(report)
    assert error.value.code == 'chat_token_count_unverified'
    assert 'secret-not-in-report' not in str(report)


def test_counter_cancellation_is_not_misreported_as_unverified():
    class Cancelled:
        async def count_input(self, messages):
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(inspect_budget(Cancelled(), settings(),
            [{'role': 'user', 'content': '问题'}], purpose='answer'))


def test_chat_adapter_sends_the_reserved_output_limit_to_actual_http_boundary(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'controlled', 'object': 'chat.completion',
            'created': 1, 'model': 'controlled', 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': '完成'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    async def scenario():
        model = Models(settings())
        try:
            await model.invoke([HumanMessage(content='规划')], max_output_tokens=4096)
            await model.invoke([HumanMessage(content='旧调用')])
        finally:
            await model.close()
    asyncio.run(scenario())
    assert [r.get('max_completion_tokens', r.get('max_tokens')) for r in requests] == [4096, 2048]
    assert requests[0]['messages'] == [{'role': 'user', 'content': '规划'}]


def test_repair_input_overflow_stops_before_a_second_provider_call():
    from app.modules.qa.planning import plan_request, PlanningFailure
    from qa_routing.planning_fixtures import facts
    class Overflow(CountedProvider):
        async def count_input(self, messages):
            self.count = 100 if not self.inputs else self.settings.qa_model_context_tokens
            return await super().count_input(messages)
        async def invoke(self, messages, **kwargs):
            self.called += 1
            return '{"version":1,"tasks":[]}'
    model = Overflow(settings())
    model.called = 0
    with pytest.raises(PlanningFailure) as error:
        asyncio.run(plan_request(facts('ACOS 是什么？'), model))
    assert error.value.code == 'chat_context_budget_exceeded' and model.called == 1
    assert [call.budget['status'] for call in error.value.calls] == ['ready', 'exceeded']
    assert error.value.calls[1].budget['purpose'] == 'repair'


def test_chat_stream_adapter_sends_explicit_frozen_output_limit(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        chunk = {'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 1,
            'model': 'controlled', 'choices': [{'index': 0, 'delta': {'content': '完成'},
                'finish_reason': None}]}
        body = 'data: ' + json.dumps(chunk) + chr(10) * 2 + 'data: [DONE]' + chr(10) * 2
        return httpx.Response(200, content=body.encode(), headers={'content-type': 'text/event-stream'})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    async def scenario():
        model = Models(settings())
        try:
            return [part async for part in model.stream([HumanMessage(content='回答')], max_output_tokens=1536)]
        finally:
            await model.close()
    assert asyncio.run(scenario()) == ['完成']
    assert requests[0].get('max_completion_tokens', requests[0].get('max_tokens')) == 1536


def test_deepseek_structured_invoke_disables_thinking_but_stream_keeps_default(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        body = json.loads(request.content)
        requests.append(body)
        if body.get('stream'):
            chunk = {'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 1,
                'model': 'deepseek-flash', 'choices': [{'index': 0,
                    'delta': {'content': '完成'}, 'finish_reason': None}]}
            text = 'data: ' + json.dumps(chunk) + chr(10) * 2 + 'data: [DONE]' + chr(10) * 2
            return httpx.Response(200, content=text.encode(), headers={'content-type': 'text/event-stream'})
        return httpx.Response(200, json={'id': 'controlled', 'object': 'chat.completion',
            'created': 1, 'model': 'deepseek-flash', 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': '{"ok":true}'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    config = Settings(_env_file=None, chat_model_base_url='https://api.deepseek.com',
        chat_model_name='deepseek-flash', chat_model_api_key='secret-not-in-report')
    async def scenario():
        model = Models(config)
        try:
            await model.invoke([HumanMessage(content='规划')], max_output_tokens=2048)
            async for _ in model.stream([HumanMessage(content='回答')]):
                pass
        finally:
            await model.close()
    asyncio.run(scenario())
    assert requests[0]['thinking'] == {'type': 'disabled'}
    assert 'thinking' not in requests[1]
    assert requests[0]['max_tokens'] == 2048


def test_deepseek_invoke_uses_provider_supported_output_limit(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'controlled', 'object': 'chat.completion',
            'created': 1, 'model': 'deepseek-flash', 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': '完成'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    config = Settings(_env_file=None, chat_model_base_url='https://api.deepseek.com',
        chat_model_name='deepseek-flash', chat_model_api_key='secret-not-in-report')
    async def scenario():
        model = Models(config)
        try:
            explicit = await model.invoke([HumanMessage(content='规划')], max_output_tokens=4096)
            default = await model.invoke([HumanMessage(content='旧调用')])
            return [explicit.content, default.content]
        finally:
            await model.close()
    assert asyncio.run(scenario()) == ['完成', '完成']
    assert [r.get('max_tokens') for r in requests] == [4096, 2048]
    assert all('max_completion_tokens' not in r for r in requests)
    assert requests[0]['messages'] == [{'role': 'user', 'content': '规划'}]


def test_deepseek_stream_uses_provider_supported_output_limit(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        chunk = {'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 1,
            'model': 'deepseek-flash', 'choices': [{'index': 0, 'delta': {'content': '完成'},
                'finish_reason': None}]}
        body = 'data: ' + json.dumps(chunk) + chr(10) * 2 + 'data: [DONE]' + chr(10) * 2
        return httpx.Response(200, content=body.encode(), headers={'content-type': 'text/event-stream'})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    config = Settings(_env_file=None, chat_model_base_url='https://api.deepseek.com/v1',
        chat_model_name='deepseek-flash', chat_model_api_key='secret-not-in-report')
    async def scenario():
        model = Models(config)
        try:
            explicit = [part async for part in model.stream([HumanMessage(content='回答')], max_output_tokens=1536)]
            default = [part async for part in model.stream([HumanMessage(content='旧调用')])]
            return [explicit, default]
        finally:
            await model.close()
    assert asyncio.run(scenario()) == [['完成'], ['完成']]
    assert [r.get('max_tokens') for r in requests] == [1536, 2048]
    assert all('max_completion_tokens' not in r for r in requests)


def test_other_openai_compatible_endpoint_keeps_openai_limit_serialization(monkeypatch):
    import httpx
    import json
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'controlled', 'object': 'chat.completion',
            'created': 1, 'model': 'controlled', 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': '完成'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    config = Settings(_env_file=None, chat_model_base_url='https://api.deepseek.com.example.invalid/v1',
        chat_model_name='deepseek-flash', chat_model_api_key='secret-not-in-report')
    async def scenario():
        model = Models(config)
        try:
            return (await model.invoke([HumanMessage(content='回答')], max_output_tokens=1536)).content
        finally:
            await model.close()
    assert asyncio.run(scenario()) == '完成'
    assert requests[0].get('max_completion_tokens') == 1536
    assert 'max_tokens' not in requests[0]
