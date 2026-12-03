"""Original-message coordinates and complete field support, without body copies."""
from __future__ import annotations

from app.modules.memory import policy

BASIS = 'original_message_codepoints_v1'
REDACTION = 'memory_redaction_v1'
MASK = '【已屏蔽敏感内容】'


class EvidenceError(ValueError):
    pass


def redacted_mapping(text: str):
    """Map each unmodified redacted code point back to the original message."""
    parts, mapping, cursor = [], [], 0
    for finding in policy.screen_sensitive(text):
        start, end = finding['start'], finding['end']
        parts.append(text[cursor:start])
        mapping.extend(range(cursor, start))
        parts.append(MASK)
        mapping.extend([None] * len(MASK))
        cursor = end
    parts.append(text[cursor:])
    mapping.extend(range(cursor, len(text)))
    return ''.join(parts), mapping


def required_fields(value: dict, conditions: list, valid_from=None, valid_to=None) -> dict:
    fields = {}

    def visit(node, path):
        if isinstance(node, dict):
            for key, item in node.items():
                if key in ('user_reported', 'redacted'):
                    continue
                visit(item, path + '/' + key.replace('~', '~0').replace('/', '~1'))
        elif isinstance(node, list):
            for index, item in enumerate(node):
                visit(item, path + '/' + str(index))
        elif isinstance(node, str) and node.strip():
            fields[path] = node
    visit(value, '/value')
    for index, condition in enumerate(conditions):
        fields['/conditions/' + str(index)] = policy._condition_text(condition)
    if valid_from:
        fields['/valid_from'] = valid_from.isoformat() if hasattr(valid_from, 'isoformat') else str(valid_from)
    if valid_to:
        fields['/valid_to'] = valid_to.isoformat() if hasattr(valid_to, 'isoformat') else str(valid_to)
    return fields


def _supported(field_text: str, span_text: str, path: str, *, action='create') -> bool:
    if path in ('/valid_from', '/valid_to'):
        from datetime import UTC, datetime
        try:
            expected = datetime.fromisoformat(field_text.replace('Z', '+00:00'))
            start, end, _ = policy.parse_validity(span_text, datetime.now(UTC))
            actual = start if path == '/valid_from' else end
            return actual is not None and actual == expected
        except (TypeError, ValueError):
            return False
    return (policy._ordered_supported(field_text, span_text)
            and not policy._order_changed(field_text, span_text, span_text)
            and not policy._negation_changed(field_text, span_text, action=action))


def _canonical_path(path: str, raw, value: dict) -> str:
    """Translate only lossless normalization; never infer a missing proof."""
    if isinstance(raw, str) and path == '/value' and value.get('text') == raw.strip():
        return '/value/text'
    if isinstance(raw, dict) and isinstance(raw.get('values'), list) and 'values' in value:
        prefix = '/value/values/'
        if path.startswith(prefix) and path[len(prefix):].isdigit():
            index = int(path[len(prefix):])
            if index < len(raw['values']):
                item = raw['values'][index]
                if isinstance(item, str) and item.strip() in value['values']:
                    return prefix + str(value['values'].index(item.strip()))
    return path


