"""Chat call budget admission; unverified counters never grant exact admission."""
import asyncio
from collections import deque
from copy import deepcopy
import hashlib
import json
import logging
import math
from threading import Lock

from app.core.qa_errors import QAFailure

log = logging.getLogger(__name__)


class TokenizerDrift:
    def __init__(self):
        self.lock = Lock()
        self.disabled = False
        self.missing_usage = 0
        self.recent = deque(maxlen=20)

    def status(self):
        with self.lock:
            return dict(disabled=self.disabled, missing_usage=self.missing_usage,
                recent=[dict(item) for item in self.recent])

    def observe(self, settings, report, provider_tokens):
        if report.get('admission') != 'tokenizer_margin':
            return
        local = report['tokenizer_count']
        ratio = abs(provider_tokens - local) / provider_tokens if provider_tokens else None
        with self.lock:
            if ratio is None:
                self.missing_usage += 1
            else:
                self.recent.append(dict(local_tokens=local, provider_tokens=provider_tokens,
                    drift_ratio=ratio, request_hash=report['request_hash']))
            tripped = (ratio is not None and not self.disabled and
                (ratio > settings.qa_tokenizer_drift_ratio or provider_tokens > report['count']))
            if tripped:
                self.disabled = True
        fields = (settings.chat_model_name, local, provider_tokens, report['request_hash'])
        if tripped:
            log.warning('Tokenizer drift gate disabled model=%s local_tokens=%s provider_tokens=%s request_hash=%s', *fields)
        else:
            log.info('Tokenizer usage model=%s local_tokens=%s provider_tokens=%s request_hash=%s', *fields)


tokenizer_drift = TokenizerDrift()


def prompt_usage(response):
    metadata = getattr(response, 'response_metadata', None) or {}
    values = ((metadata.get('token_usage') or {}).get('prompt_tokens'),
        (getattr(response, 'usage_metadata', None) or {}).get('input_tokens'))
    return next((value for value in values if type(value) is int and value > 0), None)


def _with_margin(settings, count):
    return math.ceil(count * (1 + settings.qa_tokenizer_margin_ratio)) + settings.qa_tokenizer_margin_tokens


def tokenizer_context_enabled(settings):
    if settings.qa_chat_budget_admission != 'tokenizer' or tokenizer_drift.disabled:
        return False
    from app.integrations.models.deepseek_count import ENDPOINTS
    return (settings.chat_model_name == 'deepseek-flash'
        and settings.chat_model_base_url.rstrip('/') in ENDPOINTS)


def tokenizer_context_available(settings):
    if not tokenizer_context_enabled(settings):
        return False
    from app.integrations.models.deepseek_count import count_text
    return count_text('') is not None and not tokenizer_drift.disabled


def text_cost(settings, text, *, include_fixed_margin=True):
    if tokenizer_context_enabled(settings):
        from app.integrations.models.deepseek_count import count_text
        count = count_text(text)
        if count is not None and not tokenizer_drift.disabled:
            return _with_margin(settings, count) - (0 if include_fixed_margin else settings.qa_tokenizer_margin_tokens)
    return len(text.encode('utf-8'))


def prompt_cost(settings, messages, *, message_overhead_only=False):
    logical = logical_messages(messages)
    if tokenizer_context_enabled(settings):
        payload = dict(model=settings.chat_model_name, messages=logical, stream=True,
            max_tokens=settings.qa_output_max_tokens, stream_options={'include_usage': True})
        report = _local_budget(settings, payload, settings.chat_model_base_url)
        if report['admission'] == 'tokenizer_margin':
            return report['count'] + 64 * len(logical)
    # Preserve the template allowance and account for JSON escapes as in bounded admission.
    with_overhead = sum(len(item['content'].encode('utf-8')) + 64 for item in logical)
    if message_overhead_only:
        return with_overhead
    return max(len(json.dumps(logical, ensure_ascii=False).encode('utf-8')), with_overhead)


def _local_budget(settings, payload, endpoint):
    from app.integrations.models.deepseek_count import count_request
    if tokenizer_drift.disabled:
        return dict(admission='bounded_safe', tokenizer_fallback_reason='tokenizer_drift_disabled')
    counted = count_request(payload, endpoint)
    if tokenizer_drift.disabled:
        return dict(admission='bounded_safe', tokenizer_fallback_reason='tokenizer_drift_disabled')
    if counted['status'] != 'supported':
        return dict(admission='bounded_safe', tokenizer_fallback_reason=counted['reason'])
    return dict(count=_with_margin(settings, counted['count']), exact=False, method=counted['method'],
        admission='tokenizer_margin', tokenizer_count=counted['count'], request_hash=counted['request_hash'])


