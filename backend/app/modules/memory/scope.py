"""Explicit request-to-topic permissions; names alone grant no scope."""
import re

from app.modules.memory import policy


def read_scope(text, topics, current=None, explicit_id=None, *, cleared=False):
    ids, spans = set(), []
    unresolved = False
    named = {}
    for row in topics:
        for name in [row.name, *(row.aliases or [])]:
            if name and len(name) >= 2:
                named.setdefault(name, []).append(row)
    negative = re.compile(r'不要|不用|别|禁止|并非|不是|不能|无需|他说|她说|引用|假设|如果|若是|[“”"「」]')
    affirmative = re.compile(r'比较|对比|查看|回顾|查询|总结|继续|接着|读取|用.*记忆|根据.*记忆')
    all_request = re.compile(r'(?:查看|回顾|查询|总结|比较|对比).{0,12}(?:所有|全部)(?:项目|主题)')
    if explicit_id is not None:
        ids.add(str(explicit_id))
    elif current is not None and not cleared:
        ids.add(str(current.id))
    history = bool(policy.history_intent(text) or re.search(r'历史|回顾', text))
    for match in re.finditer(r'[^。！？!?\n]+', text or ''):
        clause = match.group()
        if not affirmative.search(clause) or negative.search(clause):
            if policy.ambiguous_topic_reference(clause):
                unresolved = True
            continue
        if all_request.search(clause):
            for row in topics:
                if row.status == 'active' or (history and row.status == 'archived'):
                    ids.add(str(row.id))
            spans.append(dict(start=match.start(), end=match.end(), topic_ids=sorted(ids)))
            continue
        resolved = set()
        for name, rows in named.items():
            if name not in clause:
                continue
            unique = {str(row.id): row for row in rows}
            if len(unique) != 1:
                unresolved = True
                continue
            row = next(iter(unique.values()))
            if row.status == 'active' or (history and row.status == 'archived'):
                resolved.add(str(row.id))
        if resolved:
            ids.update(resolved)
            spans.append(dict(start=match.start(), end=match.end(), topic_ids=sorted(resolved)))
    if policy.ambiguous_topic_reference(text) and explicit_id is None:
        ids.clear()
        unresolved = True
    history_ids = sorted(ids) if history else []
    return dict(version=1, allowed_topic_ids=sorted(ids), current_topic_ids=[] if history else sorted(ids),
        history_topic_ids=history_ids, history_item_ids=[],
        scope_status='unresolved' if unresolved else 'resolved',
        scope_origin='explicit_request' if spans else 'current_selection' if ids else 'none',
        request_sha256=policy.sha(text), parser_version='memory_read_scope_v1', evidence=spans)
