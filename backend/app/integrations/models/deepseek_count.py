"""DeepSeek V4.1 local counting. Recipe port under assets/tokenizers/deepseek-v41/LICENSE.recipe."""
from collections import OrderedDict
import hashlib
import json
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
import re
from threading import Lock
from types import MappingProxyType

from tokenizers import Tokenizer

from app.integrations.models.chat_budget import digest

TOKENIZER_SHA256 = '81f64d1248a68ce3663e07ab3ee48b851e5df0e32d27cb98e4c9a268151e8d99'
RECIPE_COMMIT = '935817c66f5d6e64838f419692545f06787e485f'
TOKENIZER_PATH = Path(__file__).resolve().parents[3] / 'assets/tokenizers/deepseek-v41/tokenizer.json'
LOCAL_METHOD = 'deepseek_v41_local_tokenizer'
ENDPOINTS = {'https://api.deepseek.com', 'https://api.deepseek.com/v1'}
_TOOL_INSTRUCTIONS = '''## Tools

You have access to a set of tools to help answer the user's question. You can invoke tools by writing a "<｜DSML｜ calls>" block like the following:

<｜DSML｜ calls>
<｜DSML｜ invoke name="$TOOL_NAME">
<｜DSML｜ parameter name="$PARAMETER_NAME" string="true|false">$PARAMETER_VALUE</｜DSML｜ parameter>
...
</｜DSML｜ invoke>
<｜DSML｜ invoke name="$TOOL_NAME2">
...
</｜DSML｜ invoke>
</｜DSML｜ calls>

String parameters should be specified as is and set `string="true"`. For all other types (numbers, booleans, arrays, objects), pass the value in JSON format and set `string="false"`.

If thinking_mode is enabled (triggered by <think>), you MUST output your complete reasoning inside <think>...</think> BEFORE any tool calls or final response.

Otherwise, output directly after </think> with tool calls or final response.

### Available Tool Schemas

'''
_INSTRUCTION_MARKERS = re.compile('(｜DSML｜|<think>|</think>)')
_GROUNDED = re.compile('<｜/?(?:ref|box|point|polygon)｜>')
_asset_lock = Lock()
_text_lock = Lock()
_text_cache = OrderedDict()


def _load_tokenizer(path):
    try:
        raw = path.read_bytes()
    except OSError:
        return None, None, 'tokenizer_unavailable'
    if hashlib.sha256(raw).hexdigest() != TOKENIZER_SHA256:
        return None, None, 'tokenizer_checksum_mismatch'
    tokenizer = json.loads(raw)
    special_ids = {item['content']: item['id'] for item in tokenizer['added_tokens']}
    plain = Tokenizer.from_str(json.dumps({**tokenizer, 'added_tokens': []}, ensure_ascii=False))
    return plain, MappingProxyType(special_ids), None


@lru_cache(maxsize=1)
def _cached_tokenizer():
    return _load_tokenizer(TOKENIZER_PATH)


def _tokenizer():
    # lru_cache alone permits simultaneous misses on first use.
    with _asset_lock:
        return _cached_tokenizer()


def count_text(text):
    plain, _, reason = _tokenizer()
    if reason:
        return None
    key = hashlib.sha256(text.encode('utf-8')).digest()
    with _text_lock:
        if key in _text_cache:
            _text_cache.move_to_end(key)
            return _text_cache[key]
    count = len(plain.encode(text, add_special_tokens=False).ids)
    with _text_lock:
        _text_cache[key] = count
        _text_cache.move_to_end(key)
        if len(_text_cache) > 4096:
            _text_cache.popitem(last=False)
    return count


def _sort_tool_results(messages):
    """Sort result slots by the preceding assistant's tool call order (stable)."""
    messages = list(messages)
    order, start = {}, 0
    while start < len(messages):
        message = messages[start]
        if message.get('tool_calls'):
            order = {call['id']: i for i, call in enumerate(message['tool_calls'])}
        if message['role'] not in ('user', 'tool'):
            start += 1
            continue
        end = start + 1
        while end < len(messages) and messages[end]['role'] in ('user', 'tool'):
            end += 1
        if order:
            slots = [i for i in range(start, end) if messages[i].get('tool_call_id') is not None]
            ordered = sorted((messages[i] for i in slots), key=lambda m: order.get(m['tool_call_id'], 0))
            for index, result in zip(slots, ordered):
                messages[index] = result
        start = end
    return messages


def _recipe_json(value):
    # The recipe uses serde_json with preserve_order and Python-style spacing.
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _tool_arguments(raw):
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {'arguments': raw}