def completion_options(settings, *, stream, options):
    if not stream:
        return options
    from app.integrations.models.deepseek_count import ENDPOINTS
    if settings.chat_model_base_url.rstrip('/') in ENDPOINTS and settings.chat_model_name == 'deepseek-flash':
        return {**options, 'stream_options': {'include_usage': True}}
    return options


def _wire_payload(chat, messages, options):
    payload = chat._get_request_payload(messages, **options)
    extra = payload.pop('extra_body', None)
    if extra:
        payload.update(extra)
    return payload


def _wire_bytes(payload):
    return len(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8'))


def _unsupported_message_metadata(messages):
    # LangChain may omit unsupported input fields when constructing the wire request.
    allowed = {'role', 'content', 'tool_calls', 'tool_call_id', 'reasoning_content'}
    for message in messages:
        if isinstance(message, dict):
            if set(message) - allowed:
                return True
        else:
            extra = getattr(message, 'additional_kwargs', {})
            supported = {'tool_calls', 'reasoning_content'} if message.type == 'ai' else set()
            if set(extra) - supported or message.name is not None:
                return True
    return False


def _completion_budget(chat, settings, messages, *, options):
    if chat is None:
        return {**unverified_count(settings, logical_messages(messages)),
            'admission': 'bounded_safe', 'tokenizer_fallback_reason': 'request_payload_unavailable'}
    payload = _wire_payload(chat, messages, options)
    endpoint = str(chat.root_async_client.base_url).rstrip('/')
    if tokenizer_drift.disabled:
        report = dict(admission='bounded_safe', tokenizer_fallback_reason='tokenizer_drift_disabled')
    elif _unsupported_message_metadata(messages):
        report = dict(admission='bounded_safe', tokenizer_fallback_reason='unsupported_messages')
    else:
        report = _local_budget(settings, payload, endpoint)
    try:
        logical = logical_messages(messages)
    except (ValueError, TypeError, AttributeError):
        logical = None
    if report['admission'] == 'tokenizer_margin':
        report.update(model_fingerprint=model_fingerprint(settings), input_hash=digest(payload['messages']))
    elif logical is not None and logical == payload.get('messages'):
        report.update(unverified_count(settings, logical))
    else:
        report.update(count=_wire_bytes(payload) + 1024 + 256 * len(messages), exact=False,
            method='utf8_bytes_guard_not_exact', model_fingerprint=model_fingerprint(settings),
            input_hash=digest(payload['messages']))
    return report


def _plain_limits(report, settings, output_limit):
    report.update(output_reserved=output_limit, safety_reserved=settings.qa_safety_tokens,
        context_limit=settings.qa_model_context_tokens)
    report['total_reserved'] = report['count'] + report['output_reserved'] + report['safety_reserved']
    return report['total_reserved'] > report['context_limit']


def completion_budget(chat, settings, messages, *, output_limit, options, stream=False):
    report = _completion_budget(chat, settings, messages, options={**options, 'stream': stream})
    exceeded = _plain_limits(report, settings, output_limit)
    report.update(status='exceeded' if exceeded else 'ready', reason='chat_context_budget_exceeded' if exceeded else None)
    return report


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def logical_messages(messages):
    roles = {'human': 'user', 'ai': 'assistant', 'system': 'system'}
    result = []
    for message in messages:
        if isinstance(message, dict):
            if set(message) != {'role', 'content'}:
                raise ValueError('Only plain Chat text messages can be counted')
            role, content = message['role'], message['content']
        else:
            if message.additional_kwargs or getattr(message, 'tool_calls', None) or message.name:
                raise ValueError('Only plain Chat text messages can be counted')
            role, content = roles.get(message.type), message.content
        if role not in roles.values() or not isinstance(content, str):
            raise ValueError('Only plain Chat text messages can be counted')
        result.append(dict(role=role, content=content))
    return result


def model_fingerprint(settings):
    return digest(dict(model=settings.chat_model_name, endpoint=settings.chat_model_base_url,
        message_format='openai_chat_text_v1'))


def unverified_count(settings, messages):
    return dict(count=len(json.dumps(messages, ensure_ascii=False).encode('utf-8')),
        method='utf8_bytes_guard_not_exact', exact=False,
        model_fingerprint=model_fingerprint(settings), input_hash=digest(messages))


async def inspect_budget(models, settings, messages, *, purpose, stream=False):
    output_limit = {'plan': settings.qa_planning_output_max_tokens,
        'repair': settings.qa_planning_output_max_tokens,
        'review': settings.qa_review_output_max_tokens,
        'verify': settings.qa_verify_output_max_tokens,
        'rewrite': settings.qa_rewrite_output_max_tokens, 'answer': settings.qa_output_max_tokens,
        'compaction': settings.qa_compaction_output_max_tokens}[purpose]
    if settings.qa_chat_budget_admission == 'tokenizer':
        options = {} if stream else getattr(models, 'structured_options', {})
        options = completion_options(settings, stream=stream, options={**options, 'max_tokens': output_limit})
        report = await asyncio.to_thread(completion_budget, getattr(models, 'chat', None), settings, messages,
            output_limit=output_limit, options=options, stream=stream)
        return {**report, 'purpose': purpose}
    logical = logical_messages(messages)
    report = unverified_count(settings, logical)
    counter = getattr(models, 'count_input', None)
    if counter is not None:
        try:
            counted = await asyncio.wait_for(counter(deepcopy(logical)), settings.qa_first_token_timeout_seconds)
            proof = counted.get('verification', {})
            if (counted.get('exact') is True and type(counted.get('count')) is int
                    and counted['count'] >= 0 and counted.get('method') == 'provider_exact'
                    and counted.get('model_fingerprint') == model_fingerprint(settings)
                    and counted.get('input_hash') == digest(logical)
                    and proof.get('message_format') == 'openai_chat_text_v1'
                    and isinstance(proof.get('model_revision'), str) and proof['model_revision']
                    and isinstance(proof.get('evidence_sha256'), str)
                    and len(proof['evidence_sha256']) == 64
                    and all(c in '0123456789abcdef' for c in proof['evidence_sha256'])):
                report = {key: counted[key] for key in ('count', 'method', 'exact',
                    'model_fingerprint', 'input_hash', 'verification')}
        except Exception:
            pass
    report['purpose'] = purpose
    _plain_limits(report, settings, output_limit)
    if report['exact']:
        report.update(admission='exact', status='exceeded' if report['total_reserved'] > report['context_limit'] else 'ready', reason=None)
    elif settings.qa_chat_budget_admission == 'bounded':
        # The UTF-8 byte length is an upper bound for plain Chat text tokens:
        # every token consumes at least one byte. This is safe but conservative.
        report.update(admission='bounded_safe', status='exceeded' if report['total_reserved'] > report['context_limit'] else 'ready',
            reason='chat_context_budget_exceeded' if report['total_reserved'] > report['context_limit'] else None)
    else:
        report.update(admission='exact_required', status='blocked', reason='chat_token_count_unverified')
    return report


def require_budget(report):
    if report['status'] == 'exceeded':
        raise QAFailure('chat_context_budget_exceeded', '完整模型输入及输出、安全预留超出上下文预算，请缩小资料或问题范围。')
    if report['status'] == 'blocked':
        raise QAFailure('chat_token_count_unverified',
            '当前 Chat 模型与消息格式的准确 Token 计数尚未核验，无法执行新问答路径；请完善计数适配后重试。')
    return report


def require_tool_budget(chat, settings, messages, tools, output_limit, *, options=None):
    """Admit a separately labelled tool request under explicit bounded policy."""
    mode = settings.qa_chat_budget_admission
    if mode not in ('bounded', 'tokenizer'):
        raise QAFailure('chat_token_count_unverified', '工具消息的准确输入计数尚未核验。')
    request_options = dict(tools=tools, tool_choice='auto', max_tokens=output_limit)
    if mode == 'tokenizer':
        payload = _wire_payload(chat, messages, {**request_options, **(options or {})})
        if not tokenizer_drift.disabled and _unsupported_message_metadata(messages):
            report = dict(admission='bounded_safe', tokenizer_fallback_reason='unsupported_messages')
        else:
            report = _local_budget(settings, payload, str(chat.root_async_client.base_url))
    else:
        payload = chat._get_request_payload(messages, **request_options)
        report = dict(admission='bounded')
    if report['admission'] != 'tokenizer_margin':
        # Full wire JSON plus conservative message/template overhead.
        report.update(count=_wire_bytes(payload) + 1024 + 256 * len(messages),
            exact=False, method='tool_request_bytes_with_template_reserve')
    total = report['count'] + output_limit + settings.qa_safety_tokens
    if total > settings.qa_model_context_tokens:
        raise QAFailure('chat_context_budget_exceeded', '工具调用消息超出上下文预算。')
    report.update(output_reserved=output_limit, total_reserved=total, input_hash=digest(payload))
    return report
