"""Chat call budget admission; unverified counters never grant exact admission."""
import asyncio
from copy import deepcopy
import hashlib
import json

from app.core.qa_errors import QAFailure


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


async def inspect_budget(models, settings, messages, *, purpose):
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
    output_limit = {'plan': settings.qa_planning_output_max_tokens,
        'repair': settings.qa_planning_output_max_tokens,
        'review': settings.qa_review_output_max_tokens,
        'verify': settings.qa_verify_output_max_tokens,
        'rewrite': settings.qa_rewrite_output_max_tokens, 'answer': settings.qa_output_max_tokens,
        'compaction': settings.qa_compaction_output_max_tokens}[purpose]
    report.update(purpose=purpose, output_reserved=output_limit,
        safety_reserved=settings.qa_safety_tokens, context_limit=settings.qa_model_context_tokens)
    report['total_reserved'] = report['count'] + report['output_reserved'] + report['safety_reserved']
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


def require_tool_budget(chat, settings, messages, tools, output_limit):
    """Admit a separately labelled tool request under explicit bounded policy."""
    if settings.qa_chat_budget_admission != 'bounded':
        raise QAFailure('chat_token_count_unverified', '工具消息的准确输入计数尚未核验。')
    payload = chat._get_request_payload(messages, tools=tools, tool_choice='auto', max_tokens=output_limit)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')
    # Full wire JSON plus conservative message/template overhead. No exact claim.
    count = len(encoded) + 1024 + 256 * len(messages)
    total = count + output_limit + settings.qa_safety_tokens
    if total > settings.qa_model_context_tokens:
        raise QAFailure('chat_context_budget_exceeded', '工具调用消息超出上下文预算。')
    return dict(count=count, exact=False, method='tool_request_bytes_with_template_reserve',
        admission='bounded', output_reserved=output_limit, total_reserved=total, input_hash=digest(payload))
