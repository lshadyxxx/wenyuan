"""Official LangChain components; provider failures never expose credentials."""
from app.core.qa_errors import QAFailure
import asyncio
import hashlib
import json
from app.integrations.models.embedding import EmbeddingClient
from app.modules.indexing.policy import input_tokens
from app.modules.telemetry.capture import ChatObservation, observed
from app.modules.telemetry.context import span_purpose


class Models:
    def __init__(self, settings):
        from langchain_openai import ChatOpenAI
        from langchain_openai.chat_models.base import BaseChatOpenAI
        from urllib.parse import urlsplit
        import httpx
        self.settings = settings
        self.http = httpx.AsyncClient(timeout=settings.qa_first_token_timeout_seconds)
        self.sync_http = httpx.Client(timeout=settings.qa_first_token_timeout_seconds)
        self.memory_http = self.memory_sync_http = self.memory_chat = None
        # DeepSeek documents max_tokens; ChatOpenAI renames it to an ignored parameter.
        deepseek = urlsplit(settings.chat_model_base_url).hostname == 'api.deepseek.com'
        chat_class = BaseChatOpenAI if deepseek else ChatOpenAI
        chat_options = dict(model=settings.chat_model_name, base_url=settings.chat_model_base_url,
            api_key=settings.chat_model_api_key, max_tokens=settings.qa_output_max_tokens,
            timeout=settings.qa_first_token_timeout_seconds, max_retries=0)
        self.chat = chat_class(**chat_options, http_async_client=self.http, http_client=self.sync_http)
        self._chat_class, self._chat_options = chat_class, chat_options
        # Structured planning/review must return the JSON itself. DeepSeek's
        # default thinking consumes the whole output reserve and yields empty
        # content under finish_reason=length; answer streaming keeps its default.
        self.structured_options = ({'extra_body': {'thinking': {'type': 'disabled'}}}
            if deepseek else {})

    async def close(self):
        await self.http.aclose()
        self.sync_http.close()
        if self.memory_http is not None:
            await self.memory_http.aclose()
            self.memory_sync_http.close()

    def _private_chat(self):
        if self.memory_chat is None:
            import httpx
            from app.integrations.models.memory_transport import AsyncMemoryTransport, SyncMemoryTransport
            # Private calls need observable direct HTTP/1.1 writes. Environment
            # proxy mounts would bypass the transport and its admission guard.
            timeout = self.settings.qa_first_token_timeout_seconds
            self.memory_http = httpx.AsyncClient(timeout=timeout,
                transport=AsyncMemoryTransport(), trust_env=False)
            self.memory_sync_http = httpx.Client(timeout=timeout,
                transport=SyncMemoryTransport(), trust_env=False)
            self.memory_chat = self._chat_class(**self._chat_options,
                http_async_client=self.memory_http, http_client=self.memory_sync_http)
        return self.memory_chat

    async def embed(self, query):
        def call():
            input_tokens(query, self.settings)
            client = EmbeddingClient(self.settings)
            try:
                return client.embed(query)
            finally:
                client.close()
        return await asyncio.wait_for(asyncio.to_thread(call), self.settings.index_request_timeout_seconds)

    async def count_input(self, messages):
        from app.integrations.models.chat_budget import unverified_count
        return unverified_count(self.settings, messages)

    async def diagnose_input(self, messages, *, stream=False, max_output_tokens=None):
        """Opt-in offline diagnostic; production count_input is intentionally separate."""
        from app.integrations.models.deepseek_count import diagnose_request
        from app.integrations.models.chat_budget import logical_messages
        try:
            logical_messages(messages)  # Reject metadata the serializer might discard.
        except (ValueError, TypeError, AttributeError):
            return dict(status='unsupported', reason='unsupported_messages', count=None, exact=False)
        options = {'max_tokens': max_output_tokens} if max_output_tokens is not None else {}
        if stream:
            options['stream'] = True
            # stream() requests usage when TRACE_STREAM_USAGE is on; mirror that body here.
            if self.settings.trace_stream_usage or self.chat._should_stream_usage(None, **options):
                options['stream_options'] = {'include_usage': True}
        payload = self.chat._get_request_payload(messages, **options)
        # invoke() disables thinking for structured calls; keep the offline
        # diagnostic identical to the actual non-stream request body.
        if not stream:
            payload.update(self.structured_options.get('extra_body', {}))
        endpoint = str(self.chat.root_async_client.base_url).rstrip('/')
        if (payload.get('model') != self.settings.chat_model_name
                or endpoint != self.settings.chat_model_base_url.rstrip('/')
                or (max_output_tokens is None and payload.get('max_tokens') != self.settings.qa_output_max_tokens)):
            return dict(status='unsupported', reason='model_configuration_drift', count=None, exact=False)
        return await asyncio.to_thread(diagnose_request, payload, endpoint)

    @observed('invoke')
    async def invoke(self, messages, *, max_output_tokens=None):
        from app.integrations.models.chat_budget import completion_budget, prompt_usage, require_budget, tokenizer_drift
        from app.integrations.models.memory_transport import async_boundary
        boundary = async_boundary.get()
        if boundary is not None:
            boundary.prepare(messages, self.settings.chat_model_name, False)
        options = dict(self.structured_options)
        if max_output_tokens is not None:
            options['max_tokens'] = max_output_tokens
        chat = self._private_chat() if boundary is not None else self.chat
        report = None
        if self.settings.qa_chat_budget_admission == 'tokenizer':
            report = require_budget(await asyncio.to_thread(completion_budget, chat, self.settings, messages,
                output_limit=max_output_tokens or chat.max_tokens, options=options))
        response = await chat.ainvoke(messages, **options)
        if report is not None:
            tokenizer_drift.observe(self.settings, report, prompt_usage(response))
        return response

    @observed('invoke_sync')
    def invoke_sync(self, messages, *, max_output_tokens=None, timeout=None, response_format=None):
        """Synchronous structured call for Celery workers.

        Memory extraction runs outside the HTTP event loop; the same official
        LangChain client and provider configuration are used so tests and
        production share one transport contract.
        """
        from app.integrations.models.chat_budget import completion_budget, prompt_usage, require_budget, tokenizer_drift
        from app.integrations.models.memory_transport import sync_boundary
        boundary = sync_boundary.get()
        if boundary is not None:
            boundary.prepare(messages, self.settings.chat_model_name, False)
        options = dict(self.structured_options)
        if max_output_tokens is not None:
            options['max_tokens'] = max_output_tokens
        if timeout is not None:
            options['timeout'] = timeout
        if response_format is not None:
            options['response_format'] = response_format
        chat = self._private_chat() if boundary is not None else self.chat
        report = None
        if self.settings.qa_chat_budget_admission == 'tokenizer':
            # timeout is a transport option consumed by the SDK, not sent in the JSON body.
            report = require_budget(completion_budget(chat, self.settings, messages,
                output_limit=max_output_tokens or chat.max_tokens,
                options={key: value for key, value in options.items() if key != 'timeout'}))
        response = chat.invoke(messages, **options)
        if report is not None:
            tokenizer_drift.observe(self.settings, report, prompt_usage(response))
        return response

    def close_sync(self):
        self.sync_http.close()
        if self.memory_sync_http is not None:
            self.memory_sync_http.close()
        try:
            async def close_async():
                await self.http.aclose()
                if self.memory_http is not None:
                    await self.memory_http.aclose()
            asyncio.run(close_async())
        except RuntimeError:
            # A caller-owned loop may still be active; the async client is
            # short-lived and will be closed by the interpreter/loop.
            pass

    @observed('invoke_tools')
    async def invoke_tools(self, messages, tools, *, max_output_tokens=None):
        from app.integrations.models.chat_budget import prompt_usage, require_tool_budget, tokenizer_drift
        limit = max_output_tokens or self.settings.qa_output_max_tokens
        if self.settings.qa_chat_budget_admission == 'tokenizer':
            report = await asyncio.to_thread(require_tool_budget, self.chat, self.settings, messages, tools, limit,
                options=self.structured_options)
        else:
            report = require_tool_budget(self.chat, self.settings, messages, tools, limit)
        model = self.chat.bind(tools=tools, tool_choice='auto')
        response = await model.ainvoke(messages, max_tokens=limit, **self.structured_options)
        if report['admission'] == 'tokenizer_margin':
            tokenizer_drift.observe(self.settings, report, prompt_usage(response))
        return response

    async def supports_native_tools(self):
        from app.modules.skill_runtime.model_tools import supported
        return await supported(self)

    async def verify(self, messages, *, max_output_tokens=None):
        """Independent semantic-entailment pass; never shares review authority."""
        with span_purpose('verify'):
            return await self.invoke(messages, max_output_tokens=max_output_tokens)

    def stream(self, messages, *, max_output_tokens=None):
        # Read the trace scope and purpose when the call is made, not on first iteration:
        # callers often start iterating later, from another task or outside the label block.
        observation = ChatObservation.start(self.settings, 'stream', messages)
        if observation is None:
            return self._stream(messages, max_output_tokens=max_output_tokens)
        return self._observed_stream(observation, messages, max_output_tokens)

    async def _observed_stream(self, observation, messages, max_output_tokens):
        state = {}
        status, failure = 'cancelled', None
        try:
            async for delta in self._stream(messages, max_output_tokens=max_output_tokens, state=state):
                observation.mark_first_token()
                yield delta
            status = 'ok'
        except asyncio.CancelledError:
            raise
        except Exception as error:
            status, failure = 'error', error
            raise
        finally:
            # A consumer that stops early closes the generator: recorded as cancelled.
            await observation.write(status, response=state.get('response'), error=failure)

    async def _stream(self, messages, *, max_output_tokens=None, state=None):
        from app.integrations.models.chat_budget import (completion_budget, completion_options,
            prompt_usage, require_budget, tokenizer_drift)
        from app.integrations.models.memory_transport import async_boundary
        boundary = async_boundary.get()
        if boundary is not None:
            boundary.prepare(messages, self.settings.chat_model_name, True)
        chat = self._private_chat() if boundary is not None else self.chat
        options = {'max_tokens': max_output_tokens} if max_output_tokens is not None else {}
        if self.settings.trace_stream_usage:
            options['stream_options'] = {'include_usage': True}
        report, provider_tokens = None, None
        if self.settings.qa_chat_budget_admission == 'tokenizer':
            options = completion_options(self.settings, stream=True, options=options)
            report = require_budget(await asyncio.to_thread(completion_budget, chat, self.settings, messages,
                output_limit=max_output_tokens or chat.max_tokens, options=options, stream=True))
        async for part in chat.astream(messages, **options):
            if state is not None:
                # Merge chunks so the trailing usage-only chunk and finish_reason are kept.
                state['response'] = part if 'response' not in state else state['response'] + part
            if report is not None:
                provider_tokens = prompt_usage(part) or provider_tokens
            if isinstance(part.content, str) and part.content:
                yield part.content
        if report is not None:
            tokenizer_drift.observe(self.settings, report, provider_tokens)

    async def rerank(self, query, records):
        import httpx
        s = self.settings
        native = s.rerank_model_protocol == 'dashscope-rerank'
        path = '/services/rerank/text-rerank/text-rerank' if native else '/rerank'
        inputs = {'query': query, 'documents': [r['text'] for r in records]}
        payload = ({'model': s.rerank_model_name, 'input': inputs} if native else
            {'model': s.rerank_model_name, **inputs, 'return_documents': False})
        async with httpx.AsyncClient(timeout=s.qa_rerank_timeout_seconds) as client:
            response = await client.post(s.rerank_model_base_url.rstrip('/') + path,
                headers={'Authorization': 'Bearer ' + s.rerank_model_api_key},
                json=payload)
            response.raise_for_status()
            body = response.json()
            results = body['output']['results'] if native else body['results']
        positions = [r['index'] for r in results]
        import math
        if any(not isinstance(r.get('relevance_score'), (int, float)) or not math.isfinite(r['relevance_score']) for r in results):
            raise ValueError('invalid rerank scores')
        results.sort(key=lambda r: -r['relevance_score'])
        positions = [r['index'] for r in results]
        if len(set(positions)) != len(positions) or any(type(i) is not int or not 0 <= i < len(records) for i in positions):
            raise ValueError('invalid rerank indices')
        provider_config_hash = hashlib.sha256(json.dumps({
            'base_url': s.rerank_model_base_url,
            'model': s.rerank_model_name,
            'protocol': s.rerank_model_protocol,
        }, sort_keys=True).encode()).hexdigest()
        ranked = set()
        for rank, item in enumerate(results, 1):
            record = records[item['index']]
            record.update(rerank_rank=rank, rerank_score=item['relevance_score'],
                          rerank_provider_config_hash=provider_config_hash,
                          selection_reason='rerank')
            ranked.add(item['index'])
        for index, record in enumerate(records):
            if index not in ranked:
                record.update(rerank_rank=None, rerank_score=None,
                              rerank_provider_config_hash=provider_config_hash,
                              selection_reason='rerank_fallback_tail')
        return [records[i] for i in positions] + [r for i, r in enumerate(records) if i not in positions]
