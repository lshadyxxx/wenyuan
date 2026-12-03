"""Value normalization and human-readable rendering for memory revisions."""
from __future__ import annotations

import re

from app.modules.memory.policy import bounded_text


def _complete(raw, limit):
    text = _text(raw)
    if len(text.strip()) > limit:
        raise ValueError('oversized_claim')
    return bounded_text(text, limit)


def _text(raw) -> str:
    if isinstance(raw, dict):
        for key in ('text', 'value', 'summary', 'method', 'rule'):
            if isinstance(raw.get(key), str):
                return raw[key]
        return ''
    if isinstance(raw, list):
        return '、'.join(_text(item) for item in raw if _text(item))
    return raw if isinstance(raw, str) else ''


def _list(raw) -> list[str]:
    if isinstance(raw, list):
        return [_complete(item, 200) for item in raw if _text(item)]
    if isinstance(raw, dict):
        for key in ('values', 'items', 'preconditions', 'exceptions'):
            if isinstance(raw.get(key), list):
                return _list(raw[key])
    value = _text(raw)
    return [_complete(value, 200)] if value else []


def normalize_value(definition: dict, raw) -> dict:
    kind = definition.get('value_type', 'text')
    if kind == 'set':
        values = _list(raw)
        return {'values': sorted({value for value in values if value})}
    if kind == 'event':
        summary = _complete(raw, 600)
        occurred = raw.get('occurred_at') if isinstance(raw, dict) else None
        return {'summary': summary, **({'occurred_at': _complete(str(occurred), 40)} if occurred else {})}
    if kind == 'experience':
        if isinstance(raw, dict):
            return {
                'task': _complete(raw.get('task'), 300),
                'method': _complete(raw.get('method') or raw.get('text'), 600),
                'preconditions': _list(raw.get('preconditions') or raw.get('when') or []),
                'exceptions': _list(raw.get('exceptions') or raw.get('except') or []),
            }
        return {'task': '', 'method': _complete(raw, 600), 'preconditions': [], 'exceptions': []}
    if kind == 'rule':
        if isinstance(raw, dict):
            return {'rule': _complete(raw.get('rule') or raw.get('text'), 600),
                    'exceptions': _list(raw.get('exceptions') or [])}
        return {'rule': _complete(raw, 600), 'exceptions': []}
    text = _complete(raw, 600)
    if isinstance(raw, dict) and raw.get('user_reported'):
        return {'text': text, 'user_reported': True}
    return {'text': text}


def value_text(value: dict) -> str:
    if not isinstance(value, dict):
        return ''
    if value.get('redacted'):
        return ''
    if 'values' in value:
        return '、'.join(str(item) for item in value.get('values') or []) or '（空集合）'
    if 'summary' in value:
        return str(value['summary'])
    if 'method' in value:
        method = str(value.get('method') or '')
        task = str(value.get('task') or '')
        pre = '；'.join(value.get('preconditions') or [])
        exc = '；'.join(value.get('exceptions') or [])
        parts = []
        if task:
            parts.append('任务：' + task)
        if method:
            parts.append('方法：' + method)
        if pre:
            parts.append('前提：' + pre)
        if exc:
            parts.append('例外：' + exc)
        return '；'.join(parts)
    if 'rule' in value:
        rule = str(value.get('rule') or '')
        exc = '；'.join(value.get('exceptions') or [])
        return rule + ('（例外：' + exc + '）' if exc else '')
    return str(value.get('text') or '')


def values_equal(left: dict, right: dict) -> bool:
    return normalize_compare(left) == normalize_compare(right)


def normalize_compare(value: dict) -> tuple:
    if not isinstance(value, dict):
        return ('',)
    if 'values' in value:
        return ('set', tuple(sorted(str(item) for item in value.get('values') or [])))
    if 'summary' in value:
        return ('event', re.sub(r'\s+', ' ', str(value.get('summary') or '')).strip())
    if 'method' in value:
        return ('experience', str(value.get('method') or '').strip(),
                tuple(value.get('preconditions') or []), tuple(value.get('exceptions') or []))
    if 'rule' in value:
        return ('rule', str(value.get('rule') or '').strip(), tuple(value.get('exceptions') or []))
    return ('text', re.sub(r'\s+', ' ', str(value.get('text') or '')).strip())


def merge_set(current: dict, incoming: dict, remove: bool = False) -> dict:
    values = set((current.get('values') if isinstance(current, dict) else []) or [])
    incoming_values = set((incoming.get('values') if isinstance(incoming, dict) else []) or [])
    if remove:
        values -= incoming_values
    else:
        values |= incoming_values
    return {'values': sorted(value for value in values if value)}
