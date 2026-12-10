"""Models records one span per chat call; fake LangChain model, no network."""
import asyncio
from uuid import uuid4

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.core.config import Settings
from app.core.qa_errors import QAFailure
from app.integrations.models.chat import Models
from app.modules.telemetry.context import TraceScope, bind_trace, span_purpose


class Sink:
    def __init__(self):
        self.spans = []

    async def write(self, span):
        self.spans.append(span)


class SyncSink:
    def __init__(self):
        self.spans = []

    def write(self, span):
        self.spans.append(span)


class FakeChat:
    max_tokens = 256

    def __init__(self, response=None, chunks=(), error=None, block=None):
        self.response, self.chunks, self.error, self.block = response, list(chunks), error, block
        self.options = []

    async def ainvoke(self, messages, **options):
        self.options.append(options)
        if self.block is not None:
            await self.block.wait()
        if self.error is not None:
            raise self.error
        return self.response

    def invoke(self, messages, **options):
        self.options.append(options)
        if self.error is not None:
            raise self.error
        return self.response

    def bind(self, **options):
        return self

    def _get_request_payload(self, messages, **options):
        return {'messages': [message.content for message in messages], **options}

    async def astream(self, messages, **options):
        self.options.append(options)
        for chunk in self.chunks:
            if isinstance(chunk, BaseException):
                raise chunk
            yield chunk


def settings(**overrides):
    return Settings(_env_file=None, **{**dict(chat_model_base_url='https://chat.example/v1',
        chat_model_name='unit-model', chat_model_api_key='test-key'), **overrides})


def reply(content='OK', prompt=11, completion=4):
    metadata = dict(model_name='unit-model-0901', finish_reason='stop')
    if prompt is not None:
        metadata['token_usage'] = dict(prompt_tokens=prompt, completion_tokens=completion,
            total_tokens=prompt + completion)
    return AIMessage(content=content, response_metadata=metadata)


def stream_chunks(prompt=20, completion=2):
    chunks = [AIMessageChunk(content='O'), AIMessageChunk(content='K',
        response_metadata=dict(finish_reason='stop', model_name='unit-model-0901'))]
    if prompt is not None:
        chunks.append(AIMessageChunk(content='', usage_metadata=dict(input_tokens=prompt,
            output_tokens=completion, total_tokens=prompt + completion)))
    return chunks


def models(chat, **overrides):
    model = Models(settings(**overrides))
    model.chat = chat
    return model


def scope(sink=None):
    return TraceScope(trace_id=uuid4(), account_id=uuid4(), sink=sink if sink is not None else Sink())


MESSAGES = [HumanMessage(content='问题')]


def run(coroutine):
    return asyncio.run(coroutine)


def test_invoke_records_tokens_model_and_hashes():
    async def scenario():
        model, trace = models(FakeChat(reply())), scope()
        try:
            with bind_trace(trace), span_purpose('plan'):
                assert (await model.invoke(MESSAGES)).content == 'OK'
        finally:
            await model.close()
        return trace
    trace = run(scenario())
    [span] = trace.sink.spans
    assert (span['kind'], span['operation'], span['method'], span['purpose'], span['status']) == (
        'chat', 'chat', 'invoke', 'plan', 'ok')
    assert (span['input_tokens'], span['output_tokens']) == (11, 4)
    assert (span['request_model'], span['response_model'], span['finish_reason']) == (
        'unit-model', 'unit-model-0901', 'stop')
    assert (span['trace_id'], span['account_id'], span['task_id']) == (trace.trace_id, trace.account_id, None)
    assert len(span['request_sha256']) == len(span['response_sha256']) == len(span['provider_config_sha256']) == 64
    assert span['tool_schema_sha256'] is None and span['dispatch_id'] is None
    assert span['background'] is False and span['duration_ms'] >= 0


def test_provider_config_hash_excludes_api_key():
    async def scenario(key):
        model, trace = models(FakeChat(reply()), chat_model_api_key=key), scope()
        try:
            with bind_trace(trace):
                await model.invoke(MESSAGES)
        finally:
            await model.close()
        return trace.sink.spans[0]['provider_config_sha256']
    assert run(scenario('first-key')) == run(scenario('second-key'))