def _require_qualifiers(source: str, value: dict, conditions: list) -> None:
    """Fail closed for explicit scope/exception clauses, not general NL entailment.

    Evidence for a shortened condition may span a whole qualified sentence.
    Substring support alone must not label the omitted exception complete.
    """
    import re
    from app.modules.memory.values import value_text
    represented = [value_text(value), *(policy._condition_text(c) for c in conditions or [])]
    # A separate complete assertion is not governed by another assertion's
    # qualifiers. Only narrow this veto context when a literal value leaf
    # anchors a complete sentence; rewrites/ambiguous links keep the full veto.
    leaves = list(required_fields(value, []).values())
    groups = []
    continuation = re.compile(
        r'^(?:仅|只有|除非|前提|例外|但|不过|如果|若|适用|有效期|不适用|'
        r'(?:这|该|上述)(?:条)?(?:偏好|习惯|规则|要求|约定|做法|方法|条件|限制|说法|陈述)|'
        r'这里(?:说的|指的))')
    for sentence in re.findall(r'[^。！!？?]+[。！!？?]?', source or ''):
        sentence = sentence.strip()
        if groups and (continuation.match(sentence)
                       or (re.search(r'不适用|不用于|除外', sentence)
                           and not re.search(r'我(?:的|日常|常用|使用|习惯|希望|偏好|叫|在)', sentence))
                       or (continuation.match(groups[-1])
                           and not any(leaf and leaf in groups[-1] for leaf in leaves))):
            groups[-1] += '\n' + sentence
        elif sentence:
            groups.append(sentence)
    anchored = [group for group in groups if any(leaf and leaf in group for leaf in leaves)]
    context = '\n'.join(anchored) if anchored else source
    for clause in re.split(r'[，,。；;！!？?\n]', context or ''):
        clause = clause.strip()
        required = None
        scope = re.search(r'(?:只针对|范围限于|仅限于|仅在)(.+?)(?:时适用|适用)?$', clause)
        if scope:
            required = scope.group(1)
        elif re.search(r'不适用|不用于|除外', clause):
            required = clause
        if required and not any(policy._ordered_supported(required, text) for text in represented):
            raise EvidenceError('required_qualifier_dropped')


def build_map(original: str, message_hash: str, op, value: dict, conditions: list,
              *, units: list[dict], valid_from=None, valid_to=None) -> dict:
    if policy.sha(original) != message_hash:
        raise EvidenceError('source_changed')
    redacted, mapping = redacted_mapping(original)
    fields = required_fields(value, conditions, valid_from, valid_to)
    allowed = {unit['unit_id']: unit for unit in units}
    if op.server_unit_id not in allowed:
        raise EvidenceError('unknown_server_unit')
    own_unit = allowed[op.server_unit_id]
    _require_qualifiers(redacted[own_unit['redacted_start']:own_unit['redacted_end']], value, conditions)
    grouped = {}
    for ref in op.field_evidence:
        path = _canonical_path(ref.path, op.value, value)
        unit = allowed.get(ref.unit_id)
        if unit is None or ref.unit_id != op.server_unit_id or path not in fields:
            raise EvidenceError('field_evidence_scope_invalid')
        unit_text = redacted[unit['redacted_start']:unit['redacted_end']]
        start, end = ref.redacted_start, ref.redacted_end
        if start is None or end is None:
            if not ref.quote or unit_text.count(ref.quote) != 1:
                raise EvidenceError('unverifiable_span')
            start = unit_text.index(ref.quote)
            end = start + len(ref.quote)
        if not 0 <= start < end <= len(unit_text):
            raise EvidenceError('unverifiable_span')
        if ref.quote is not None and unit_text[start:end] != ref.quote:
            raise EvidenceError('span_locator_mismatch')
        absolute = unit['redacted_start'] + start
        positions = mapping[absolute:unit['redacted_start'] + end]
        if (not positions or None in positions
                or positions != list(range(positions[0], positions[0] + len(positions)))):
            raise EvidenceError('span_crosses_redaction')
        first, last = positions[0], positions[-1] + 1
        grouped.setdefault(path, []).append(dict(start=first, end=last,
                                                      sha256=policy.sha(original[first:last])))
    result = []
    for path, text in fields.items():
        spans = grouped.get(path, [])
        combined = ' '.join(original[span['start']:span['end']] for span in spans)
        if not spans or not _supported(text, combined, path, action=op.action):
            raise EvidenceError('semantic_incomplete')
        result.append(dict(path=path, spans=spans, coverage='complete'))
    return dict(version=1, basis=BASIS, message_sha256=message_hash,
                redaction_version=REDACTION, fields=result)


def validated_fields(evidence: dict | None, original: str, source_hash: str) -> set[str]:
    """Return structurally and cryptographically valid complete fields only."""
    if (not isinstance(evidence, dict) or evidence.get('version') != 1
            or evidence.get('basis') != BASIS or evidence.get('redaction_version') != REDACTION
            or evidence.get('message_sha256') != source_hash or policy.sha(original) != source_hash):
        return set()
    result = set()
    for field in evidence.get('fields', []):
        spans = field.get('spans', [])
        if field.get('coverage') != 'complete' or not spans:
            continue
        for span in spans:
            start, end = span.get('start'), span.get('end')
            if (type(start) is not int or type(end) is not int
                    or not 0 <= start < end <= len(original)
                    or span.get('sha256') != policy.sha(original[start:end])
                    or policy.screen_sensitive(original[start:end])):
                break
        else:
            result.add(field.get('path'))
    return result


