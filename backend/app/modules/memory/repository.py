"""Database-backed eligibility.  PostgreSQL is authoritative for every read."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.models import (
    MemoryConflict,
    MemoryItem,
    MemoryProjection,
    MemoryRevision,
    MemoryRevisionSupport,
    MemorySource,
    MemorySubject,
    MemoryTombstone,
    MemoryTopic,
    MemoryUseManifest,
)
from app.modules.memory.values import value_text
from app.modules.memory import evidence
from app.core.identity import SHARED_WORKSPACE_ID


def utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def subject(db: AsyncSession, owner_id: UUID, *, create=False, lock=False) -> MemorySubject:
    query = select(MemorySubject).where(MemorySubject.owner_id == owner_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None and create:
        row = MemorySubject(owner_id=owner_id, enabled=False, consent_generation=0, revocation_epoch=0)
        db.add(row)
        try:
            await db.flush()
        except Exception:
            await db.rollback()
            row = await db.scalar(query.with_for_update())
            if row is None:
                raise
    if row is None:
        raise ApiError(404, 'memory_not_initialized', '个人记忆尚未初始化，请开启后重试。')
    return row


async def lock_subject(db: AsyncSession, owner_id: UUID) -> MemorySubject:
    row = await db.scalar(select(MemorySubject).where(MemorySubject.owner_id == owner_id).with_for_update())
    if row is None:
        row = await subject(db, owner_id, create=True, lock=True)
    return row


async def topic(db: AsyncSession, owner_id: UUID, topic_id: UUID, *, lock=False) -> MemoryTopic:
    query = select(MemoryTopic).where(MemoryTopic.id == topic_id, MemoryTopic.owner_id == owner_id,
                                      MemoryTopic.status != 'deleted')
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ApiError(404, 'memory_topic_not_found', '记忆主题不存在。')
    return row


async def topic_by_name(db: AsyncSession, owner_id: UUID, name: str) -> MemoryTopic | None:
    normalized = policy.normalize_name(name)
    if not normalized:
        return None
    return await db.scalar(select(MemoryTopic).where(MemoryTopic.owner_id == owner_id,
        MemoryTopic.status != 'deleted', MemoryTopic.name == normalized))


async def topics(db: AsyncSession, owner_id: UUID, *, include_deleted=False, lock=False) -> list[MemoryTopic]:
    query = select(MemoryTopic).where(MemoryTopic.owner_id == owner_id)
    if not include_deleted:
        query = query.where(MemoryTopic.status != 'deleted')
    query = query.order_by(MemoryTopic.updated_at.desc())
    if lock:
        query = query.with_for_update()
    return list((await db.scalars(query)).all())


def _tokens(text: str) -> set[str]:
    lowered = (text or '').lower()
    result = set(re.findall(r'[a-z0-9_]{2,}', lowered))
    for run in re.findall(r'[一-鿿]{2,}', lowered):
        result.update(run[index:index + 2] for index in range(len(run) - 1))
        if len(run) <= 8:
            result.add(run)
    return result


def _score(question: str, ref: dict) -> float:
    q = _tokens(question)
    if not q:
        return 0.0
    hay = _tokens(' '.join(str(ref.get(key) or '') for key in (
        'value_text', 'attribute_key', 'attribute_name', 'topic_name', 'conditions_text')))
    overlap = len(q & hay)
    score = overlap * 10.0
    if any(token in (ref.get('topic_name') or '').lower() for token in q):
        score += 8.0
    if any(token in (ref.get('attribute_name') or '').lower() for token in q):
        score += 5.0
    score += min(3.0, max(0.0, (utc(ref.get('recorded_at')).timestamp() if ref.get('recorded_at') else 0) / 10**12))
    return score


async def _support_map(db: AsyncSession, owner_id: UUID, revision_ids: list[UUID]) -> dict[UUID, list[dict]]:
    if not revision_ids:
        return {}
    rows = (await db.execute(
        select(MemoryRevisionSupport, MemorySource, Message, MemoryRevision, MemoryItem.attribute_key).join(MemorySource, MemorySource.id == MemoryRevisionSupport.source_id)
        .join(Message, Message.id == MemorySource.message_id)
        .join(QASession, QASession.id == Message.session_id)
        .join(MemoryRevision, MemoryRevision.id == MemoryRevisionSupport.revision_id)
        .join(MemoryItem, MemoryItem.id == MemoryRevision.item_id)
        .where(MemoryRevisionSupport.revision_id.in_(revision_ids),
               MemorySource.owner_id == owner_id, MemorySource.status == 'eligible',
               MemorySource.workspace_id == SHARED_WORKSPACE_ID,
               MemoryRevision.owner_id == owner_id, QASession.principal_id == owner_id,
               QASession.workspace_id == SHARED_WORKSPACE_ID,
               Message.role == 'user', QASession.deleted_at.is_(None),
               MemoryRevisionSupport.quote_redacted.is_(False))
        .order_by(MemoryRevisionSupport.source_seq)
    )).all()
    result: dict[UUID, list[dict]] = {}
    proof_rows = {}
    for support, source, message, revision, attribute_key in rows:
        if policy.sha(message.content or '') != source.message_content_hash:
            continue
        proof = support.evidence_map or evidence.legacy_map(support, source, message, revision,
                                                         attribute_key=attribute_key)
        if not evidence.validated_fields(proof, message.content or '', source.message_content_hash):
            continue
        proof_rows.setdefault(revision.id, []).append((proof, message, source))
        result.setdefault(support.revision_id, []).append(dict(
            support_id=support.id, source_id=source.id, message_id=source.message_id,
            source_seq=source.source_seq,
            message_created_at=source.message_created_at, status=source.status,
            span_start=support.span_start, span_end=support.span_end,
            quote=None if support.quote_redacted else support.span_text,
            quote_redacted=support.quote_redacted, evidence_map=proof,
            message_sha256=source.message_content_hash))
    revisions = {revision.id: revision for _, _, _, revision, _ in rows}
    return {key: value for key, value in result.items()
            if evidence.complete_supports(proof_rows.get(key, []), revisions[key])}


async def eligible_items(db: AsyncSession, owner_id: UUID, *, topic_ids: list[UUID] | None,
                         include_archived: bool = False, cross_topic: bool = False,
                         history: bool = False, now: datetime | None = None) -> list[dict]:
    """Return current, eligible items with their current revision and supports."""
    from app.modules.accounts.models import Account
    enabled = await db.scalar(select(Account.id).join(MemorySubject,
        MemorySubject.owner_id == Account.id).where(Account.id == owner_id,
            Account.enabled.is_(True), Account.must_change_password.is_(False),
            MemorySubject.enabled.is_(True)))
    if enabled is None:
        return []
    now = now or datetime.now(UTC)
    all_topics = {row.id: row for row in await topics(db, owner_id)}
    query = select(MemoryItem).where(MemoryItem.owner_id == owner_id, MemoryItem.deleted_at.is_(None),
        MemoryItem.workspace_id == SHARED_WORKSPACE_ID, MemoryItem.invalidated_at.is_(None),
        MemoryItem.enabled.is_(True), MemoryItem.conflict_pending.is_(False)).order_by(MemoryItem.updated_at.desc()).limit(500)
    items = list((await db.scalars(query)).all())
    selected: list[MemoryItem] = []
    for item in items:
        if item.topic_id is None:
            if policy.attribute_allows_global(item.attribute_key):
                selected.append(item)
            continue
        owner_topic = all_topics.get(item.topic_id)
        if owner_topic is None or owner_topic.status == 'deleted':
            continue
        if cross_topic:
            if owner_topic.status == 'active' or include_archived:
                selected.append(item)
        elif topic_ids is not None and item.topic_id in topic_ids:
            if owner_topic.status == 'active' or include_archived:
                selected.append(item)
    revision_ids = [item.current_revision_id for item in selected if item.current_revision_id]
    revisions = {row.id: row for row in (await db.scalars(
        select(MemoryRevision).where(MemoryRevision.id.in_(revision_ids)))).all()} if revision_ids else {}
    supports = await _support_map(db, owner_id, list(revisions))
    result = []
    for item in selected:
        revision = revisions.get(item.current_revision_id)
        if (revision is None or revision.status != 'current' or revision.redacted
                or revision.item_id != item.id or revision.owner_id != owner_id):
            continue
        if policy.is_future(utc(revision.valid_from), now):
            continue
        if not history and policy.is_expired(utc(revision.valid_to), now):
            continue
        if not supports.get(revision.id):
            continue
        topic_row = all_topics.get(item.topic_id) if item.topic_id else None
        value = value_text(revision.value)
        conditions = revision.conditions or []
        result.append(dict(
            item_id=item.id, revision_id=revision.id, revision_no=revision.revision_no,
            topic_id=item.topic_id, topic_name=topic_row.name if topic_row else None,
            topic_status=topic_row.status if topic_row else 'global',
            attribute_key=item.attribute_key, attribute_name=policy.title_for_attribute(item.attribute_key),
            assertion_kind=revision.assertion_kind or item.assertion_kind, value=revision.value,
            value_text=value, conditions=conditions,
            conditions_text='; '.join(policy.canon(item)[:300] if isinstance(item, dict) else str(item)[:300]
                                      for item in conditions),
            valid_from=revision.valid_from, valid_to=revision.valid_to,
            recorded_at=revision.recorded_at, source_count=len(supports[revision.id]),
            sources=supports[revision.id], mode='historical' if history else 'current',
            conflict_pending=item.conflict_pending))
    return result


async def history_revisions(db: AsyncSession, owner_id: UUID, item_id: UUID,
                            now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    from app.modules.accounts.models import Account
    enabled = await db.scalar(select(Account.id).join(MemorySubject,
        MemorySubject.owner_id == Account.id).where(Account.id == owner_id,
            Account.enabled.is_(True), Account.must_change_password.is_(False),
            MemorySubject.enabled.is_(True)))
    if enabled is None:
        return []
    item = await db.get(MemoryItem, item_id)
    if (item is None or item.owner_id != owner_id or item.deleted_at is not None
            or not item.enabled or item.invalidated_at is not None or item.conflict_pending
            or item.workspace_id != SHARED_WORKSPACE_ID):
        return []
    revisions = list((await db.scalars(select(MemoryRevision).where(
        MemoryRevision.item_id == item_id, MemoryRevision.redacted.is_(False))
        .order_by(MemoryRevision.revision_no.desc()).limit(20))).all())
    supports = await _support_map(db, owner_id, [row.id for row in revisions])
    topic_row = await db.get(MemoryTopic, item.topic_id) if item.topic_id else None
    if item.topic_id and (not topic_row or topic_row.owner_id != owner_id or topic_row.status == 'deleted'):
        return []
    result = []
    for revision in revisions:
        if revision.owner_id != owner_id or revision.status not in ('current', 'superseded'):
            continue
        if not supports.get(revision.id):
            continue
        if policy.is_future(utc(revision.valid_from), now):
            continue
        result.append(dict(
            item_id=item.id, revision_id=revision.id, revision_no=revision.revision_no,
            topic_id=item.topic_id, topic_name=topic_row.name if topic_row else None,
            topic_status=topic_row.status if topic_row else 'global',
            attribute_key=item.attribute_key, attribute_name=policy.title_for_attribute(item.attribute_key),
            assertion_kind=revision.assertion_kind or item.assertion_kind, value=revision.value,
            value_text=value_text(revision.value), conditions=revision.conditions or [],
            conditions_text='; '.join(str(value)[:300] for value in (revision.conditions or [])),
            valid_from=revision.valid_from, valid_to=revision.valid_to,
            recorded_at=revision.recorded_at, source_count=len(supports[revision.id]),
            sources=supports[revision.id], mode='historical' if revision.status != 'current' else 'current',
            revision_status=revision.status))
    return result


async def eligible_projection(db: AsyncSession, owner_id: UUID, topic_id: UUID) -> dict | None:
    row = await db.scalar(select(MemoryProjection).where(MemoryProjection.owner_id == owner_id,
        MemoryProjection.topic_id == topic_id, MemoryProjection.kind == 'topic_summary',
        MemoryProjection.status == 'active'))
    if row is None or not row.content or not row.revision_ids:
        return None
    items = await eligible_items(db, owner_id, topic_ids=[topic_id])
    current = {str(item['revision_id']) for item in items}
    if set(str(value) for value in row.revision_ids) != current:
        return None
    return dict(id=row.id, content=row.content, revision_ids=list(row.revision_ids),
                items=items, updated_at=row.updated_at)


async def _legacy_tombstone_sources(db: AsyncSession, tombstones) -> dict:
    """Recover the source ids of pre-0020 tombstones without claim spans.

    Deletion erases revision/support text and coordinates, but the support
    rows keep ``source_id``; those rows are the only non-body evidence of
    which old message a deleted item came from.  That is enough to fail
    closed on expansion, because the exact span is unknown.
    """
    item_ids = [tombstone.item_id for tombstone in tombstones if not tombstone.claim_spans]
    if not item_ids:
        return {}
    rows = (await db.execute(
        select(MemoryRevision.item_id, MemoryRevisionSupport.source_id)
        .join(MemoryRevisionSupport, MemoryRevisionSupport.revision_id == MemoryRevision.id)
        .where(MemoryRevision.item_id.in_(item_ids)))).all()
    mapping = {}
    for item_id, source_id in rows:
        mapping.setdefault(item_id, set()).add(source_id)
    return mapping


def _claim_eligible(item: MemoryItem, revision: MemoryRevision, topic_row: MemoryTopic | None,
                    *, topic_id: UUID | None, cross_topic: bool, history: bool,
                    now: datetime) -> bool:
    """Apply the same recall eligibility to a claim inside an excerpt window.

    The anchor revision was already selected by the caller; this gate covers
    *neighbouring* text of the same source message.  Owner/source/session
    checks are done by the caller.  Disabled, deleted, conflicted, future,
    archived (unless history), out-of-scope-topic and non-global claims are
    not eligible to travel into the prompt as context.
    """
    if (item.deleted_at is not None or not item.enabled or item.conflict_pending
            or item.invalidated_at is not None or item.workspace_id != SHARED_WORKSPACE_ID):
        return False
    if revision is None or revision.redacted:
        return False
    if policy.is_future(utc(revision.valid_from), now):
        return False
    if not history and policy.is_expired(utc(revision.valid_to), now):
        return False
    if item.topic_id is None:
        return policy.attribute_allows_global(item.attribute_key)
    if topic_row is None or topic_row.status == 'deleted':
        return False
    if topic_row.status == 'archived' and not history:
        return False
    if cross_topic:
        return topic_row.status in ('active', 'archived')
    return topic_id is not None and item.topic_id == topic_id


async def _claim_intervals(db: AsyncSession, owner_id: UUID, source_ids: list[UUID], *,
                           topic_id: UUID | None, cross_topic: bool, history: bool,
                           now: datetime,
                           known_tombstone_items: set) -> tuple[dict, set]:
    """Return ineligible claim spans per source and sources that cannot be scanned.

    A source is blocked when an ineligible claim in that same message has no
    recoverable coordinates: trimming would be a guess.  Deleted claims are
    handled separately from their non-body tombstone coordinates; a deleted
    item without such a record also blocks the source.
    """
    if not source_ids:
        return {}, set()
    rows = (await db.execute(
        select(MemoryRevisionSupport, MemoryRevision, MemoryItem, MemoryTopic)
        .join(MemoryRevision, MemoryRevision.id == MemoryRevisionSupport.revision_id)
        .join(MemoryItem, MemoryItem.id == MemoryRevision.item_id)
        .outerjoin(MemoryTopic, MemoryTopic.id == MemoryItem.topic_id)
        .where(MemoryRevisionSupport.source_id.in_(source_ids),
               MemoryItem.owner_id == owner_id)
    )).all()
    intervals: dict = {}
    blocked: set = set()
    for support, revision, item, topic_row in rows:
        deleted = item.deleted_at is not None or revision.redacted
        if deleted:
            # The deletion barrier already has non-body coordinates.  If even
            # that record is absent the source cannot be shown safely.
            if item.id not in known_tombstone_items:
                blocked.add(support.source_id)
            continue
        if _claim_eligible(item, revision, topic_row, topic_id=topic_id,
                           cross_topic=cross_topic, history=history, now=now):
            continue
        if support.evidence_map is None:
            # Old redacted coordinates are not original-message proof.
            blocked.add(support.source_id)
            continue
        if support.span_start is None or support.span_end is None:
            blocked.add(support.source_id)
            continue
        intervals.setdefault(support.source_id, []).extend(
            (span['span_start'], span['span_end']) for span in evidence.support_intervals(support))
    return intervals, blocked


def _legacy_source_blocked(tombstone: MemoryTombstone, source: MemorySource,
                           legacy_sources: dict) -> bool:
    """Fail closed for a pre-0020 tombstone without coordinates.

    Surviving support rows prove which old source the deleted item came from;
    those sources are blocked and other sources stay usable.  Once cleanup has
    physically removed those rows, ``claim_spans == []`` means "unknown", not
    "nothing deleted".  The tombstone's ``source_seq_max`` then bounds the
    uncertainty: sources at or below that boundary may be the deleted source,
    newer sources are provably unaffected.  A zero boundary blocks all.
    """
    mapped = legacy_sources.get(tombstone.item_id)
    if mapped:
        return source.id in mapped
    boundary = int(tombstone.source_seq_max or 0)
    return boundary <= 0 or int(source.source_seq) <= boundary


def _trim_window(intervals, support, start, end):
    """Trim an expansion window around ineligible claims of the same source."""
    target_start, target_end = support.span_start, support.span_end
    for deleted_start, deleted_end in intervals:
        if deleted_end <= target_start:
            start = max(start, deleted_end)
        elif deleted_start >= target_end:
            end = min(end, deleted_start)
        else:
            return None
    if start > target_start or end < target_end or start >= end:
        return None
    return start, end


def _other_topic_names(topics, target_name: str | None) -> list[str]:
    names = set()
    for row in topics:
        for name in [row.name, *(row.aliases or [])]:
            name = (name or '').strip()
            if name and name != target_name and len(name) >= 2:
                names.add(name)
    return sorted(names)


def _scope_window(content: str, start: int, end: int, other_names: list[str]):
    """Return a clause-scoped excerpt window and any scope gap.

    The anchor claim's own clause must not mention another known topic.  An
    immediately adjacent reason clause ("因为…", "由于…") is included because
    it is explicitly connected to the claim.  Any adjacent clause that mentions
    another topic is omitted and reported; a reason clause with another topic
    is never carried into the prompt.
    """
    left, right = policy.clause_bounds(content, start, end)
    if other_names and any(name in content[left:right] for name in other_names):
        return None, None, None, 'excerpt_scope_unresolved'
    window_left, window_right = left, right
    limited = None
    previous = policy.adjacent_clause(content, left, right, -1)
    if previous is not None:
        text = content[previous[0]:previous[1]]
        if policy.is_reason_clause(text):
            if other_names and any(name in text for name in other_names):
                limited = 'neighbor_scope_omitted'
            else:
                window_left = previous[0]
        elif other_names and any(name in text for name in other_names):
            limited = 'neighbor_scope_omitted'
    following = policy.adjacent_clause(content, left, right, 1)
    if following is not None:
        text = content[following[0]:following[1]]
        if policy.is_reason_clause(text):
            if other_names and any(name in text for name in other_names):
                limited = 'neighbor_scope_omitted'
            else:
                window_right = following[1]
        elif other_names and any(name in text for name in other_names):
            limited = 'neighbor_scope_omitted'
    # The clause after an included reason can belong to another topic.  It is
    # outside the verified window; report the omission but do not widen.
    for neighbour in (policy.adjacent_clause(content, window_left, window_right, -1),
                      policy.adjacent_clause(content, window_left, window_right, 1)):
        if neighbour is None:
            continue
        text = content[neighbour[0]:neighbour[1]]
        if other_names and any(name in text for name in other_names):
            limited = 'neighbor_scope_omitted'
    return window_left, window_right, limited, None


def _ranges_overlap(start: int, end: int, other_start: int, other_end: int) -> bool:
    return start < other_end and other_start < end


async def excerpt_deletion_mask(db: AsyncSession, owner_id: UUID, source: MemorySource,
                                start: int, end: int) -> str | None:
    """Return a deletion reason when the stored excerpt must be masked.

    The manifest stores the send-time text identity (offsets + hash), not the
    prompt body.  A later deletion masks the stored range through its non-body
    tombstone coordinates; an unknown legacy boundary masks conservatively.
    Disabling an item is not deletion, so it cannot rewrite what was sent.
    """
    tombstones = list((await db.scalars(
        select(MemoryTombstone).where(MemoryTombstone.owner_id == owner_id))).all())
    legacy_sources = await _legacy_tombstone_sources(db, tombstones)
    for tombstone in tombstones:
        spans = list(tombstone.claim_spans or [])
        if not spans:
            if _legacy_source_blocked(tombstone, source, legacy_sources):
                return 'legacy_source_unknown'
            continue
        for claim in spans:
            if str(claim.get('source_id')) != str(source.id):
                continue
            claim_start = claim.get('span_start')
            claim_end = claim.get('span_end')
            if claim_start is None or claim_end is None:
                return 'claim_coordinates_unknown'
            if _ranges_overlap(start, end, int(claim_start), int(claim_end)):
                return 'claim_deleted'
    known_tombstone_items = {tombstone.item_id for tombstone in tombstones}
    rows = (await db.execute(
        select(MemoryRevisionSupport, MemoryRevision, MemoryItem)
        .join(MemoryRevision, MemoryRevision.id == MemoryRevisionSupport.revision_id)
        .join(MemoryItem, MemoryItem.id == MemoryRevision.item_id)
        .where(MemoryRevisionSupport.source_id == source.id,
               MemoryItem.owner_id == owner_id))).all()
    for support, revision, item in rows:
        # A normal deletion has a tombstone with coordinates; its support rows
        # are redacted with null coordinates by design.  Only an item deleted
        # without such a record needs this additional fail-closed check.
        if item.id in known_tombstone_items:
            continue
        if item.deleted_at is None and not revision.redacted:
            continue
        if support.span_start is None or support.span_end is None:
            return 'claim_coordinates_unknown'
        if _ranges_overlap(start, end, int(support.span_start), int(support.span_end)):
            return 'claim_deleted'
    return None


async def source_excerpts(db: AsyncSession, owner_id: UUID, revision_ids: list[UUID],
                          *, limit: int = 3, topic_id: UUID | None = None,
                          cross_topic: bool = False, history: bool = True,
                          now: datetime | None = None,
                          report: dict | None = None) -> list[dict]:
    """Read bounded, owner-eligible source text around a verified support span.

    This is source expansion for a reason gap, not a second recall path.  The
    actual expanded window -- not only its anchor revision -- is checked:
    owner/source/session eligibility, topic scope, cross-topic authorization,
    disabled/deleted/conflicted state, archived history policy, expiry and
    deletion coordinates all apply to every claim the window would carry.
    When scope cannot be proven the source is skipped rather than widened.
    Sensitive spans are redacted.
    """
    if report is not None:
        report.setdefault('blocked_sources', [])
        report.setdefault('limited_sources', [])
    if not revision_ids or limit <= 0:
        return []
    live_supports = await _support_map(db, owner_id, revision_ids)
    rows = (await db.execute(
        select(MemoryRevisionSupport, MemorySource, Message, MemoryRevision)
        .join(MemorySource, MemorySource.id == MemoryRevisionSupport.source_id)
        .join(Message, Message.id == MemorySource.message_id)
        .join(QASession, QASession.id == Message.session_id)
        .join(MemoryRevision, MemoryRevision.id == MemoryRevisionSupport.revision_id)
        .where(MemoryRevisionSupport.revision_id.in_(revision_ids),
               MemorySource.owner_id == owner_id, MemorySource.status == 'eligible',
               MemorySource.workspace_id == SHARED_WORKSPACE_ID,
               QASession.principal_id == owner_id, QASession.workspace_id == SHARED_WORKSPACE_ID,
               MemoryRevision.owner_id == owner_id,
               Message.role == 'user', QASession.deleted_at.is_(None),
               MemoryRevision.redacted.is_(False))
        .order_by(MemoryRevisionSupport.source_seq.desc())
    )).all()
    if not rows:
        return []
    now = now or datetime.now(UTC)
    topic_rows = list((await db.scalars(select(MemoryTopic).where(
        MemoryTopic.owner_id == owner_id, MemoryTopic.status != 'deleted'))).all())
    target_name = None
    if topic_id is not None:
        target_name = next((row.name for row in topic_rows if row.id == topic_id), None)
    other_names = ([] if cross_topic or topic_id is None
                   else _other_topic_names(topic_rows, target_name))
    sources_by_id = {source.id: source for _, source, _, _ in rows}
    source_ids = set(sources_by_id)
    tombstones = list((await db.scalars(
        select(MemoryTombstone).where(MemoryTombstone.owner_id == owner_id))).all())
    legacy_sources = await _legacy_tombstone_sources(db, tombstones)
    known_tombstone_items = {tombstone.item_id for tombstone in tombstones}
    intervals, blocked = await _claim_intervals(
        db, owner_id, list(source_ids), topic_id=topic_id, cross_topic=cross_topic,
        history=history, now=now, known_tombstone_items=known_tombstone_items)
    blocked_reasons: dict = {source_id: 'claim_coordinates_unknown'
                             for source_id in blocked}
    for tombstone in tombstones:
        if tombstone.claim_spans:
            for claim in tombstone.claim_spans:
                try:
                    claim_source = UUID(str(claim.get('source_id')))
                except (TypeError, ValueError):
                    continue
                if claim_source not in source_ids:
                    continue
                if claim.get('span_start') is None or claim.get('span_end') is None:
                    blocked.add(claim_source)
                    blocked_reasons[claim_source] = 'claim_coordinates_unknown'
                    continue
                intervals.setdefault(claim_source, []).append(
                    (int(claim['span_start']), int(claim['span_end'])))
        else:
            for source in sources_by_id.values():
                if _legacy_source_blocked(tombstone, source, legacy_sources):
                    blocked.add(source.id)
                    blocked_reasons.setdefault(source.id, 'legacy_source_unknown')
    output, seen = [], set()
    for support, source, message, revision in rows:
        qualified = next((row for row in live_supports.get(revision.id, [])
                          if row['support_id'] == support.id), None)
        if qualified is None:
            continue
        # Legacy coordinates may have been counted on a redacted string. Use
        # only the verified original-message map, never those old integers.
        from types import SimpleNamespace
        spans = [span for field in qualified['evidence_map']['fields'] for span in field['spans']]
        support = SimpleNamespace(span_start=min(s['start'] for s in spans),
            span_end=max(s['end'] for s in spans), quote_redacted=False, span_text=qualified['quote'])
        if source.id in blocked:
            if report is not None:
                entry = dict(source_id=str(source.id),
                             reason=blocked_reasons.get(source.id, 'source_unknown'))
                if entry not in report['blocked_sources']:
                    report['blocked_sources'].append(entry)
            continue
        if support.quote_redacted or not support.span_text:
            continue
        content = message.content or ''
        if support.span_start is None or support.span_end is None:
            # Without the anchor's coordinates no verified window exists; do
            # not fall back to the whole message.
            blocked.add(source.id)
            blocked_reasons[source.id] = 'claim_coordinates_unknown'
            if report is not None:
                entry = dict(source_id=str(source.id), reason='claim_coordinates_unknown')
                if entry not in report['blocked_sources']:
                    report['blocked_sources'].append(entry)
            continue
        start, end, limited, scope_reason = _scope_window(
            content, int(support.span_start), int(support.span_end), other_names)
        if scope_reason is not None:
            blocked.add(source.id)
            blocked_reasons[source.id] = scope_reason
            if report is not None:
                entry = dict(source_id=str(source.id), reason=scope_reason)
                if entry not in report['blocked_sources']:
                    report['blocked_sources'].append(entry)
            continue
        window = _trim_window(intervals.get(source.id, ()), support, start, end)
        if window is None:
            blocked.add(source.id)
            blocked_reasons[source.id] = 'claim_overlap_unresolved'
            if report is not None:
                entry = dict(source_id=str(source.id), reason='claim_overlap_unresolved')
                if entry not in report['blocked_sources']:
                    report['blocked_sources'].append(entry)
            continue
        start, end = window
        excerpt = content[start:end]
        if limited and report is not None:
            entry = dict(source_id=str(source.id), reason=limited)
            if entry not in report['limited_sources']:
                report['limited_sources'].append(entry)
        excerpt = policy.redact_sensitive(excerpt)[0]
        excerpt = policy.bounded_text(excerpt, 320)
        if not excerpt:
            continue
        key = (str(source.id), excerpt)
        if key in seen:
            continue
        seen.add(key)
        output.append(dict(item_id=revision.item_id, revision_id=revision.id,
            source_id=source.id, message_id=source.message_id,
            source_seq=source.source_seq, excerpt=excerpt,
            excerpt_start=int(start), excerpt_end=int(end),
            excerpt_hash=policy.sha(excerpt),
            span_start=support.span_start, span_end=support.span_end))
        if len(output) >= limit:
            break
    return output


async def resolve_question_topic(db: AsyncSession, owner_id: UUID, session: QASession,
                                 text: str, explicit_id: UUID | None, clear: bool) -> dict:
    """Resolve the run topic without silently guessing an ambiguous reference."""
    if clear and explicit_id is not None:
        raise ApiError(422, 'memory_topic_conflict', '不能同时选择并清除记忆主题。')
    if explicit_id is not None:
        row = await topic(db, owner_id, explicit_id)
        if row.status == 'archived':
            session.memory_topic_id = row.id
            return dict(topic=row, unresolved=False, reason='archived', auto=False)
        session.memory_topic_id = row.id
        return dict(topic=row, unresolved=False, reason=None, auto=False)
    if clear:
        session.memory_topic_id = None
        return dict(topic=None, unresolved=False, reason='cleared', auto=False)
    hinted = None
    all_topics = [row for row in await topics(db, owner_id) if row.status in ('active', 'archived')]
    from app.modules.memory.scope import read_scope
    requested = read_scope(text, all_topics)
    matches = [row for row in all_topics if str(row.id) in requested['allowed_topic_ids']]
    if len(matches) == 1:
        hinted = matches[0]
        # Natural-language scope is per turn, never a permanent session switch.
        return dict(topic=hinted, unresolved=False, reason='explicit_request', auto=True)
    if len(matches) > 1:
        return dict(topic=None, unresolved=False, reason='explicit_multi_topic', auto=False)
    if policy.ambiguous_topic_reference(text):
        # "上次那个" can point at any prior topic even when the session has a
        # current one; never silently resolve it from recency or the default.
        return dict(topic=None, unresolved=True, reason='ambiguous_topic', auto=False)
    current = None
    if session.memory_topic_id:
        current = await db.scalar(select(MemoryTopic).where(MemoryTopic.id == session.memory_topic_id,
            MemoryTopic.owner_id == owner_id, MemoryTopic.status != 'deleted'))
        if current is None:
            session.memory_topic_id = None
    if current is not None:
        return dict(topic=current, unresolved=False, reason=None, auto=False)
    return dict(topic=None, unresolved=False, reason=None, auto=False)


async def run_manifests(db: AsyncSession, owner_id: UUID, run_id: UUID) -> list[MemoryUseManifest]:
    return list((await db.scalars(select(MemoryUseManifest).where(
        MemoryUseManifest.owner_id == owner_id, MemoryUseManifest.run_id == run_id)
        .order_by(MemoryUseManifest.created_at))).all())


async def conflicts(db: AsyncSession, owner_id: UUID, status: str | None = None) -> list[MemoryConflict]:
    query = select(MemoryConflict).where(MemoryConflict.owner_id == owner_id)
    if status:
        query = query.where(MemoryConflict.status == status)
    return list((await db.scalars(query.order_by(MemoryConflict.created_at.desc()).limit(200))).all())
