"""Message-transaction outbox enqueue and deterministic candidate application."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.models import (
    MemoryAttributeDefinition,
    MemoryConflict,
    MemoryItem,
    MemoryJob,
    MemoryOutbox,
    MemoryProjection,
    MemoryReceipt,
    MemoryRevision,
    MemoryRevisionSupport,
    MemorySource,
    MemorySubject,
    MemoryTopic,
    MemoryTombstone,
)
from app.modules.memory.values import merge_set, normalize_value, value_text, values_equal


def now():
    return datetime.now(UTC)


def _utc(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def _source_seq(message) -> int:
    stamp = _utc(message.created_at) or now()
    return int(stamp.timestamp() * 1_000_000)


def receipt_message(status: str) -> str:
    return {
        'saving': '正在保存到长期记忆。',
        'saved': '已保存到长期记忆。',
        'failed': '未保存到长期记忆。',
        'not_enabled': '长期记忆未开启，本条不会保存；可在个人记忆页开启后再告诉我。',
        'sensitive_rejected': '该内容属于首期不收录的敏感类别，未保存为长期记忆。',
    }.get(status, '')


async def enqueue_question_capture(db, session, user_message, settings) -> MemoryReceipt | None:
    """Called inside the user-message transaction; rollback removes the outbox."""
    if user_message.role != 'user' or not (user_message.content or '').strip():
        return None
    content = user_message.content or ''
    explicit = policy.explicit_remember(content)
    owner_id = session.principal_id
    if owner_id is None:
        return None
    subject = await db.scalar(select(MemorySubject).where(MemorySubject.owner_id == owner_id))
    if not settings.memory_enabled or subject is None or not subject.enabled:
        if not explicit:
            return None
        receipt = MemoryReceipt(owner_id=owner_id, message_id=user_message.id, status='not_enabled',
            error_code='memory_disabled', message=receipt_message('not_enabled'))
        db.add(receipt)
        await db.flush()
        return receipt
    findings = policy.screen_sensitive(content)
    if explicit and findings:
        receipt = MemoryReceipt(owner_id=owner_id, message_id=user_message.id, status='sensitive_rejected',
            error_code=findings[0]['kind'], message=receipt_message('sensitive_rejected'))
        db.add(receipt)
        await db.flush()
        return receipt
    existing = await db.scalar(select(MemorySource).where(MemorySource.message_id == user_message.id))
    if existing is not None:
        job = await db.scalar(select(MemoryJob).where(MemoryJob.source_id == existing.id))
        receipt = await db.scalar(select(MemoryReceipt).where(MemoryReceipt.message_id == user_message.id))
        return receipt
    source = MemorySource(owner_id=owner_id, message_id=user_message.id,
        message_content_hash=policy.sha(content), message_created_at=_utc(user_message.created_at) or now(),
        source_seq=_source_seq(user_message), consent_generation=subject.consent_generation,
        status='eligible')
    db.add(source)
    await db.flush()
    job = MemoryJob(owner_id=owner_id, kind='capture', source_id=source.id, status='queued',
        available_at=now(), consent_generation=subject.consent_generation, explicit=explicit,
        topic_hint_id=session.memory_topic_id,
        idempotency_key='capture:' + str(source.id))
    db.add(job)
    await db.flush()
    db.add(MemoryOutbox(job_id=job.id, dispatch_no=1, available_at=now()))
    receipt = None
    if explicit:
        receipt = MemoryReceipt(owner_id=owner_id, message_id=user_message.id, job_id=job.id,
            status='saving', message=receipt_message('saving'))
        db.add(receipt)
    await db.flush()
    return receipt


def ensure_definition(session: Session, key: str, definition: dict) -> MemoryAttributeDefinition:
    row = session.scalar(select(MemoryAttributeDefinition).where(
        MemoryAttributeDefinition.canonical_key == key))
    if row is None:
        row = MemoryAttributeDefinition(canonical_key=key, display_name=definition['display'],
            value_type=definition.get('value_type', 'text'),
            cardinality=definition.get('cardinality', 'single'),
            scope_kind=definition.get('scope_kind', 'any'),
            update_policy=definition.get('update_policy', 'append'),
            extension=bool(definition.get('extension', False)))
        session.add(row)
        session.flush()
    return row


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
    except (ValueError, TypeError):
        return None


def _topic_for_operation(session: Session, owner_id: UUID, op, message, session_topic_id) -> tuple[MemoryTopic | None, str | None]:
    if op.scope == 'global':
        return None, None
    if op.topic_id:
        topic = session.get(MemoryTopic, op.topic_id)
        if topic is None or topic.owner_id != owner_id or topic.status != 'active':
            return None, 'topic_unavailable'
        return topic, None
    name = policy.normalize_name(op.topic_name or '')
    if name:
        topic = session.scalar(select(MemoryTopic).where(MemoryTopic.owner_id == owner_id,
            MemoryTopic.name == name, MemoryTopic.status == 'active'))
        if topic is not None:
            return topic, None
        if op.new_topic_name or op.explicit_topic:
            new_name = policy.normalize_name(op.new_topic_name or op.topic_name or '')
            if len(new_name) < 2:
                return None, 'topic_name_invalid'
            duplicate = session.scalar(select(MemoryTopic.id).where(MemoryTopic.owner_id == owner_id,
                MemoryTopic.name == new_name))
            if duplicate is not None:
                return None, 'topic_name_taken'
            topic = MemoryTopic(owner_id=owner_id, name=new_name)
            session.add(topic)
            session.flush()
            return topic, None
        return None, 'topic_not_found'
    if op.new_topic_name and op.explicit_topic:
        new_name = policy.normalize_name(op.new_topic_name)
        if len(new_name) < 2:
            return None, 'topic_name_invalid'
        duplicate = session.scalar(select(MemoryTopic.id).where(MemoryTopic.owner_id == owner_id,
            MemoryTopic.name == new_name))
        if duplicate is not None:
            return None, 'topic_name_taken'
        topic = MemoryTopic(owner_id=owner_id, name=new_name)
        session.add(topic)
        session.flush()
        return topic, None
    if session_topic_id:
        topic = session.get(MemoryTopic, session_topic_id)
        if topic is not None and topic.owner_id == owner_id and topic.status == 'active':
            return topic, None
    return None, 'scope_unresolved'


def _qualified_supports(session: Session, revision_id: UUID) -> list:
    """Complete live proof groups, shared by inheritance and projections."""
    from app.modules.memory import evidence
    revision = session.get(MemoryRevision, revision_id)
    if revision is None or revision.redacted:
        return []
    rows = session.execute(select(MemoryRevisionSupport, MemorySource, Message, QASession).join(
        MemorySource, MemorySource.id == MemoryRevisionSupport.source_id).join(
        Message, Message.id == MemorySource.message_id).join(
        QASession, QASession.id == Message.session_id).where(
        MemoryRevisionSupport.revision_id == revision_id,
        MemorySource.status == 'eligible', MemorySource.owner_id == revision.owner_id,
        QASession.principal_id == revision.owner_id, Message.role == 'user',
        MemoryRevisionSupport.quote_redacted.is_(False), QASession.deleted_at.is_(None))).all()
    from app.core.identity import SHARED_WORKSPACE_ID
    item = session.get(MemoryItem, revision.item_id)
    proofs = [(support.evidence_map or evidence.legacy_map(support, source, message, revision,
                attribute_key=item.attribute_key if item else None), message, source)
        for support, source, message, conversation in rows
        if conversation.workspace_id == SHARED_WORKSPACE_ID and source.workspace_id == SHARED_WORKSPACE_ID]
    if not evidence.complete_supports(proofs, revision):
        return []
    return [(source, proof) for proof, message, source in proofs
            if evidence.validated_fields(proof, message.content or '', source.message_content_hash)]


def _current_supports(session: Session, revision_id: UUID) -> int:
    return len(_qualified_supports(session, revision_id))


def _add_support(session: Session, revision: MemoryRevision, source: MemorySource, quote: str,
                 source_text: str, *, evidence_map=None) -> bool:
    if not quote:
        raise ValueError('empty_support_span')
    if evidence_map is not None:
        import copy
        evidence_map = copy.deepcopy(evidence_map)
        requirements = set(evidence_map.get('requirements', []))
        for existing_map in session.scalars(select(MemoryRevisionSupport.evidence_map).where(
                MemoryRevisionSupport.revision_id == revision.id)):
            requirements.update((existing_map or {}).get('requirements', []))
        if requirements:
            evidence_map['requirements'] = sorted(requirements)
    existing = session.scalar(select(MemoryRevisionSupport).where(
        MemoryRevisionSupport.revision_id == revision.id,
        MemoryRevisionSupport.source_id == source.id))
    if existing is not None:
        revision.source_seq_max = max(revision.source_seq_max, source.source_seq)
        if evidence_map is not None:
            import copy
            merged = copy.deepcopy(existing.evidence_map or evidence_map)
            fields = merged.setdefault('fields', [])
            for field in evidence_map['fields']:
                if field not in fields:
                    fields.append(field)
            merged['requirements'] = sorted(set(merged.get('requirements', [])) |
                                             set(evidence_map.get('requirements', [])))
            if merged != existing.evidence_map:
                existing.evidence_map = merged
                spans = [span for field in fields for span in field['spans']]
                existing.span_start = min(span['start'] for span in spans)
                existing.span_end = max(span['end'] for span in spans)
                return True
        return False
    start = source_text.find(quote)
    if evidence_map is not None:
        # New maps use original-message coordinates, never redacted offsets.
        spans = [span for field in evidence_map['fields'] for span in field['spans']]
        start = min(span['start'] for span in spans)
        end = max(span['end'] for span in spans)
    else:
        end = start + len(quote)
    if start < 0:
        raise ValueError('support_span_not_in_source')
    session.add(MemoryRevisionSupport(revision_id=revision.id, source_id=source.id,
        source_seq=source.source_seq, span_start=start, span_end=end,
        span_text=policy.bounded_text(quote, 240), evidence_map=evidence_map))
    revision.source_seq_max = max(revision.source_seq_max, source.source_seq)
    return True


def _new_revision(session: Session, item: MemoryItem, *, value: dict, conditions: list,
                  valid_from: datetime | None, valid_to: datetime | None, assertion_kind: str,
                  source_seq: int, status: str = 'current') -> MemoryRevision:
    previous = session.get(MemoryRevision, item.current_revision_id) if item.current_revision_id else None
    number = (session.scalar(select(func.max(MemoryRevision.revision_no)).where(
        MemoryRevision.item_id == item.id)) or 0) + 1
    revision = MemoryRevision(item_id=item.id, owner_id=item.owner_id, revision_no=number,
        value=value, text_repr=value_text(value), conditions=conditions,
        valid_from=valid_from, valid_to=valid_to, assertion_kind=assertion_kind,
        status=status, supersedes_id=previous.id if previous else None,
        source_seq_max=source_seq, recorded_at=now())
    session.add(revision)
    session.flush()
    return revision


def _identity_for(session: Session, owner_id: UUID, topic_id: UUID | None, key: str,
                  op, source: MemorySource, value: dict) -> tuple[str, str, str]:
    # Model supplied identity text is untrusted context, never the item key.
    identity_key = policy.concept_identity(
        key, op.assertion_kind, value_text(value), source.source_seq)
    signature = policy.scope_signature(list(op.conditions or []),
        _parse_dt(op.valid_from), _parse_dt(op.valid_to))
    return (identity_key,
            policy.identity_hash(owner_id, topic_id, key, identity_key, signature),
            signature)


def _scope_signature_from_stored(scope: dict | None) -> str:
    """Recompute the identity signature for an item created by 0018/0019."""
    scope = scope or {}
    conditions = list(scope.get('conditions') or [])
    return policy.scope_signature(conditions, _parse_dt(scope.get('valid_from')),
                                  _parse_dt(scope.get('valid_to')))


def _compatible_live_item(session: Session, owner_id: UUID, topic_id: UUID | None,
                          key: str, signature: str, identity_key: str,
                          identity_hash: str) -> MemoryItem | None:
    """Find a live item stored under the pre-``concept:`` identity scheme.

    0018 stored names as ``self`` and project attributes as ``project``.
    Matching the canonical attribute, topic and effective/condition signature
    (not the model text) lets a legal correction continue the same concept
    without merging different conditions or event occurrences.
    """
    if not identity_key.startswith('concept:'):
        return None
    candidates = list(session.scalars(select(MemoryItem).where(
        MemoryItem.owner_id == owner_id, MemoryItem.topic_id == topic_id,
        MemoryItem.attribute_key == key, MemoryItem.deleted_at.is_(None)
    ).with_for_update()).all())
    for item in candidates:
        if _scope_signature_from_stored(item.normalized_scope) != signature:
            continue
        collision = session.scalar(select(MemoryItem.id).where(
            MemoryItem.owner_id == owner_id, MemoryItem.identity_hash == identity_hash,
            MemoryItem.deleted_at.is_(None), MemoryItem.id != item.id))
        if collision is None:
            item.identity_key = identity_key
            item.identity_hash = identity_hash
            item.updated_at = now()
        return item
    return None


def _overlaps(left_start, left_end, right_start, right_end) -> bool:
    return (left_start is not None and left_end is not None
            and right_start is not None and right_end is not None
            and left_start < right_end and right_start < left_end)


def _deleted_at_boundary(session: Session, owner_id: UUID, topic_id: UUID | None, key: str,
                         assertion_kind: str, identity_hash: str, source_seq: int, *,
                         source_id: UUID | None = None, span_start: int | None = None,
                         span_end: int | None = None):
    """Return a tombstone blocking this old source, if any.

    The exact identity hash covers unchanged retries.  For single-valued
    concepts the server also matches the canonical attribute and topic at or
    below the deletion source boundary, which covers changed conditions,
    rewritten identity labels and paraphrased values from the same old source.
    Events/experiences use the deleted claim's source span: an overlapping
    rewrite is the same occurrence, while a disjoint span in the same old
    message may be a different occurrence and is preserved.
    """
    exact = session.scalar(select(MemoryTombstone).where(
        MemoryTombstone.owner_id == owner_id,
        MemoryTombstone.identity_hash == identity_hash).order_by(
        MemoryTombstone.source_seq_max.desc()).limit(1))
    if exact is not None and source_seq <= exact.source_seq_max:
        return exact
    if key in ('event.occurred', 'experience.method') or assertion_kind in ('event', 'experience'):
        tombstones = list(session.scalars(select(MemoryTombstone).where(
            MemoryTombstone.owner_id == owner_id,
            MemoryTombstone.attribute_key == key,
            MemoryTombstone.source_seq_max >= source_seq).order_by(
            MemoryTombstone.source_seq_max.desc())).all())
        for tombstone in tombstones:
            spans = list(tombstone.claim_spans or [])
            matching = [row for row in spans
                        if source_id is not None and str(row.get('source_id')) == str(source_id)]
            if matching:
                for row in matching:
                    start = row.get('span_start')
                    end = row.get('span_end')
                    if start is None or end is None:
                        return tombstone
                    if _overlaps(span_start, span_end, start, end):
                        return tombstone
                continue
            if not spans:
                # Legacy tombstone without a recoverable claim span: we cannot
                # prove this old-source candidate is unrelated, so fail closed.
                return tombstone
        return None
    return session.scalar(select(MemoryTombstone).where(
        MemoryTombstone.owner_id == owner_id,
        MemoryTombstone.topic_id == topic_id,
        MemoryTombstone.attribute_key == key,
        MemoryTombstone.source_seq_max >= source_seq).order_by(
        MemoryTombstone.source_seq_max.desc()).limit(1))


def apply_extraction(session: Session, *, settings, job: MemoryJob, source: MemorySource,
                     message, subject: MemorySubject, session_topic_id: UUID | None,
                     operations: list, extracted_text: str, input_units=None) -> dict:
    """Apply validated candidates after the lease/consent recheck.

    The caller owns the transaction and has locked subject, source and job.
    """
    if getattr(message, 'role', None) != 'user':
        return dict(applied=0, supports=0, conflicts=0, touched_topics=[],
            outcomes=[dict(operation=op.action, status='rejected',
                           reason='source_not_user') for op in operations])
    session_topic = session.get(MemoryTopic, session_topic_id) if session_topic_id else None
    if session_topic is not None and (session_topic.owner_id != subject.owner_id
                                      or session_topic.status != 'active'):
        session_topic = None
    known_topic_names = list(session.scalars(select(MemoryTopic.name).where(
        MemoryTopic.owner_id == subject.owner_id,
        MemoryTopic.status != 'deleted')).all())
    outcomes: list[dict] = []
    applied = conflicts = supports = 0
    touched_topics: set[UUID] = set()
    for op in operations:
        if op.action == 'no_capture':
            continue
        quote = (op.quote or '').strip()
        if not quote:
            outcomes.append(dict(operation=op.action, status='rejected', reason='missing_source_span'))
            continue
        if quote not in extracted_text:
            outcomes.append(dict(operation=op.action, status='rejected', reason='quote_not_in_source'))
            continue
        key, definition, extension = policy.normalize_attribute(op.attribute)
        conditions = list(op.conditions or [])
        # Occurrence-scoped deletion barriers do not depend on topic/value
        # identity: check them before semantic rejection so a paraphrase of a
        # deleted event is reported as blocked rather than merely unsupported.
        quote_start = (message.content or '').find(quote) if op.server_unit_id else extracted_text.find(quote)
        if key in ('event.occurred', 'experience.method') or op.assertion_kind in (
                'event', 'experience'):
            early_tombstone = _deleted_at_boundary(
                session, subject.owner_id, op.topic_id, key, op.assertion_kind,
                '__occurrence_scope__', source.source_seq, source_id=source.id,
                span_start=quote_start if quote_start >= 0 else None,
                span_end=quote_start + len(quote) if quote_start >= 0 else None)
            if early_tombstone is not None:
                outcomes.append(dict(operation=op.action, status='rejected',
                                     reason='deleted_source_blocked'))
                continue
        target_topic_name = None
        if op.scope != 'global':
            if op.topic_id:
                hinted = session.get(MemoryTopic, op.topic_id)
                if (hinted is not None and hinted.owner_id == subject.owner_id
                        and hinted.status != 'deleted'):
                    target_topic_name = hinted.name
            else:
                target_topic_name = policy.normalize_name(
                    op.new_topic_name or op.topic_name or '') or None
                if target_topic_name is None and session_topic is not None:
                    target_topic_name = session_topic.name
        supplied_from = _parse_dt(op.valid_from)
        supplied_to = _parse_dt(op.valid_to)
        if op.valid_from and supplied_from is None:
            outcomes.append(dict(operation=op.action, status='rejected',
                                 reason='validity_from_invalid'))
            continue
        if op.valid_to and supplied_to is None:
            outcomes.append(dict(operation=op.action, status='rejected',
                                 reason='validity_to_invalid'))
            continue
        parsed_from, parsed_to, parsed_notes = policy.parse_validity(
            policy.claim_validity_text(extracted_text, quote),
            _utc(message.created_at) or now())
        validity_reason, valid_from, valid_to = policy.verify_validity(
            supplied_from, supplied_to, parsed_from, parsed_to)
        if validity_reason:
            outcomes.append(dict(operation=op.action, status='rejected', reason=validity_reason))
            continue
        try:
            value = normalize_value(definition, op.value)
        except ValueError:
            outcomes.append(dict(operation=op.action, status='rejected', reason='oversized_claim'))
            continue
        text = value_text(value)
        if not text:
            outcomes.append(dict(operation=op.action, status='rejected', reason='empty_value'))
            continue
        non_assertion = policy.non_assertion_reason(
            quote, action=op.action, value_text=text, source_text=extracted_text)
        if non_assertion:
            outcomes.append(dict(operation=op.action, status='rejected', reason=non_assertion))
            continue
        unsupported = policy.support_validation_reason(
            text, quote, conditions, action=op.action, source_text=extracted_text,
            attribute_key=key, target_topic_name=target_topic_name,
            known_topic_names=known_topic_names)
        if unsupported:
            outcomes.append(dict(operation=op.action, status='rejected', reason=unsupported))
            continue
        if extension:
            ensure_definition(session, key, definition)
        if op.scope == 'global' and not policy.attribute_allows_global(key):
            outcomes.append(dict(operation=op.action, status='rejected', reason='scope_global_not_allowed'))
            continue
        topic_row, reason = _topic_for_operation(session, subject.owner_id, op, message, session_topic_id)
        if reason:
            outcomes.append(dict(operation=op.action, status='skipped', reason=reason))
            continue
        if topic_row is not None:
            topic_id = topic_row.id
        else:
            topic_id = None
        if op.scope == 'topic' and topic_id is None:
            outcomes.append(dict(operation=op.action, status='skipped', reason='scope_unresolved'))
            continue
        if not op.server_unit_id:
            conditions.extend(parsed_notes)
        evidence_map = None
        if op.server_unit_id:
            from app.modules.memory.evidence import build_map, EvidenceError
            try:
                evidence_map = build_map(message.content or '', source.message_content_hash,
                    op, value, conditions, units=input_units or [],
                    valid_from=valid_from, valid_to=valid_to)
            except EvidenceError as error:
                outcomes.append(dict(operation=op.action, status='rejected', reason=str(error)))
                continue
        sensitive = policy.screen_sensitive(text)
        if sensitive:
            outcomes.append(dict(operation=op.action, status='rejected', reason='sensitive_value'))
            continue
        identity_key, identity_hash, identity_signature = _identity_for(
            session, subject.owner_id, topic_id, key, op, source, value)
        target = None
        if op.target_item_id:
            target = session.scalar(select(MemoryItem).where(MemoryItem.id == op.target_item_id,
                MemoryItem.owner_id == subject.owner_id).with_for_update())
            if target is None or target.deleted_at is not None:
                outcomes.append(dict(operation=op.action, status='rejected', reason='target_missing'))
                continue
            if target.attribute_key != key or target.topic_id != topic_id:
                outcomes.append(dict(operation=op.action, status='rejected', reason='target_scope_mismatch'))
                continue
        tombstone = _deleted_at_boundary(
            session, subject.owner_id, topic_id, key, op.assertion_kind,
            identity_hash, source.source_seq, source_id=source.id,
            span_start=quote_start if quote_start >= 0 else None,
            span_end=quote_start + len(quote) if quote_start >= 0 else None)
        if tombstone is not None:
            outcomes.append(dict(operation=op.action, status='rejected', reason='deleted_source_blocked'))
            continue
        item = target or session.scalar(select(MemoryItem).where(
            MemoryItem.owner_id == subject.owner_id, MemoryItem.identity_hash == identity_hash,
            MemoryItem.deleted_at.is_(None)).with_for_update())
        if item is None:
            item = _compatible_live_item(session, subject.owner_id, topic_id, key,
                                         identity_signature, identity_key, identity_hash)
        if item is not None and item.deleted_at is not None:
            outcomes.append(dict(operation=op.action, status='rejected', reason='item_deleted'))
            continue
        if item is not None and not item.enabled:
            outcomes.append(dict(operation=op.action, status='skipped', reason='item_disabled'))
            continue
        current = session.get(MemoryRevision, item.current_revision_id) if item and item.current_revision_id else None
        action = op.action
        if action in ('create',) and item is not None:
            if current is not None and values_equal(current.value, value):
                if _add_support(session, current, source, quote, extracted_text, evidence_map=evidence_map):
                    supports += 1
                    outcomes.append(dict(operation=action, status='support_added', item_id=str(item.id)))
                else:
                    outcomes.append(dict(operation=action, status='support_exists', item_id=str(item.id)))
                continue
            if policy.correction_intent(message.content) or op.update_kind == 'correction':
                action = 'correct'
            else:
                action = 'conflict'
        if item is None:
            if action == 'remove_value':
                outcomes.append(dict(operation=action, status='rejected', reason='no_current_revision'))
                continue
            item = MemoryItem(owner_id=subject.owner_id, topic_id=topic_id, attribute_key=key,
                identity_key=identity_key, identity_hash=identity_hash,
                assertion_kind=op.assertion_kind, normalized_scope=dict(
                    conditions=conditions, valid_from=valid_from.isoformat() if valid_from else None,
                    valid_to=valid_to.isoformat() if valid_to else None,
                    attribute_display=definition['display']),
                enabled=True)
            session.add(item)
            session.flush()
            revision = _new_revision(session, item, value=value, conditions=conditions,
                valid_from=valid_from, valid_to=valid_to, assertion_kind=op.assertion_kind,
                source_seq=source.source_seq)
            item.current_revision_id = revision.id
            _add_support(session, revision, source, quote, extracted_text, evidence_map=evidence_map)
            applied += 1
            supports += 1
            outcomes.append(dict(operation=action, status='created', item_id=str(item.id),
                revision_id=str(revision.id), extension=extension))
            if topic_id:
                touched_topics.add(topic_id)
            continue
        if current is not None and source.source_seq < (current.source_seq_max or 0):
            outcomes.append(dict(operation=action, status='rejected', reason='stale_source'))
            continue
        if action == 'add_support':
            if current is not None and values_equal(current.value, value):
                if _add_support(session, current, source, quote, extracted_text, evidence_map=evidence_map):
                    supports += 1
                    outcomes.append(dict(operation=action, status='support_added', item_id=str(item.id)))
                else:
                    outcomes.append(dict(operation=action, status='support_exists', item_id=str(item.id)))
            else:
                outcomes.append(dict(operation=action, status='rejected', reason='support_value_mismatch'))
            continue
        if action in ('add_value', 'remove_value'):
            if current is None:
                outcomes.append(dict(operation=action, status='rejected', reason='no_current_revision'))
                continue
            if 'values' not in current.value or 'values' not in value:
                outcomes.append(dict(operation=action, status='rejected', reason='set_value_required'))
                continue
            if action == 'remove_value' and not policy.removal_intent(quote):
                outcomes.append(dict(operation=action, status='rejected', reason='removal_not_explicit'))
                continue
            merged = merge_set(current.value, value, remove=action == 'remove_value')
            if values_equal(merged, current.value):
                outcomes.append(dict(operation=action, status='unchanged', item_id=str(item.id)))
                continue
            inherited = []
            if evidence_map is not None:
                from app.modules.memory import evidence
                proofs = _qualified_supports(session, current.id)
                if (not proofs or item.invalidated_at is not None or item.conflict_pending
                        or conditions != list(current.conditions or [])
                        or valid_from != current.valid_from or valid_to != current.valid_to):
                    outcomes.append(dict(operation=action, status='rejected', reason='set_base_incomplete'))
                    continue
                try:
                    inherited, evidence_map = evidence.set_support_maps(current.value, merged, value,
                        [(row.id, proof) for row, proof in proofs], evidence_map,
                        message.content or '', quote, remove=action == 'remove_value')
                except evidence.EvidenceError as error:
                    outcomes.append(dict(operation=action, status='rejected', reason=str(error)))
                    continue
            revision = _new_revision(session, item, value=merged, conditions=list(current.conditions or []),
                valid_from=current.valid_from, valid_to=current.valid_to,
                assertion_kind=op.assertion_kind, source_seq=source.source_seq)
            current.status = 'superseded'
            item.current_revision_id = revision.id
            item.version += 1
            item.updated_at = now()
            for source_id, proof in inherited:
                spans = [span for field in proof['fields'] for span in field['spans']]
                inherited_source = session.get(MemorySource, source_id)
                session.add(MemoryRevisionSupport(revision_id=revision.id, source_id=source_id,
                    source_seq=inherited_source.source_seq, evidence_map=proof,
                    span_start=min(span['start'] for span in spans),
                    span_end=max(span['end'] for span in spans), span_text=None))
            session.flush()
            _add_support(session, revision, source, quote, extracted_text, evidence_map=evidence_map)
            applied += 1
            supports += 1
            outcomes.append(dict(operation=action, status='updated', item_id=str(item.id),
                revision_id=str(revision.id)))
            if topic_id:
                touched_topics.add(topic_id)
            continue
        if action == 'correct':
            revision = _new_revision(session, item, value=value, conditions=conditions,
                valid_from=valid_from, valid_to=valid_to, assertion_kind=op.assertion_kind,
                source_seq=source.source_seq)
            if current is not None:
                current.status = 'superseded'
            item.current_revision_id = revision.id
            item.conflict_pending = False
            item.invalidated_at = None
            item.invalidation_reason = None
            item.version += 1
            item.updated_at = now()
            session.execute(select(MemoryConflict).where(MemoryConflict.item_id == item.id,
                MemoryConflict.status == 'pending').with_for_update())
            for conflict in session.scalars(select(MemoryConflict).where(
                    MemoryConflict.item_id == item.id, MemoryConflict.status == 'pending')).all():
                conflict.status = 'resolved'
                conflict.resolved_at = now()
                conflict.resolution_revision_id = revision.id
                conflict.version += 1
            _add_support(session, revision, source, quote, extracted_text, evidence_map=evidence_map)
            applied += 1
            supports += 1
            outcomes.append(dict(operation=action, status='corrected', item_id=str(item.id),
                revision_id=str(revision.id)))
            if topic_id:
                touched_topics.add(topic_id)
            continue
        if action == 'conflict':
            revision = _new_revision(session, item, value=value, conditions=conditions,
                valid_from=valid_from, valid_to=valid_to, assertion_kind=op.assertion_kind,
                source_seq=source.source_seq, status='conflicted')
            _add_support(session, revision, source, quote, extracted_text, evidence_map=evidence_map)
            item.conflict_pending = True
            item.version += 1
            item.updated_at = now()
            conflict = MemoryConflict(owner_id=subject.owner_id, item_id=item.id,
                attribute_key=item.attribute_key,
                revision_ids=[str(current.id) if current else None, str(revision.id)],
                detail=dict(reason='ambiguous_update', source_seq=source.source_seq))
            conflict.revision_ids = [value for value in conflict.revision_ids if value]
            session.add(conflict)
            applied += 1
            conflicts += 1
            outcomes.append(dict(operation=action, status='conflict', item_id=str(item.id),
                conflict_id=str(conflict.id), revision_id=str(revision.id)))
            if topic_id:
                touched_topics.add(topic_id)
            continue
        outcomes.append(dict(operation=action, status='skipped', reason='unhandled'))
    if applied or supports or conflicts:
        subject.revocation_epoch += 1
        subject.updated_at = now()
    for topic_id in touched_topics:
        rebuild_projection(session, subject.owner_id, topic_id)
    return dict(applied=applied, supports=supports, conflicts=conflicts, outcomes=outcomes,
        touched_topics=[str(value) for value in touched_topics])


def rebuild_projection(session: Session, owner_id: UUID, topic_id: UUID) -> None:
    topic = session.get(MemoryTopic, topic_id)
    if topic is None or topic.owner_id != owner_id:
        return
    items = list(session.scalars(select(MemoryItem).where(MemoryItem.owner_id == owner_id,
        MemoryItem.topic_id == topic_id, MemoryItem.deleted_at.is_(None),
        MemoryItem.enabled.is_(True), MemoryItem.conflict_pending.is_(False))
        .order_by(MemoryItem.updated_at.desc()).limit(100)).all())
    revision_ids, rows = [], []
    for item in items:
        revision = session.get(MemoryRevision, item.current_revision_id) if item.current_revision_id else None
        if revision is None or revision.status != 'current' or revision.redacted:
            continue
        if _current_supports(session, revision.id) == 0:
            continue
        if policy.is_future(_utc(revision.valid_from), now()) or policy.is_expired(_utc(revision.valid_to), now()):
            continue
        text = value_text(revision.value)
        if not text:
            continue
        revision_ids.append(str(revision.id))
        rows.append(f'{policy.title_for_attribute(item.attribute_key)}：{policy.bounded_text(text, 200)}')
    content = '\n'.join(rows)[:2000]
    input_hash = policy.sha(policy.canon(dict(revision_ids=sorted(revision_ids), content=content)))
    active = session.scalar(select(MemoryProjection).where(MemoryProjection.owner_id == owner_id,
        MemoryProjection.topic_id == topic_id, MemoryProjection.kind == 'topic_summary',
        MemoryProjection.status == 'active'))
    if not content:
        if active is not None:
            active.status = 'invalidated'
            active.content = ''
            active.revision_ids = []
            active.invalidated_at = now()
            active.updated_at = now()
        return
    if active is None:
        session.add(MemoryProjection(owner_id=owner_id, topic_id=topic_id, status='active',
            revision_ids=sorted(revision_ids), input_hash=input_hash, content=content,
            policy_fingerprint=policy.sha('memory-projection-v1')))
    else:
        active.revision_ids = sorted(revision_ids)
        active.input_hash = input_hash
        active.content = content
        active.updated_at = now()