def test_verify_invoke_tools_and_invoke_sync_record_their_method():
    async def scenario():
        trace = scope()
        model = models(FakeChat(reply()), qa_chat_budget_admission='bounded')
        tools = [{'type': 'function', 'function': {'name': 'lookup', 'parameters': {'type': 'object'}}}]
        try:
            with bind_trace(trace):
                with span_purpose('review'):
                    await model.verify(MESSAGES)
                    assert trace.sink.spans[-1]['purpose'] == 'verify'
                with span_purpose('skill_act', 'dispatch-7'):
                    await model.invoke_tools(MESSAGES, tools)
        finally:
            await model.close()
        return trace
    trace = run(scenario())
    verify, tools = trace.sink.spans
    assert (verify['method'], verify['purpose'], verify['input_tokens']) == ('invoke', 'verify', 11)
    assert (tools['method'], tools['purpose'], tools['dispatch_id']) == ('invoke_tools', 'skill_act', 'dispatch-7')
    assert len(tools['tool_schema_sha256']) == 64

    sink = SyncSink()
    model = models(FakeChat(reply(prompt=30, completion=9)))
    try:
        with bind_trace(TraceScope(trace_id=uuid4(), account_id=uuid4(), sink=sink, background=True)), \
                span_purpose('memory_extract'):
            model.invoke_sync(MESSAGES)
    finally:
        model.close_sync()
    [span] = sink.spans
    assert (span['method'], span['purpose'], span['background'], span['input_tokens'], span['output_tokens']) == (
        'invoke_sync', 'memory_extract', True, 30, 9)


def test_stream_reads_trailing_usage_and_first_token_time():
    chat = FakeChat(chunks=stream_chunks())

    async def scenario():
        model, trace = models(chat), scope()
        try:
            with bind_trace(trace), span_purpose('answer'):
                assert [part async for part in model.stream(MESSAGES)] == ['O', 'K']
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert chat.options[0]['stream_options'] == {'include_usage': True}
    assert (span['method'], span['purpose'], span['status']) == ('stream', 'answer', 'ok')
    assert (span['input_tokens'], span['output_tokens'], span['finish_reason']) == (20, 2, 'stop')
    assert span['first_token_ms'] is not None and span['first_token_ms'] <= span['duration_ms']


def test_stream_usage_switch_omits_stream_options():
    chat = FakeChat(chunks=stream_chunks(prompt=None))

    async def scenario():
        model = models(chat, trace_stream_usage=False)
        try:
            with bind_trace(scope()):
                assert [part async for part in model.stream(MESSAGES)] == ['O', 'K']
        finally:
            await model.close()
    run(scenario())
    assert 'stream_options' not in chat.options[0]


def test_stream_stopped_early_is_cancelled():
    async def scenario():
        model, trace = models(FakeChat(chunks=stream_chunks())), scope()
        try:
            with bind_trace(trace):
                stream = model.stream(MESSAGES)
                assert await anext(stream) == 'O'
                await stream.aclose()
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert span['status'] == 'cancelled' and span['first_token_ms'] is not None


def test_stream_error_is_recorded():
    async def scenario():
        model, trace = models(FakeChat(chunks=[AIMessageChunk(content='O'), RuntimeError('drop')])), scope()
        try:
            with bind_trace(trace), pytest.raises(RuntimeError):
                async for _ in model.stream(MESSAGES):
                    pass
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert (span['status'], span['error_code']) == ('error', 'answer_execution_failed')