def _render(messages, thinking, tools=(), tool_choice='auto', response_schema=None):
    """V4.1 Chat Completions rendering, with explicit template special-token spans."""
    tool_prompt = bool(tools) and tool_choice != 'none'
    if tool_prompt or response_schema is not None:
        if messages[0]['role'] != 'system':
            messages = [{'role': 'system', 'content': ''}, *messages]
    messages = _sort_tool_results(messages)
    parts = []

    def special(text):
        parts.append((text, True))

    def text(value):
        parts.append((value, False))

    def tool_tag(prefix, suffix):
        text(prefix)
        special('｜DSML｜')
        text(suffix)

    def render_calls(calls):
        tool_tag('\n\n<', ' calls>\n')
        for index, call in enumerate(calls):
            if index:
                text('\n')
            function = call['function']
            tool_tag('<', f' invoke name="{function["name"]}">\n')
            for i, (key, value) in enumerate(_tool_arguments(function['arguments']).items()):
                if i:
                    text('\n')
                kind, value = ('true', value) if isinstance(value, str) else ('false', _recipe_json(value))
                tool_tag('<', f' parameter name="{key}" string="{kind}">{value}')
                tool_tag('</', ' parameter>')
            tool_tag('\n</', ' invoke>')
        tool_tag('\n</', ' calls>')

    special('<｜begin▁of▁sentence｜>')
    if thinking or messages[0]['role'] == 'system':
        special('<｜System｜>')
    if thinking:
        text('Reasoning Effort: 75 (range 1-100, the higher the value, the more thorough the reasoning)\n\n')
    for index, message in enumerate(messages):
        role = message['role']
        if role == 'system':
            if index > 0:
                special('<｜System｜>')
            text(message['content'])
            if index == 0 and tool_prompt:
                text('\n\n')
                for i, fragment in enumerate(_INSTRUCTION_MARKERS.split(_TOOL_INSTRUCTIONS)):
                    (special if i % 2 else text)(fragment)
                text('\n'.join(_recipe_json(dict(name=tool['name'], description=tool.get('description') or '',
                    parameters=tool.get('parameters', {}))) for tool in tools))
                text('\n\nYou MUST strictly follow the above defined tool name and parameter schemas to invoke tool calls.\n')
            if index == 0 and response_schema is not None:
                text('\n\n## Response Format:\n\nYou MUST strictly adhere to the following schema to reply:\n')
                text(_recipe_json(response_schema))
        elif role == 'assistant':
            special('<｜Assistant｜>')
            if thinking and index > 0 and tool_prompt:
                special('<think>')
                text(message.get('reasoning_content') or '')
            special('</think>')
            text(message.get('content') or '')
            if message.get('tool_calls'):
                render_calls(message['tool_calls'])
            special('<｜end▁of▁sentence｜>')
        else:
            if index > 0 and messages[index - 1]['role'] in ('user', 'tool'):
                text('\n\n')
            else:
                special('<｜User｜>')
            if role == 'tool':
                text('<tool_result>' + message['content'] + '</tool_result>')
            else:
                text(message['content'])
    special('<｜Assistant｜>')
    special('<think>' if thinking else '</think>')
    if tool_prompt and tool_choice == 'required':
        tool_tag('\n\n<', ' calls>\n')
    return parts


def _encode(parts, plain, special_ids):
    ids, pending = [], []
    for value, is_special in parts:
        if is_special:
            if pending:
                ids.extend(plain.encode(''.join(pending), add_special_tokens=False).ids)
                pending.clear()
            ids.append(special_ids[value])
        else:
            pending.append(value)
    if pending:
        ids.extend(plain.encode(''.join(pending), add_special_tokens=False).ids)
    return ids


def _function_tool(tool):
    if not isinstance(tool, dict) or set(tool) != {'type', 'function'} or tool['type'] != 'function':
        return False
    function = tool['function']
    return (isinstance(function, dict) and not set(function) - {'name', 'description', 'parameters', 'strict'}
        and isinstance(function.get('name'), str) and bool(function['name'])
        and isinstance(function.get('description', ''), str)
        and isinstance(function.get('parameters', {}), dict)
        # Strict schemas are normalized by the upstream request adapter before rendering.
        and function.get('strict', False) is False)


def _function_call(call):
    if not isinstance(call, dict) or set(call) != {'id', 'type', 'function'} or call['type'] != 'function':
        return False
    function = call['function']
    return (isinstance(call['id'], str) and isinstance(function, dict)
        and set(function) == {'name', 'arguments'} and all(isinstance(value, str) for value in function.values()))


def _supported_message(message, production):
    if not isinstance(message, dict):
        return False
    role = message.get('role')
    if role in ('system', 'user') or (role == 'assistant' and not production):
        return set(message) == {'role', 'content'} and isinstance(message['content'], str)
    if production and role == 'assistant':
        calls = message.get('tool_calls', [])
        content = message.get('content')
        return (not set(message) - {'role', 'content', 'tool_calls', 'reasoning_content'}
            and isinstance(calls, list) and all(_function_call(call) for call in calls)
            and (isinstance(content, str) or (content is None and bool(calls)))
            and isinstance(message.get('reasoning_content', ''), str))
    return (production and role == 'tool' and set(message) == {'role', 'content', 'tool_call_id'}
        and isinstance(message['content'], str) and isinstance(message['tool_call_id'], str))


def _response_schema(response_format):
    if response_format == {'type': 'json_object'}:
        return response_format
    if (isinstance(response_format, dict) and set(response_format) == {'type', 'json_schema'}
            and response_format['type'] == 'json_schema'):
        value = response_format['json_schema']
        if (isinstance(value, dict) and not set(value) - {'name', 'description', 'schema', 'strict'}
                and isinstance(value.get('schema'), dict)):
            return value['schema']
    raise ValueError('Unsupported response format')