def legacy_map(support, source, message, revision, *, attribute_key=None) -> dict | None:
    """Upgrade only the already recorded literal quote, never nearby history."""
    quote = support.span_text
    original = message.content or ''
    if (support.quote_redacted or not quote or original.count(quote) != 1
            or policy.sha(original) != source.message_content_hash
            or policy.screen_sensitive(quote)):
        return None
    from app.modules.memory.values import value_text
    if policy.support_validation_reason(value_text(revision.value), quote, revision.conditions,
            source_text=original, attribute_key=attribute_key):
        return None
    fields = required_fields(revision.value, revision.conditions or [], revision.valid_from, revision.valid_to)
    # An old supporting fragment cannot certify dates outside that fragment.
    parsed_from, parsed_to, _ = policy.parse_validity(quote, message.created_at)
    if revision.valid_from and parsed_from != revision.valid_from:
        return None
    if revision.valid_to and parsed_to != revision.valid_to:
        return None
    start = original.index(quote)
    if any(not _supported(text, quote, path) for path, text in fields.items()):
        return None
    span = dict(start=start, end=start + len(quote), sha256=policy.sha(quote))
    return dict(version=1, basis=BASIS, message_sha256=source.message_content_hash,
                redaction_version=REDACTION, fields=[dict(path=path, spans=[span], coverage='complete')
                                                  for path in fields])


def complete_supports(rows, revision) -> bool:
    """AND across fields, OR across complete support groups for each field."""
    required = set(required_fields(revision.value, revision.conditions or [],
                                   revision.valid_from, revision.valid_to))
    covered = set()
    for evidence, message, source in rows:
        # Every server-created support of a derived set repeats its immutable
        # requirements. Removing the action's source must not remove the need
        # to prove that action from the surviving fields' support maps.
        required.update((evidence or {}).get('requirements', []))
        valid = validated_fields(evidence, message.content or '', source.message_content_hash)
        # Recheck qualified source spans for pre-guard maps as well. Invalid
        # maps contribute neither evidence nor a false rejection of valid ORs.
        if valid:
            try:
                original = message.content or ''
                contexts = set()
                ranges = _unit_ranges(original)
                for field in evidence.get('fields', []):
                    if field.get('path') not in valid:
                        continue
                    for span in field['spans']:
                        contexts.update((start, end) for start, end in ranges
                                        if start < span['end'] and span['start'] < end)
                for start, end in contexts:
                    # Context only vetoes a narrowed claim; it never supplies
                    # new positive fields or changes recorded proof spans.
                    _require_qualifiers(original[start:end], revision.value, revision.conditions or [])
            except EvidenceError:
                continue
        covered.update(valid)
    return bool(required) and required <= covered