def test_qa_failure_sdk_error_and_cancellation():
    request = httpx.Request('POST', 'https://chat.example/v1/chat/completions')
    rate_limited = openai.RateLimitError('limited', response=httpx.Response(429, request=request), body=None)

    async def scenario():
        trace = scope()
        try:
            with bind_trace(trace):
                # Exact admission rejects tool messages before any model IO.
                model = models(FakeChat(reply()))
                with pytest.raises(QAFailure):
                    await model.invoke_tools(MESSAGES, [])
                await model.close()
                model = models(FakeChat(error=rate_limited))
                with pytest.raises(openai.RateLimitError):
                    await model.invoke(MESSAGES)
                await model.close()
                block = asyncio.Event()
                model = models(FakeChat(reply(), block=block))
                task = asyncio.create_task(model.invoke(MESSAGES))
                await asyncio.sleep(0)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                await model.close()
        finally:
            pass
        return trace
    failure, sdk, cancelled = run(scenario()).sink.spans
    assert (failure['status'], failure['error_code'], failure['method']) == (
        'error', 'chat_token_count_unverified', 'invoke_tools')
    assert (sdk['status'], sdk['error_code']) == ('error', 'model_rate_limited')
    assert (cancelled['status'], cancelled['error_code'], cancelled['input_tokens']) == ('cancelled', None, None)


def test_missing_usage_leaves_tokens_empty():
    async def scenario():
        model, trace = models(FakeChat(reply(prompt=None)), trace_price_input_cny_per_mtoken='1',
            trace_price_output_cny_per_mtoken='2'), scope()
        try:
            with bind_trace(trace):
                await model.invoke(MESSAGES)
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert (span['input_tokens'], span['output_tokens'], span['cost_micro'], span['currency']) == (
        None, None, None, None)


def test_usage_metadata_is_used_when_token_usage_is_absent():
    message = AIMessage(content='OK', usage_metadata=dict(input_tokens=5, output_tokens=6, total_tokens=11))

    async def scenario():
        model, trace = models(FakeChat(message)), scope()
        try:
            with bind_trace(trace):
                await model.invoke(MESSAGES)
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert (span['input_tokens'], span['output_tokens']) == (5, 6)


@pytest.mark.parametrize('prices,expected', [
    ((None, None), None),
    (('1', None), None),
    (('2', '8'), 1_000_000 * 2 + 250_000 * 8),
    # 1_000_001 x 0.5 + 3 x 1.25 = 500_004.25 micro-CNY, rounded to 500_004.
    (('0.5', '1.25'), 500_004),
])
def test_cost_uses_configured_cny_prices(prices, expected):
    inputs, outputs = (1_000_000, 250_000) if prices[0] != '0.5' else (1_000_001, 3)

    async def scenario():
        model = models(FakeChat(reply(prompt=inputs, completion=outputs)),
            trace_price_input_cny_per_mtoken=prices[0], trace_price_output_cny_per_mtoken=prices[1])
        trace = scope()
        try:
            with bind_trace(trace):
                await model.invoke(MESSAGES)
        finally:
            await model.close()
        return trace.sink.spans[0]
    span = run(scenario())
    if expected is None:
        assert (span['cost_micro'], span['currency']) == (None, None)
    else:
        assert (span['cost_micro'], span['currency']) == (expected, 'CNY')


def test_no_trace_scope_writes_nothing():
    sink = Sink()

    async def scenario():
        model = models(FakeChat(reply(), chunks=stream_chunks()))
        try:
            await model.invoke(MESSAGES)
            assert [part async for part in model.stream(MESSAGES)] == ['O', 'K']
        finally:
            await model.close()
    run(scenario())
    assert sink.spans == []


def test_content_is_not_captured_by_default():
    async def scenario():
        model, trace = models(FakeChat(reply('机密回答'))), scope()
        try:
            with bind_trace(trace):
                await model.invoke([HumanMessage(content='机密提问')])
        finally:
            await model.close()
        return trace
    [span] = run(scenario()).sink.spans
    assert span.get('content_captured', False) is False and span.get('content_ref') is None
    assert '机密' not in repr(span)


def test_sink_failure_does_not_fail_the_call():
    class BrokenSink:
        async def write(self, span):
            raise RuntimeError('database down')

    async def scenario():
        model = models(FakeChat(reply()))
        try:
            with bind_trace(scope(BrokenSink())):
                return await model.invoke(MESSAGES)
        finally:
            await model.close()
    assert run(scenario()).content == 'OK'