@lru_cache(maxsize=1)
def _diagnostic_versions():
    return {name: version(name) for name in ('tokenizers', 'langchain-core', 'langchain-openai', 'openai')}


def _count_request(payload, endpoint, *, production, tokenizer_path=None):
    if endpoint.rstrip('/') not in ENDPOINTS:
        return dict(status='unsupported', reason='unsupported_endpoint', count=None, exact=False)
    if payload.get('model') != 'deepseek-flash':
        return dict(status='unsupported', reason='unsupported_model', count=None, exact=False)
    allowed = {'model', 'messages', 'stream', 'max_tokens', 'thinking', 'stream_options'}
    if production:
        allowed |= {'tools', 'tool_choice', 'response_format'}
    if set(payload) - allowed:
        return dict(status='unsupported', reason='unsupported_request_options', count=None, exact=False)
    if 'max_tokens' in payload and (type(payload['max_tokens']) is not int or payload['max_tokens'] <= 0):
        return dict(status='unsupported', reason='unsupported_request_options', count=None, exact=False)
    if type(payload.get('stream', False)) is not bool:
        return dict(status='unsupported', reason='unsupported_request_options', count=None, exact=False)
    if 'stream_options' in payload and (payload.get('stream') is not True
            or not isinstance(payload['stream_options'], dict)
            or set(payload['stream_options']) != {'include_usage'}
            or type(payload['stream_options']['include_usage']) is not bool):
        return dict(status='unsupported', reason='unsupported_request_options', count=None, exact=False)
    if payload.get('thinking', {'type': 'enabled'}) not in ({'type': 'enabled'}, {'type': 'disabled'}):
        return dict(status='unsupported', reason='unsupported_thinking', count=None, exact=False)
    messages = payload.get('messages')
    if (not isinstance(messages, list) or not messages
            or not all(_supported_message(message, production) for message in messages)):
        return dict(status='unsupported', reason='unsupported_messages', count=None, exact=False)
    if any(m['role'] == 'assistant' and (_GROUNDED.search(m.get('content') or '')
            or _GROUNDED.search(m.get('reasoning_content') or '')) for m in messages):
        return dict(status='unsupported', reason='unsupported_assistant_grounding', count=None, exact=False)
    tools = payload.get('tools', [])
    choice = payload.get('tool_choice', 'auto')
    if (not isinstance(tools, list) or not all(_function_tool(tool) for tool in tools)
            or choice not in ('auto', 'none', 'required')):
        return dict(status='unsupported', reason='unsupported_tool_options', count=None, exact=False)
    try:
        try:
            schema = _response_schema(payload['response_format']) if 'response_format' in payload else None
        except ValueError:
            return dict(status='unsupported', reason='unsupported_request_options', count=None, exact=False)
        thinking = payload.get('thinking', {'type': 'enabled'})['type'] == 'enabled'
        # Explicit diagnostic paths remain uncached so the CLI can recheck an asset on disk.
        plain, special_ids, reason = _tokenizer() if tokenizer_path is None else _load_tokenizer(Path(tokenizer_path))
        if reason:
            return dict(status='unavailable', reason=reason, count=None, exact=False)
        parts = _render(messages, thinking, [tool['function'] for tool in tools], choice, schema)
        ids = _encode(parts, plain, special_ids)
        rendered = ''.join(value for value, _ in parts)
        request_hash = digest(payload)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return dict(status='unsupported', reason='unsupported_request_encoding', count=None, exact=False)
    if production:
        return dict(status='supported', count=len(ids), exact=False, request_hash=request_hash,
            rendered_prompt_sha256=hashlib.sha256(rendered.encode('utf-8')).hexdigest(), token_ids_sha256=digest(ids))
    provenance = dict(adapter='deepseek_v41_plain_text_diagnostic_v1', recipe_commit=RECIPE_COMMIT,
        tokenizer_sha256=TOKENIZER_SHA256, local_model='DeepSeek-V4.1-Flash',
        cloud_model=payload['model'], endpoint=endpoint.rstrip('/'), thinking='enabled' if thinking else 'disabled',
        effort='high', message_format='openai_chat_text_v1',
        libraries=dict(_diagnostic_versions()))
    fingerprint = digest(dict(provenance=provenance, request_hash=request_hash))
    return dict(status='supported', count=len(ids), exact=False,
        method=provenance['adapter'], provenance=provenance, diagnostic_fingerprint=fingerprint,
        model_fingerprint=digest(provenance), input_hash=digest(payload['messages']),
        request_hash=request_hash,
        rendered_prompt_sha256=hashlib.sha256(rendered.encode('utf-8')).hexdigest(),
        token_ids_sha256=digest(ids))


def diagnose_request(payload, endpoint, *, tokenizer_path=None):
    return _count_request(payload, endpoint, production=False, tokenizer_path=tokenizer_path)


def count_request(payload, endpoint):
    report = _count_request(payload, endpoint, production=True)
    return {**report, 'method': LOCAL_METHOD}
