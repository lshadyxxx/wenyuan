"""Build chat spans from a model request and its response.

Usage comes only from the provider (``token_usage`` or ``usage_metadata``);
missing values stay empty instead of falling back to local estimates.
"""
import asyncio
import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from app.modules.telemetry.context import current_label, current_scope

logger = logging.getLogger(__name__)


def sha256_json(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode('utf-8')).hexdigest()


def _message(item):
    if hasattr(item, 'model_dump'):
        data = item.model_dump(include={'type', 'content', 'name', 'tool_calls', 'tool_call_id'})
        return {key: value for key, value in data.items() if value not in (None, [], '')} | {
            'type': data.get('type'), 'content': data.get('content')}
    if isinstance(item, dict):
        return item
    if isinstance(item, (tuple, list)):
        return list(item)
    return str(item)


def normalized_messages(messages):
    if isinstance(messages, (str, dict)) or hasattr(messages, 'model_dump'):
        messages = [messages]
    return [_message(item) for item in messages]


def request_sha256(messages) -> str:
    return sha256_json(normalized_messages(messages))


def response_payload(response):
    if response is None:
        return None
    return _message(response) if hasattr(response, 'model_dump') else str(response)


def provider_config_sha256(settings) -> str:
    return sha256_json({'base_url': settings.chat_model_base_url, 'model': settings.chat_model_name})


def _token(value):
    return value if type(value) is int and value >= 0 else None


def usage(response):
    """Return provider ``(input_tokens, output_tokens)``; either may be ``None``."""
    metadata = getattr(response, 'response_metadata', None) or {}
    reported = metadata.get('token_usage') or {}
    inputs, outputs = _token(reported.get('prompt_tokens')), _token(reported.get('completion_tokens'))
    fallback = getattr(response, 'usage_metadata', None) or {}
    if inputs is None:
        inputs = _token(fallback.get('input_tokens'))
    if outputs is None:
        outputs = _token(fallback.get('output_tokens'))
    return inputs, outputs


def response_details(response):
    metadata = getattr(response, 'response_metadata', None) or {}
    return metadata.get('model_name') or metadata.get('model'), metadata.get('finish_reason')


