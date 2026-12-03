"""Opt-in offline diagnostics; never a provider-exact admission counter."""
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from tokenizers import Tokenizer

from app.integrations.models.chat_budget import digest

TOKENIZER_SHA256 = '81f64d1248a68ce3663e07ab3ee48b851e5df0e32d27cb98e4c9a268151e8d99'
RECIPE_COMMIT = '935817c66f5d6e64838f419692545f06787e485f'
TOKENIZER_PATH = Path(__file__).resolve().parents[3] / 'assets/tokenizers/deepseek-v41/tokenizer.json'


def _encode(messages, tokenizer, thinking):
    """Port of the recipe's plain V4.1 rendering and explicit special ranges."""
    special_ids = {item['content']: item['id'] for item in tokenizer['added_tokens']}
    tokenizer['added_tokens'] = []
    plain = Tokenizer.from_str(json.dumps(tokenizer, ensure_ascii=False))
    parts = []

    def special(text):
        parts.append((text, True))

    def text(value):
        parts.append((value, False))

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
        elif role == 'assistant':
            special('<｜Assistant｜>')
            special('</think>')
            text(message['content'])
            special('<｜end▁of▁sentence｜>')
        else:
            if index > 0 and messages[index - 1]['role'] == 'user':
                text('\n\n')
            else:
                special('<｜User｜>')
            text(message['content'])
    special('<｜Assistant｜>')
    special('<think>' if thinking else '</think>')
    ids, pending = [], ''
    for value, is_special in parts:
        if is_special:
            ids.extend(plain.encode(pending, add_special_tokens=False).ids)
            pending = ''
            ids.append(special_ids[value])
        else:
            pending += value
    ids.extend(plain.encode(pending, add_special_tokens=False).ids)
    return ''.join(value for value, _ in parts), ids


def diagnose_request(payload, endpoint, *, tokenizer_path=None):
    if endpoint.rstrip('/') not in {'https://api.deepseek.com', 'https://api.deepseek.com/v1'}:
        return dict(status='unsupported', reason='unsupported_endpoint', count=None, exact=False)
    if payload.get('model') != 'deepseek-flash':
        return dict(status='unsupported', reason='unsupported_model', count=None, exact=False)
    if set(payload) - {'model', 'messages', 'stream', 'max_tokens', 'thinking', 'stream_options'}:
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
    if not isinstance(payload.get('messages'), list):
        return dict(status='unsupported', reason='unsupported_messages', count=None, exact=False)
    if any(not isinstance(message, dict) or set(message) != {'role', 'content'} or not isinstance(message['content'], str)
            or message['role'] not in ('system', 'user', 'assistant')
            for message in payload['messages']):
        return dict(status='unsupported', reason='unsupported_messages', count=None, exact=False)
    if not payload['messages']:
        return dict(status='unsupported', reason='unsupported_messages', count=None, exact=False)
    grounding = ('<｜ref｜>', '<｜/ref｜>', '<｜box｜>', '<｜/box｜>',
        '<｜point｜>', '<｜/point｜>', '<｜polygon｜>', '<｜/polygon｜>')
    if any(m['role'] == 'assistant' and any(token in m['content'] for token in grounding)
            for m in payload['messages']):
        return dict(status='unsupported', reason='unsupported_assistant_grounding', count=None, exact=False)
    try:
        raw = Path(tokenizer_path or TOKENIZER_PATH).read_bytes()
    except OSError:
        return dict(status='unavailable', reason='tokenizer_unavailable', count=None, exact=False)
    if hashlib.sha256(raw).hexdigest() != TOKENIZER_SHA256:
        return dict(status='unavailable', reason='tokenizer_checksum_mismatch', count=None, exact=False)
    thinking = payload.get('thinking', {'type': 'enabled'})['type'] == 'enabled'
    rendered, ids = _encode(payload['messages'], json.loads(raw), thinking)
    provenance = dict(adapter='deepseek_v41_plain_text_diagnostic_v1', recipe_commit=RECIPE_COMMIT,
        tokenizer_sha256=TOKENIZER_SHA256, local_model='DeepSeek-V4.1-Flash',
        cloud_model=payload['model'], endpoint=endpoint.rstrip('/'), thinking='enabled' if thinking else 'disabled',
        effort='high', message_format='openai_chat_text_v1',
        libraries={name: version(name) for name in ('tokenizers', 'langchain-core', 'langchain-openai', 'openai')})
    fingerprint = digest(dict(provenance=provenance, request_hash=digest(payload)))
    return dict(status='supported', count=len(ids), exact=False,
        method=provenance['adapter'], provenance=provenance, diagnostic_fingerprint=fingerprint,
        model_fingerprint=digest(provenance), input_hash=digest(payload['messages']),
        request_hash=digest(payload),
        rendered_prompt_sha256=hashlib.sha256(rendered.encode('utf-8')).hexdigest(),
        token_ids_sha256=digest(ids))