def set_support_maps(old_value, new_value, delta_value, rows, incoming, original, quote, *, remove=False):
    """Remap retained leaves and preserve removal evidence; no copied bodies.

    rows is [(source_id, validated_map)]. The caller has already established
    complete eligibility of the old revision and validated the incoming delta.
    All returned maps carry the same requirements, including action-only maps.
    """
    import copy
    from uuid import uuid4
    old_values, new_values = old_value.get('values', []), new_value.get('values', [])
    requirements = {path for _, proof in rows for path in proof.get('requirements', [])}
    derived = []
    for source_id, proof in rows:
        proof = copy.deepcopy(proof)
        kept = []
        for field in proof['fields']:
            path = field['path']
            if path.startswith('/value/values/'):
                tail = path.removeprefix('/value/values/')
                if not tail.isdigit() or int(tail) >= len(old_values):
                    continue
                value = old_values[int(tail)]
                if value not in new_values:
                    continue
                field['path'] = '/value/values/' + str(new_values.index(value))
            kept.append(field)
        proof['fields'] = kept
        if kept:
            derived.append((source_id, proof))
    incoming = copy.deepcopy(incoming)
    if remove:
        start = original.find(quote)
        if start < 0 or original.count(quote) != 1 or policy.screen_sensitive(quote):
            raise EvidenceError('unverifiable_removal_action')
        action_path = '/mutations/' + str(uuid4())
        requirements.add(action_path)
        incoming['fields'] = [dict(path=action_path, coverage='complete', spans=[dict(
            start=start, end=start + len(quote), sha256=policy.sha(quote))])]
    else:
        # incoming value paths refer to the delta, not the final sorted set.
        for field in incoming['fields']:
            if field['path'].startswith('/value/values/'):
                index = int(field['path'].removeprefix('/value/values/'))
                # build_map already canonicalized against the incoming set.
                value = delta_value['values'][index]
                field['path'] = '/value/values/' + str(new_values.index(value))
    for _, proof in derived:
        proof['requirements'] = sorted(requirements)
    incoming['requirements'] = sorted(requirements)
    return derived, incoming


def support_intervals(support) -> list[dict]:
    result = []
    for field in (support.evidence_map or {}).get('fields', []):
        for span in field.get('spans', []):
            row = dict(span_start=span['start'], span_end=span['end'])
            if row not in result:
                result.append(row)
    if not result and support.span_start is not None and support.span_end is not None:
        result.append(dict(span_start=support.span_start, span_end=support.span_end))
    return result


def _unit_ranges(text: str) -> list[tuple[int, int]]:
    """Shared qualifier grouping for admission and old-proof revalidation."""
    import re
    matches = list(re.finditer(r'[^\n]+(?:\n|$)', text))
    groups = []
    qualifier = re.compile(
        r'^(?:仅|只有|除非|前提|例外|但|不过|如果|若|并且|且|适用|有效期|不适用|'
        r'(?:这|该|上述)(?:条)?(?:偏好|习惯|规则|要求|约定|做法|方法|条件|限制|说法|陈述)|'
        r'这里(?:说的|指的))')
    for match in matches:
        part = match.group().strip()
        if not part:
            continue
        previous = text[groups[-1][0]:groups[-1][1]].strip() if groups else ''
        # A newline is formatting, not proof that a qualifier stopped applying.
        # Join explicit qualifier continuations and unfinished sentences.
        if groups and (qualifier.match(part) or not previous.endswith(('。','！','!','？','?'))
                       or (qualifier.match(previous) and not re.search(r'才|就|那么', previous))):
            groups[-1] = (groups[-1][0], match.end())
        else:
            groups.append((match.start(), match.end()))
    return groups


def make_units(original: str, settings) -> list[dict]:
    """Paragraphs are conservative atomic units; never split a condition chain."""
    redacted, mapping = redacted_mapping(original)
    units = []
    for start, end in _unit_ranges(redacted):
        part = redacted[start:end].strip()
        positions = [p for p in mapping[start:end] if p is not None]
        # Entirely masked input has no releasable source coordinates.
        first = min(positions) if positions else 0
        last = max(positions) + 1 if positions else len(original)
        reason = None
        if end - start > settings.memory_capture_segment_codepoints:
            reason = 'oversized_unit'
        elif (len(units) >= settings.memory_capture_max_segments
              or end > settings.memory_capture_max_input_codepoints):
            reason = 'budget_exceeded'
        only_masked = not part.replace(MASK, '').strip(' \t\r\n。，；;,.')
        units.append(dict(unit_id=f'u{len(units) + 1:03}', start=first, end=last,
            redacted_start=start, redacted_end=end, sha256=policy.sha(original[first:last]),
            status='no_capture' if only_masked else 'not_processed' if reason else 'pending',
            reason='sensitive_content' if only_masked else reason,
            claim_revision_ids=[]))
    return units


def public_units(units: list[dict], original: str) -> list[dict]:
    redacted, _ = redacted_mapping(original)
    return [dict(unit_id=u['unit_id'], text=redacted[u['redacted_start']:u['redacted_end']])
            for u in units]