def cost_micro(settings, input_tokens, output_tokens):
    """Micro-CNY: tokens x CNY-per-million-tokens, rounded half up; empty if unpriced."""
    price_in = getattr(settings, 'trace_price_input_cny_per_mtoken', None)
    price_out = getattr(settings, 'trace_price_output_cny_per_mtoken', None)
    if price_in is None or price_out is None or input_tokens is None or output_tokens is None:
        return None
    total = Decimal(input_tokens) * Decimal(str(price_in)) + Decimal(output_tokens) * Decimal(str(price_out))
    return int(total.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def error_code(error) -> str:
    from app.core.qa_errors import QAFailure, execution_error
    if isinstance(error, QAFailure):
        return error.code
    return execution_error(error)['code']


class ChatObservation:
    """One chat call in progress; ``None`` from ``start`` means no trace is bound."""

    def __init__(self, scope, settings, method, messages, tools=None):
        self.scope, self.settings, self.method = scope, settings, method
        self.purpose, self.dispatch_id = current_label()
        self.started_at = datetime.now(UTC)
        self.clock = time.monotonic()
        self.messages, self.tools = messages, tools
        self.first_token_ms = None
        self.request_hash = request_sha256(messages)
        self.tools_hash = sha256_json(tools) if tools is not None else None

    @classmethod
    def start(cls, settings, method, messages, tools=None):
        scope = current_scope()
        if scope is None or scope.sink is None:
            return None
        return cls(scope, settings, method, messages, tools)

    def mark_first_token(self):
        if self.first_token_ms is None:
            self.first_token_ms = self.elapsed_ms()

    def elapsed_ms(self):
        return int((time.monotonic() - self.clock) * 1000)

    def span(self, status, *, response=None, error=None):
        inputs, outputs = usage(response) if response is not None else (None, None)
        model, finish = response_details(response) if response is not None else (None, None)
        cost = cost_micro(self.settings, inputs, outputs)
        scope = self.scope
        return dict(id=uuid4(), trace_id=scope.trace_id, task_id=scope.task_id,
            account_id=scope.account_id, kind='chat', operation='chat', purpose=self.purpose,
            method=self.method, request_model=self.settings.chat_model_name, response_model=model,
            provider_config_sha256=provider_config_sha256(self.settings),
            tool_schema_sha256=self.tools_hash, input_tokens=inputs, output_tokens=outputs,
            cost_micro=cost, currency='CNY' if cost is not None else None,
            started_at=self.started_at, duration_ms=self.elapsed_ms(), first_token_ms=self.first_token_ms,
            status=status, error_code=error_code(error) if error is not None else None,
            finish_reason=finish, dispatch_id=self.dispatch_id, background=scope.background,
            request_sha256=self.request_hash,
            response_sha256=sha256_json(response_payload(response)) if response is not None else None)

    def content(self, response):
        """Normalized request messages, tool definitions and response; never headers or keys."""
        return json.dumps(dict(version=1, request=normalized_messages(self.messages), tools=self.tools,
            response=response_payload(response)), ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')

    def store_content(self, record, response):
        store = getattr(self.scope.sink, 'store', None)
        if not getattr(self.settings, 'trace_capture_content', False) or store is None:
            return
        key = 'trace/' + record['started_at'].strftime('%Y-%m-%d') + '/' + str(record['id']) + '.json'
        try:
            store.put_to(self.settings.trace_content_bucket, key, self.content(response))
        except Exception as error:
            logger.warning('Trace content write failed error_type=%s', type(error).__name__)
            return
        record.update(content_captured=True, content_ref=key)

    async def write(self, status, *, response=None, error=None):
        """Write in a shielded task so cancellation still leaves a record."""
        try:
            record = self.span(status, response=response, error=error)
        except Exception:
            return

        async def persist():
            await asyncio.to_thread(self.store_content, record, response)
            await self.scope.sink.write(record)
        await write_shielded(self.scope, record, persist)

    def write_sync(self, status, *, response=None, error=None):
        try:
            record = self.span(status, response=response, error=error)
        except Exception:
            return
        self.store_content(record, response)
        try:
            result = self.scope.sink.write(record)
        except Exception as error:
            logger.warning('Trace span write failed error_type=%s', type(error).__name__)
            return
        if asyncio.iscoroutine(result):
            result.close()  # An async sink cannot run from synchronous code.


async def write_shielded(scope, record, persist=None):
    async def guarded():
        try:
            await (persist() if persist is not None else scope.sink.write(record))
        except Exception as error:
            logger.warning('Trace span write failed error_type=%s', type(error).__name__)
    transaction = asyncio.ensure_future(guarded())
    try:
        await asyncio.shield(transaction)
    except asyncio.CancelledError:
        await transaction
        raise


async def record_tool(tool_name, *, status, started_at, duration_ms, error_code=None,
        input_schema=None, response_sha256=None):
    """One span per Skill tool call; retries stay inside the same span."""
    scope = current_scope()
    if scope is None or scope.sink is None:
        return
    record = dict(id=uuid4(), trace_id=scope.trace_id, task_id=scope.task_id, account_id=scope.account_id,
        kind='tool', operation='execute_tool', purpose='skill_act', tool_name=tool_name,
        tool_schema_sha256=sha256_json(input_schema) if input_schema is not None else None,
        started_at=started_at.astimezone(UTC), duration_ms=duration_ms, status='ok' if status == 'ran' else 'error',
        error_code=None if status == 'ran' else (error_code or status)[:64],
        background=scope.background, response_sha256=response_sha256 or None)
    await write_shielded(scope, record)


def observed(method):
    """Record one span per call of a ``Models`` method (``stream`` records inline)."""
    import functools

    def decorate(function):
        if method == 'invoke_sync':
            @functools.wraps(function)
            def sync_wrapper(self, messages, *args, **kwargs):
                observation = ChatObservation.start(self.settings, method, messages)
                if observation is None:
                    return function(self, messages, *args, **kwargs)
                try:
                    response = function(self, messages, *args, **kwargs)
                except Exception as error:
                    observation.write_sync('error', error=error)
                    raise
                observation.write_sync('ok', response=response)
                return response
            return sync_wrapper

        @functools.wraps(function)
        async def async_wrapper(self, messages, *args, **kwargs):
            tools = args[0] if method == 'invoke_tools' and args else kwargs.get('tools')
            observation = ChatObservation.start(self.settings, method, messages, tools)
            if observation is None:
                return await function(self, messages, *args, **kwargs)
            try:
                response = await function(self, messages, *args, **kwargs)
            except asyncio.CancelledError:
                await observation.write('cancelled')
                raise
            except Exception as error:
                await observation.write('error', error=error)
                raise
            await observation.write('ok', response=response)
            return response
        return async_wrapper
    return decorate
