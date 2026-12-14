"""Public memory operations shared by HTTP, QA and conversation lifecycle."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy, repository
from app.modules.memory.models import (
    MemoryCleanupComponent,
    MemoryConflict,
    MemoryDeletion,
    MemoryItem,
    MemoryJob,
    MemoryOutbox,
    MemoryProjection,
    MemoryReceipt,
    MemoryRevision,
    MemoryRevisionSupport,
    MemorySource,
    MemorySubject,
    MemoryTombstone,
    MemoryTopic,
    MemoryUseManifest,
)
from app.modules.memory.values import value_text

COMPONENTS = ('revision_text', 'support_quotes', 'derived_projections', 'manifests',
              'source_cache', 'item_identity', 'tombstone_metadata')
LIVE_JOB_STATUSES = ('queued', 'running')


def now():
    return datetime.now(UTC)


def _utc(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


async def _bump(subject: MemorySubject) -> None:
    subject.revocation_epoch += 1
    subject.updated_at = now()


async def settings_view(db: AsyncSession, owner_id: UUID) -> dict:
    row = await repository.subject(db, owner_id, create=True)
    await db.commit()
    await db.refresh(row)
    return dict(enabled=row.enabled, consent_generation=row.consent_generation,
        revocation_epoch=row.revocation_epoch, updated_at=row.updated_at)


async def patch_settings(db: AsyncSession, owner_id: UUID, enabled: bool, expected_generation: int) -> dict:
    # Lock order: Job before Subject.  Capture workers hold Job -> Subject
    # while applying; taking Subject first here would create a cycle.  The
    # unlocked read only decides whether the Job lock is needed.
    subject = await db.scalar(select(MemorySubject).where(MemorySubject.owner_id == owner_id))
    if subject is None:
        subject = await repository.lock_subject(db, owner_id)
        if subject.consent_generation != expected_generation:
            raise ApiError(409, 'memory_generation_conflict', '记忆开关已被其他页面更新，请刷新后重试。')
    jobs = []
    if subject.enabled and not enabled:
        jobs = list((await db.scalars(select(MemoryJob).where(
            MemoryJob.owner_id == owner_id, MemoryJob.kind == 'capture',
            MemoryJob.status.in_(LIVE_JOB_STATUSES)).with_for_update())).all())
        subject = await repository.lock_subject(db, owner_id)
    else:
        subject = await repository.lock_subject(db, owner_id)
    if subject.consent_generation != expected_generation:
        raise ApiError(409, 'memory_generation_conflict', '记忆开关已被其他页面更新，请刷新后重试。')
    if subject.enabled != enabled:
        subject.enabled = enabled
        subject.consent_generation += 1
        subject.updated_at = now()
        await _bump(subject)
        if not enabled:
            for job in jobs:
                from app.modules.memory.jobs import cancel_capture_report
                cancel_capture_report(job, 'memory_disabled')
                job.status = 'cancelled'
                job.lease_owner = job.lease_until = None
                job.error_code = 'memory_disabled'
                job.updated_at = now()
                await db.execute(update(MemoryOutbox).where(MemoryOutbox.job_id == job.id,
                    MemoryOutbox.published_at.is_(None), MemoryOutbox.cancelled_at.is_(None))
                    .values(cancelled_at=now()))
            await db.execute(update(MemoryReceipt).where(MemoryReceipt.owner_id == owner_id,
                MemoryReceipt.status == 'saving').values(status='failed', error_code='memory_disabled',
                message='长期记忆已关闭，本条未保存。', updated_at=now()))
    await db.commit()
    await db.refresh(subject)
    return dict(enabled=subject.enabled, consent_generation=subject.consent_generation,
        revocation_epoch=subject.revocation_epoch, updated_at=subject.updated_at)


async def topic_counts(db: AsyncSession, owner_id: UUID) -> dict[UUID, int]:
    rows = (await db.execute(select(MemoryItem.topic_id, func.count()).where(
        MemoryItem.owner_id == owner_id, MemoryItem.deleted_at.is_(None)).group_by(MemoryItem.topic_id))).all()
    return {topic_id: count for topic_id, count in rows if topic_id is not None}


async def topic_view(topic: MemoryTopic, count: int = 0, summary: str | None = None) -> dict:
    return dict(id=topic.id, name=topic.name, aliases=list(topic.aliases or []), status=topic.status,
        version=topic.version, item_count=count, summary=summary, created_at=topic.created_at,
        updated_at=topic.updated_at, archived_at=topic.archived_at)


async def list_topics(db: AsyncSession, owner_id: UUID, include_archived: bool = True) -> list[dict]:
    rows = await repository.topics(db, owner_id)
    counts = await topic_counts(db, owner_id)
    projections = {row.topic_id: row.content for row in (await db.scalars(select(MemoryProjection).where(
        MemoryProjection.owner_id == owner_id, MemoryProjection.status == 'active'))).all()}
    result = []
    for row in rows:
        if row.status == 'archived' and not include_archived:
            continue
        result.append(await topic_view(row, counts.get(row.id, 0), projections.get(row.id)))
    return result


async def create_topic(db: AsyncSession, owner_id: UUID, name: str, aliases: list[str] | None = None) -> dict:
    normalized = policy.normalize_name(name)
    if len(normalized) < 2:
        raise ApiError(422, 'memory_topic_name_invalid', '主题名称至少需要 2 个字符。')
    clean_aliases = []
    for value in aliases or []:
        alias = policy.normalize_name(value)
        if alias and alias not in clean_aliases:
            clean_aliases.append(alias)
    row = MemoryTopic(owner_id=owner_id, name=normalized, aliases=clean_aliases[:10])
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ApiError(409, 'memory_topic_name_taken', '同名主题已存在；不会自动合并，请先确认或改名。') from None
    await db.commit()
    await db.refresh(row)
    return await topic_view(row, 0)


async def patch_topic(db: AsyncSession, owner_id: UUID, topic_id: UUID, *, name: str | None,
                      status: str | None, expected_version: int) -> dict:
    subject = await repository.lock_subject(db, owner_id)
    row = await repository.topic(db, owner_id, topic_id, lock=True)
    if row.version != expected_version:
        raise ApiError(409, 'memory_topic_version_conflict', '主题已被其他页面更新，请刷新后重试。')
    if name is not None:
        normalized = policy.normalize_name(name)
        if len(normalized) < 2:
            raise ApiError(422, 'memory_topic_name_invalid', '主题名称至少需要 2 个字符。')
        row.name = normalized
    if status is not None:
        if status not in ('active', 'archived'):
            raise ApiError(422, 'memory_topic_status_invalid', '主题只能明确恢复或归档。')
        if row.status != status:
            row.status = status
            row.archived_at = now() if status == 'archived' else None
            if status == 'archived':
                await db.execute(update(MemoryProjection).where(MemoryProjection.owner_id == owner_id,
                    MemoryProjection.topic_id == row.id, MemoryProjection.status == 'active')
                    .values(status='invalidated', content='', revision_ids=[], invalidated_at=now(), updated_at=now()))
    row.version += 1
    row.updated_at = now()
    await _bump(subject)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ApiError(409, 'memory_topic_name_taken', '同名主题已存在；不会自动合并，请先确认或改名。') from None
    await db.commit()
    await db.refresh(row)
    counts = await topic_counts(db, owner_id)
    return await topic_view(row, counts.get(row.id, 0))


async def delete_topic(db: AsyncSession, owner_id: UUID, topic_id: UUID, expected_version: int) -> dict:
    subject = await repository.lock_subject(db, owner_id)
    row = await repository.topic(db, owner_id, topic_id, lock=True)
    if row.version != expected_version:
        raise ApiError(409, 'memory_topic_version_conflict', '主题已被其他页面更新，请刷新后重试。')
    live = await db.scalar(select(func.count()).select_from(MemoryItem).where(
        MemoryItem.owner_id == owner_id, MemoryItem.topic_id == row.id, MemoryItem.deleted_at.is_(None)))
    if live:
        raise ApiError(409, 'memory_topic_not_empty', '主题仍有记忆条目；请先逐条删除，或改为归档。删除与归档是不同操作。')
    row.status = 'deleted'
    row.deleted_at = now()
    row.updated_at = now()
    suffix = '（已删除·' + row.id.hex[:6] + '）'
    row.name = (row.name[:max(2, 80 - len(suffix))] + suffix)[:80]
    row.version += 1
    await _bump(subject)
    await db.commit()
    return dict(id=row.id, status=row.status)


def item_status(item: MemoryItem, revision: MemoryRevision | None, reference: datetime | None = None) -> str:
    if item.deleted_at is not None:
        return 'deleted'
    if item.conflict_pending:
        return 'conflict'
    if not item.enabled:
        return 'disabled'
    if item.invalidated_at is not None:
        return 'invalidated'
    if revision and policy.is_expired(_utc(revision.valid_to), reference or now()):
        return 'expired'
    return 'active'


async def item_payload(db: AsyncSession, item: MemoryItem, *, include_history: bool = False,
                       include_sources: bool = True, reference: datetime | None = None) -> dict:
    topic_row = await db.get(MemoryTopic, item.topic_id) if item.topic_id else None
    current = await db.get(MemoryRevision, item.current_revision_id) if item.current_revision_id else None
    revisions = []
    if include_history:
        revisions = list((await db.scalars(select(MemoryRevision).where(
            MemoryRevision.item_id == item.id).order_by(MemoryRevision.revision_no.desc()).limit(30))).all())
    elif current is not None:
        revisions = [current]
    sources_by_revision = {}
    if include_sources and revisions:
        rows = (await db.execute(select(MemoryRevisionSupport, MemorySource).join(
            MemorySource, MemorySource.id == MemoryRevisionSupport.source_id)
            .where(MemoryRevisionSupport.revision_id.in_([row.id for row in revisions]))
            .order_by(MemoryRevisionSupport.source_seq))).all()
        for support, source in rows:
            sources_by_revision.setdefault(support.revision_id, []).append(dict(
                source_id=source.id, message_id=source.message_id, status=source.status,
                message_created_at=source.message_created_at,
                quote=None if (support.quote_redacted or item.deleted_at is not None or source.status != 'eligible')
                else support.span_text,
                quote_redacted=bool(support.quote_redacted or source.status != 'eligible')))
    body_allowed = item.deleted_at is None
    revision_views = []
    for revision in revisions:
        redacted = bool(revision.redacted or not body_allowed)
        revision_views.append(dict(
            id=revision.id, revision_no=revision.revision_no,
            value=None if redacted else revision.value,
            text=None if redacted else (value_text(revision.value) if not revision.redacted else None),
            conditions=[] if redacted else list(revision.conditions or []),
            valid_from=revision.valid_from, valid_to=revision.valid_to,
            recorded_at=revision.recorded_at, assertion_kind=revision.assertion_kind,
            status=revision.status, redacted=redacted,
            sources=sources_by_revision.get(revision.id, [])
            if (include_sources and not redacted) else []))
    current_view = next((view for view in revision_views if view['id'] == item.current_revision_id), None)
    return dict(
        id=item.id,
        topic=dict(id=topic_row.id, name=topic_row.name, status=topic_row.status) if topic_row else None,
        attribute_key=item.attribute_key, attribute_name=policy.title_for_attribute(item.attribute_key),
        assertion_kind=item.assertion_kind,
        identity_key=None if item.deleted_at is not None else item.identity_key,
        status=item_status(item, current, reference), enabled=item.enabled,
        conflict_pending=item.conflict_pending, version=item.version,
        current_revision=current_view,
        revisions=revision_views,
        created_at=item.created_at, updated_at=item.updated_at, deleted_at=item.deleted_at,
        deletion_id=item.deletion_id)


def _display_status(reference: datetime):
    return case(
        (MemoryItem.deleted_at.is_not(None), 'deleted'),
        (MemoryItem.conflict_pending, 'conflict'),
        (~MemoryItem.enabled, 'disabled'),
        (MemoryItem.invalidated_at.is_not(None), 'invalidated'),
        (MemoryRevision.valid_to <= reference, 'expired'),
        else_='active',
    )


async def overview(db: AsyncSession, owner_id: UUID) -> dict:
    status = _display_status(now())
    items = select(func.count().label('total_items'),
                   func.count().filter(status == 'active').label('active_items'),
                   func.count().filter(status == 'disabled').label('disabled_items')).select_from(
        MemoryItem).outerjoin(MemoryRevision, MemoryRevision.id == MemoryItem.current_revision_id).where(
        MemoryItem.owner_id == owner_id, MemoryItem.deleted_at.is_(None))
    topics = select(func.count().label('total_topics'),
                    func.count().filter(MemoryTopic.status == 'active').label('active_topics')).where(
        MemoryTopic.owner_id == owner_id, MemoryTopic.deleted_at.is_(None))
    conflicts = select(func.count()).select_from(MemoryConflict).join(
        MemoryItem, MemoryItem.id == MemoryConflict.item_id).where(
        MemoryConflict.owner_id == owner_id, MemoryItem.owner_id == owner_id, MemoryConflict.status == 'pending')
    return {**(await db.execute(items)).mappings().one(), **(await db.execute(topics)).mappings().one(),
            'pending_conflicts': await db.scalar(conflicts)}


async def list_items(db: AsyncSession, owner_id: UUID, *, topic_id: UUID | None, status: str | None,
                     limit: int, offset: int, match_status: str | None = None) -> dict:
    reference = now() if match_status == 'display' else None
    query = select(MemoryItem).where(MemoryItem.owner_id == owner_id)
    if topic_id is not None:
        query = query.where(MemoryItem.topic_id == topic_id)
    if reference and status:
        query = query.outerjoin(MemoryRevision, MemoryRevision.id == MemoryItem.current_revision_id).where(
            _display_status(reference) == status)
    elif status == 'deleted':
        query = query.where(MemoryItem.deleted_at.is_not(None))
    else:
        query = query.where(MemoryItem.deleted_at.is_(None))
        if status == 'disabled':
            query = query.where(MemoryItem.enabled.is_(False))
        elif status == 'conflict':
            query = query.where(MemoryItem.conflict_pending.is_(True))
        elif status == 'active':
            query = query.where(MemoryItem.enabled.is_(True), MemoryItem.conflict_pending.is_(False),
                                MemoryItem.invalidated_at.is_(None))
    rows = list((await db.scalars(query.order_by(MemoryItem.updated_at.desc(), MemoryItem.id.desc())
        .offset(offset).limit(limit + 1))).all())
    selected = rows[:limit]
    return dict(items=[await item_payload(db, row, reference=reference) for row in selected],
                next_offset=offset + limit if len(rows) > limit else None)


async def get_item(db: AsyncSession, owner_id: UUID, item_id: UUID) -> dict:
    item = await db.scalar(select(MemoryItem).where(MemoryItem.id == item_id, MemoryItem.owner_id == owner_id))
    if item is None:
        raise ApiError(404, 'memory_item_not_found', '记忆条目不存在。')
    return await item_payload(db, item, include_history=True)


async def toggle_item(db: AsyncSession, owner_id: UUID, item_id: UUID, enabled: bool, expected_version: int) -> dict:
    subject = await repository.lock_subject(db, owner_id)
    item = await db.scalar(select(MemoryItem).where(MemoryItem.id == item_id, MemoryItem.owner_id == owner_id)
                           .with_for_update())
    if item is None:
        raise ApiError(404, 'memory_item_not_found', '记忆条目不存在。')
    if item.deleted_at is not None:
        raise ApiError(409, 'memory_item_deleted', '该记忆已删除，不能重新启用；未来新的明确陈述可重新收录。')
    if item.version != expected_version:
        raise ApiError(409, 'memory_item_version_conflict', '记忆条目已被其他页面更新，请刷新后重试。')
    if item.enabled != enabled:
        item.enabled = enabled
        item.version += 1
        item.updated_at = now()
        await _bump(subject)
    await db.commit()
    await db.refresh(item)
    return await item_payload(db, item, include_history=True)


async def _create_cleanup(db: AsyncSession, owner_id: UUID, deletion: MemoryDeletion) -> None:
    deadline = deletion.deadline_at
    for component in COMPONENTS:
        db.add(MemoryCleanupComponent(deletion_id=deletion.id, component=component,
            status='pending', deadline_at=deadline))
    job = MemoryJob(owner_id=owner_id, kind='cleanup', deletion_id=deletion.id,
        status='queued', available_at=now(), explicit=False,
        idempotency_key='cleanup:' + str(deletion.id))
    db.add(job)
    await db.flush()
    db.add(MemoryOutbox(job_id=job.id, dispatch_no=1, available_at=now()))


async def delete_item(db: AsyncSession, owner_id: UUID, item_id: UUID, expected_version: int,
                      deadline_hours: int = 24) -> dict:
    capture_jobs = list((await db.scalars(select(MemoryJob).where(
        MemoryJob.owner_id == owner_id, MemoryJob.kind == 'capture').with_for_update())).all())
    subject = await repository.lock_subject(db, owner_id)
    item = await db.scalar(select(MemoryItem).where(MemoryItem.id == item_id, MemoryItem.owner_id == owner_id)
                           .with_for_update())
    if item is None:
        raise ApiError(404, 'memory_item_not_found', '记忆条目不存在。')
    if item.deleted_at is not None:
        deletion = await db.get(MemoryDeletion, item.deletion_id) if item.deletion_id else None
        if deletion is None:
            raise ApiError(409, 'memory_item_deleted', '该记忆已删除。')
        return await deletion_view(db, owner_id, deletion)
    if item.version != expected_version:
        raise ApiError(409, 'memory_item_version_conflict', '记忆条目已被其他页面更新，请刷新后重试。')
    revision_ids = list((await db.scalars(select(MemoryRevision.id).where(
        MemoryRevision.item_id == item.id))).all())
    from app.modules.memory.jobs import clear_report_claims
    for capture_job in capture_jobs:
        clear_report_claims(capture_job, revision_ids)
    supports = list((await db.scalars(select(MemoryRevisionSupport).where(
        MemoryRevisionSupport.revision_id.in_(revision_ids)))).all()) if revision_ids else []
    seq_max = max((row.source_seq for row in supports), default=0)
    # Coordinates are non-body deletion boundaries.  They let the capture
    # barrier distinguish a paraphrase of this claim from a different event in
    # the same old message, and let excerpt expansion avoid deleted regions.
    from app.modules.memory import evidence
    from types import SimpleNamespace
    claim_spans = []
    for row in supports:
        source = await db.get(MemorySource, row.source_id)
        message = await db.get(Message, source.message_id) if source else None
        revision = await db.get(MemoryRevision, row.revision_id)
        proof = row.evidence_map
        if proof is None and source and message and revision:
            proof = evidence.legacy_map(row, source, message, revision, attribute_key=item.attribute_key)
        if not (source and message and evidence.validated_fields(
                proof, message.content or '', source.message_content_hash)):
            proof = None
        safe = SimpleNamespace(evidence_map=proof, span_start=None, span_end=None)
        claim_spans.extend(dict(source_id=str(row.source_id), source_seq=int(row.source_seq), **span)
            for span in (evidence.support_intervals(safe) or [dict(span_start=None, span_end=None)]))
    deletion = MemoryDeletion(owner_id=owner_id, target_kind='item', target_id=item.id, status='pending',
        deadline_at=now() + timedelta(hours=max(1, deadline_hours)))
    db.add(deletion)
    await db.flush()
    tombstone = MemoryTombstone(owner_id=owner_id, item_id=item.id, topic_id=item.topic_id,
        attribute_key=item.attribute_key, identity_hash=item.identity_hash,
        source_seq_max=int(seq_max), claim_spans=claim_spans, deletion_id=deletion.id,
        metadata_json=dict(reason='user_deleted'))
    db.add(tombstone)
    await db.flush()
    deletion.tombstone_id = tombstone.id
    stamped = now()
    # Deletion is a body-erasure transaction, not just an API visibility flag.
    # Every controlled body copy is masked before this transaction commits; the
    # asynchronous cleanup then verifies coverage and removes derived refs.
    if revision_ids:
        await db.execute(update(MemoryRevision).where(MemoryRevision.id.in_(revision_ids)).values(
            value={'redacted': True}, text_repr='', conditions=[], redacted=True,
            redacted_at=stamped))
        await db.execute(update(MemoryRevisionSupport).where(
            MemoryRevisionSupport.revision_id.in_(revision_ids)).values(
            span_start=None, span_end=None, span_text=None, quote_redacted=True,
            evidence_map=None))
    item.deleted_at = stamped
    item.enabled = False
    item.current_revision_id = None
    item.identity_key = ''
    item.normalized_scope = {}
    item.conflict_pending = False
    item.deletion_id = deletion.id
    item.version += 1
    item.updated_at = stamped
    await db.execute(update(MemoryConflict).where(MemoryConflict.item_id == item.id,
        MemoryConflict.status == 'pending').values(status='dismissed', resolved_at=stamped))
    for projection in (await db.scalars(select(MemoryProjection).where(
            MemoryProjection.owner_id == owner_id))).all():
        if (item.topic_id and projection.topic_id == item.topic_id) or set(
                str(value) for value in projection.revision_ids or []).intersection(map(str, revision_ids)):
            projection.status, projection.content, projection.revision_ids = 'invalidated', '', []
            projection.invalidated_at = projection.updated_at = stamped
    await _bump(subject)
    await _create_cleanup(db, owner_id, deletion)
    await db.commit()
    return await deletion_view(db, owner_id, deletion)


async def deletion_view(db: AsyncSession, owner_id: UUID, deletion: MemoryDeletion) -> dict:
    if deletion.owner_id != owner_id:
        raise ApiError(404, 'memory_deletion_not_found', '清理记录不存在。')
    components = list((await db.scalars(select(MemoryCleanupComponent).where(
        MemoryCleanupComponent.deletion_id == deletion.id).order_by(MemoryCleanupComponent.component))).all())
    overdue = deletion.status != 'completed' and _utc(deletion.deadline_at) <= now()
    return dict(id=deletion.id, target_kind=deletion.target_kind, target_id=deletion.target_id,
        status=deletion.status, deadline_at=deletion.deadline_at, created_at=deletion.created_at,
        completed_at=deletion.completed_at, error_code=deletion.error_code, overdue=overdue,
        components=[dict(component=row.component, status=row.status, attempts=row.attempts,
            error_code=row.error_code, deadline_at=row.deadline_at, updated_at=row.updated_at,
            completed_at=row.completed_at, proof=dict(row.proof or {})) for row in components])


async def get_deletion(db: AsyncSession, owner_id: UUID, deletion_id: UUID) -> dict:
    row = await db.scalar(select(MemoryDeletion).where(MemoryDeletion.id == deletion_id,
        MemoryDeletion.owner_id == owner_id))
    if row is None:
        raise ApiError(404, 'memory_deletion_not_found', '清理记录不存在。')
    return await deletion_view(db, owner_id, row)


async def get_receipt(db: AsyncSession, owner_id: UUID, receipt_id: UUID) -> dict:
    row = await db.scalar(select(MemoryReceipt).where(MemoryReceipt.id == receipt_id,
        MemoryReceipt.owner_id == owner_id))
    if row is None:
        raise ApiError(404, 'memory_receipt_not_found', '保存回执不存在。')
    return receipt_view(row)


def receipt_view(row: MemoryReceipt) -> dict:
    return dict(id=row.id, message_id=row.message_id, status=row.status,
        error_code=row.error_code, message=row.message, created_at=row.created_at,
        updated_at=row.updated_at)


async def list_conflicts(db: AsyncSession, owner_id: UUID, status: str | None = 'pending') -> list[dict]:
    rows = await repository.conflicts(db, owner_id, status)
    result = []
    for row in rows:
        item = await db.get(MemoryItem, row.item_id)
        if item is None or item.owner_id != owner_id:
            continue
        revisions = list((await db.scalars(select(MemoryRevision).where(
            MemoryRevision.id.in_([UUID(str(value)) for value in row.revision_ids])).order_by(
            MemoryRevision.revision_no))).all())
        result.append(dict(id=row.id, item_id=row.item_id, attribute_key=row.attribute_key,
            attribute_name=policy.title_for_attribute(row.attribute_key), status=row.status,
            version=row.version, created_at=row.created_at, resolved_at=row.resolved_at,
            resolution_revision_id=row.resolution_revision_id,
            revisions=[dict(id=rev.id, revision_no=rev.revision_no, status=rev.status,
                text=None if (item.deleted_at or rev.redacted) else value_text(rev.value),
                recorded_at=rev.recorded_at) for rev in revisions],
            item=await item_payload(db, item, include_history=False)))
    return result


async def resolve_conflict(db: AsyncSession, owner_id: UUID, conflict_id: UUID, revision_id: UUID,
                           expected_version: int) -> dict:
    subject = await repository.lock_subject(db, owner_id)
    conflict = await db.scalar(select(MemoryConflict).where(MemoryConflict.id == conflict_id,
        MemoryConflict.owner_id == owner_id).with_for_update())
    if conflict is None:
        raise ApiError(404, 'memory_conflict_not_found', '冲突记录不存在。')
    if conflict.version != expected_version:
        raise ApiError(409, 'memory_conflict_version_conflict', '冲突记录已被其他页面更新，请刷新后重试。')
    if conflict.status != 'pending':
        raise ApiError(409, 'memory_conflict_resolved', '该冲突已经处理。')
    if str(revision_id) not in {str(value) for value in conflict.revision_ids}:
        raise ApiError(422, 'memory_conflict_revision_invalid', '所选版本不属于该冲突。')
    item = await db.scalar(select(MemoryItem).where(MemoryItem.id == conflict.item_id,
        MemoryItem.owner_id == owner_id).with_for_update())
    revision = await db.get(MemoryRevision, revision_id)
    if item is None or revision is None or revision.item_id != item.id or revision.redacted:
        raise ApiError(404, 'memory_revision_not_found', '所选记忆版本不存在。')
    if item.current_revision_id and item.current_revision_id != revision.id:
        old = await db.get(MemoryRevision, item.current_revision_id)
        if old is not None:
            old.status = 'superseded'
    revision.status = 'current'
    item.current_revision_id = revision.id
    item.conflict_pending = False
    item.invalidated_at = None
    item.invalidation_reason = None
    item.version += 1
    item.updated_at = now()
    conflict.status = 'resolved'
    conflict.resolved_at = now()
    conflict.resolution_revision_id = revision.id
    conflict.version += 1
    await db.execute(update(MemoryProjection).where(MemoryProjection.owner_id == owner_id,
        MemoryProjection.topic_id == item.topic_id, MemoryProjection.status == 'active')
        .values(status='invalidated', content='', revision_ids=[], invalidated_at=now(), updated_at=now()))
    await _bump(subject)
    await db.commit()
    return dict(id=conflict.id, status=conflict.status, resolution_revision_id=revision.id)


async def revoke_session_sources(db: AsyncSession, session_id: UUID) -> dict:
    """Revoke all memory support from a deleted chat in the deleting transaction."""
    rows = (await db.execute(select(MemorySource, Message).join(
        Message, Message.id == MemorySource.message_id).where(Message.session_id == session_id))).all()
    if not rows:
        return dict(sources=0, items_affected=0)
    source_ids = [source.id for source, _ in rows]
    owner_ids = {source.owner_id for source, _ in rows}
    capture_jobs = list((await db.scalars(select(MemoryJob).where(
        MemoryJob.source_id.in_(source_ids), MemoryJob.kind == 'capture').with_for_update())).all())
    # Capture application takes Job -> Subject -> Source. Follow that order.
    for owner_id in sorted(owner_ids, key=str):
        await repository.lock_subject(db, owner_id)
    from app.modules.memory.jobs import cancel_capture_report
    for job in capture_jobs:
        cancel_capture_report(job, 'source_revoked')
        if job.capture_report:
            import copy
            report = copy.deepcopy(job.capture_report)
            report.update(status='partial', reason='source_revoked')
            for unit in report.get('units', []):
                unit.update(claim_revision_ids=[], status='uncertain', reason='source_revoked')
            job.capture_report = report
        if job.status in LIVE_JOB_STATUSES:
            job.status, job.error_code = 'cancelled', 'source_revoked'
            job.lease_owner = job.lease_until = None
            await db.execute(update(MemoryReceipt).where(MemoryReceipt.job_id == job.id,
                MemoryReceipt.status == 'saving').values(status='failed', error_code='source_revoked',
                    message='来源已删除，本条未保存。', updated_at=now()))
    await db.execute(update(MemorySource).where(MemorySource.id.in_(source_ids)).values(
        status='revoked', revoked_at=now(), revoke_reason='session_deleted'))
    await db.execute(update(MemoryRevisionSupport).where(
        MemoryRevisionSupport.source_id.in_(source_ids)).values(
        span_text=None, span_start=None, span_end=None, quote_redacted=True, evidence_map=None))
    affected_revision_ids = list((await db.scalars(select(MemoryRevisionSupport.revision_id).where(
        MemoryRevisionSupport.source_id.in_(source_ids)).distinct())).all())
    items_affected = 0
    if affected_revision_ids:
        affected_items = list((await db.scalars(select(MemoryItem).where(MemoryItem.owner_id.in_(owner_ids),
            MemoryItem.current_revision_id.in_(affected_revision_ids)).with_for_update())).all())
        for owner_id in sorted(owner_ids, key=str):
            subject = await repository.lock_subject(db, owner_id)
            await _bump(subject)
        for item in affected_items:
            remaining = bool(await repository._support_map(db, item.owner_id, [item.current_revision_id]))
            if not remaining:
                item.invalidated_at = now()
                item.invalidation_reason = 'source_revoked'
                item.updated_at = now()
                items_affected += 1
                if item.topic_id:
                    await db.execute(update(MemoryProjection).where(MemoryProjection.owner_id == item.owner_id,
                        MemoryProjection.topic_id == item.topic_id)
                        .values(status='invalidated', content='', revision_ids=[], invalidated_at=now(), updated_at=now()))
    return dict(sources=len(source_ids), items_affected=items_affected)


async def admit_send(db: AsyncSession, owner_id: UUID, manifest_id: UUID) -> dict:
    """Record a single admission for tests/fixtures.

    Production transport must use :func:`dispatch_send`, which holds this
    account serialization lock until the private body is written. Even here an
    admission is one-shot: a second call never returns a reusable permit.
    """
    from app.modules.accounts.models import Account
    await db.scalar(select(Account).where(Account.id == owner_id).with_for_update(read=True))
    subject = await db.scalar(select(MemorySubject).where(MemorySubject.owner_id == owner_id).with_for_update())
    manifest = await db.scalar(select(MemoryUseManifest).where(MemoryUseManifest.id == manifest_id,
        MemoryUseManifest.owner_id == owner_id).with_for_update())
    if manifest is None:
        return dict(status='rejected', reason='manifest_missing')
    if manifest.status in ('admitted', 'dispatching'):
        if (subject is None or not subject.enabled or manifest.admission_epoch is None
                or subject.revocation_epoch != manifest.admission_epoch):
            return dict(status='rejected', reason='revoked_after_admission')
        return dict(status='rejected', reason='already_admitted')
    if manifest.status != 'compiled':
        return dict(status=manifest.status, reason='not_compiled')
    if subject is None or not subject.enabled or subject.revocation_epoch != manifest.packet_epoch:
        manifest.status = 'rejected'
        manifest.notice = '记忆已在发送前撤销或关闭，本轮未沿旧快照发送。'
        manifest.updated_at = now()
        await db.commit()
        return dict(status='rejected', reason='revoked_before_admission')
    manifest.status = 'admitted'
    manifest.admission_epoch = subject.revocation_epoch
    manifest.admitted_at = now()
    manifest.updated_at = now()
    await db.commit()
    return dict(status='admitted', epoch=subject.revocation_epoch)


def _dispatch_factory(db: AsyncSession):
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, async_sessionmaker
    bind = getattr(db, 'bind', None)
    if bind is None:
        bind = db.get_bind()
    if isinstance(bind, AsyncConnection):
        engine = bind.engine
    elif isinstance(bind, AsyncEngine):
        engine = bind
    else:
        engine = getattr(bind, 'engine', None)
        if not isinstance(engine, AsyncEngine):
            raise RuntimeError('dispatch requires an async session factory')
    return async_sessionmaker(engine, expire_on_commit=False)


async def _mark_dispatch_state(factory, owner_id: UUID, manifest_id: UUID, status: str,
                               notice: str | None = None, *, admission_epoch: int | None = None) -> bool:
    """Commit a manifest state on its own connection.

    The admission transaction is rolled back by cancellation, so the durable
    one-shot marker must not share it.  This update is intentionally short and
    does not lock the manifest row in the caller's transaction.
    """
    async with factory() as db:
        values = dict(status=status, updated_at=now())
        if notice is not None:
            values['notice'] = notice
        if status == 'dispatching':
            values['admitted_at'] = now()
            if admission_epoch is not None:
                values['admission_epoch'] = admission_epoch
        if status in ('unknown', 'rejected'):
            values['completed_at'] = now()
        result = await db.execute(update(MemoryUseManifest).where(
            MemoryUseManifest.id == manifest_id, MemoryUseManifest.owner_id == owner_id,
            MemoryUseManifest.status == 'compiled').values(**values).returning(
            MemoryUseManifest.id))
        changed = result.first() is not None
        await db.commit()
        return changed


async def _mark_dispatch_unknown(factory, owner_id: UUID, manifest_id: UUID) -> None:
    async with factory() as db:
        await db.execute(update(MemoryUseManifest).where(
            MemoryUseManifest.id == manifest_id, MemoryUseManifest.owner_id == owner_id,
            MemoryUseManifest.status.in_(('dispatching', 'admitted'))).values(
            status='unknown', notice='发送状态未知，未自动重试旧记忆上下文。',
            completed_at=now(), updated_at=now()))
        await db.commit()


async def _manifest_refs_live(db: AsyncSession, owner_id: UUID, manifest, *,
                              start_seconds: float = 0) -> bool:
    """Re-check every frozen ref against deletion/revocation before start.

    Compilation and dispatch are separate transactions.  A chat deletion or an
    item deletion that committed in between must invalidate the whole packet;
    otherwise the first provider byte could carry revoked content.
    """
    from uuid import UUID as _UUID
    for ref in manifest.revision_refs or []:
        try:
            item = await db.get(MemoryItem, _UUID(str(ref.get('item_id'))))
            revision = await db.get(MemoryRevision, _UUID(str(ref.get('revision_id'))))
        except (TypeError, ValueError):
            return False
        if (item is None or item.owner_id != owner_id or item.deleted_at is not None
                or not item.enabled or item.invalidated_at is not None):
            return False
        if (revision is None or revision.redacted or revision.item_id != item.id
                or revision.owner_id != owner_id or item.conflict_pending):
            return False
        from app.core.identity import SHARED_WORKSPACE_ID
        if item.workspace_id != SHARED_WORKSPACE_ID:
            return False
        if item.topic_id:
            topic = await db.get(MemoryTopic, item.topic_id)
            if (not topic or topic.owner_id != owner_id or topic.status == 'deleted'
                    or (topic.status == 'archived' and ref.get('mode', 'current') == 'current')):
                return False
        supports = (await repository._support_map(db, owner_id, [revision.id])).get(revision.id)
        if not supports:
            return False
        if ref.get('mode') == 'source_excerpt' and not any(
                str(row['source_id']) == str(ref.get('source_id')) for row in supports):
            return False
        if ref.get('mode', 'current') == 'current':
            horizon = now() + timedelta(seconds=start_seconds)
            if (revision.status != 'current' or item.current_revision_id != revision.id
                    or policy.is_future(_utc(revision.valid_from), now())
                    or policy.is_expired(_utc(revision.valid_to), horizon)):
                return False
    return True


class _SendRejected(Exception):
    def __init__(self, reason: str):
        self.reason = reason


async def _save_transport_evidence(factory, owner_id, manifest_id, evidence) -> None:
    async with factory() as journal:
        row = await journal.scalar(select(MemoryUseManifest).where(
            MemoryUseManifest.id == manifest_id,
            MemoryUseManifest.owner_id == owner_id).with_for_update())
        if row is not None:
            row.budget = {**(row.budget or {}), 'transport_v1': evidence}
            row.updated_at = now()
        await journal.commit()


async def dispatch_send(db: AsyncSession, owner_id: UUID, manifest_id: UUID, start, *,
                        factory=None, settings=None) -> dict:
    """Admit one private request and release its guard at body-write completion.

    ``start`` may return the legacy stream tuple or an invoke result. The
    Models transport calls admission only after obtaining a connection, and
    commits the guard after httpcore finishes its request-body writes. First
    response and inference therefore run outside Account/Subject locks.
    """
    from app.modules.accounts.models import Account
    from app.integrations.models.memory_transport import (
        AsyncMemoryBoundary, MemoryTransportError, async_boundary,
    )
    if factory is None:
        factory = _dispatch_factory(db)
    journal_factory = db.info.get('memory_journal_factory') or factory
    lock_seconds = getattr(settings, 'memory_send_lock_timeout_ms', 250) / 1000
    start_seconds = getattr(settings, 'memory_send_start_timeout_ms', 1000) / 1000
    journal_seconds = getattr(settings, 'memory_journal_pool_timeout_ms', 250) / 1000
    epoch = None
    marked = False
    timer = None

    async def record():
        await asyncio.wait_for(_save_transport_evidence(
            journal_factory, owner_id, manifest_id, boundary.summary()), journal_seconds)

    async def admit():
        nonlocal epoch, marked
        async def acquire():
            account = await db.scalar(select(Account).where(
                Account.id == owner_id).with_for_update(read=True))
            subject = await db.scalar(select(MemorySubject).where(
                MemorySubject.owner_id == owner_id).with_for_update())
            manifest = await db.scalar(select(MemoryUseManifest).where(
                MemoryUseManifest.id == manifest_id,
                MemoryUseManifest.owner_id == owner_id).execution_options(populate_existing=True))
            if manifest is None:
                raise _SendRejected('manifest_missing')
            if manifest.status != 'compiled':
                raise _SendRejected('already_admitted' if manifest.status in (
                    'admitted', 'dispatching') else 'not_compiled')
            if (account is None or not account.enabled or account.must_change_password
                    or subject is None or not subject.enabled
                    or subject.revocation_epoch != manifest.packet_epoch
                    or not await _manifest_refs_live(db, owner_id, manifest,
                                                     start_seconds=start_seconds)):
                raise _SendRejected('revoked_before_dispatch')
            return subject.revocation_epoch
        try:
            epoch = await asyncio.wait_for(acquire(), lock_seconds)
        except TimeoutError as error:
            raise _SendRejected('send_lock_timeout') from error
        timer.reschedule(asyncio.get_running_loop().time() + start_seconds)
        # Commit a one-shot marker independently of the guard transaction.
        # Even a crash between body write and guard commit cannot reuse it.
        marked = await asyncio.wait_for(_mark_dispatch_state(
            journal_factory, owner_id, manifest_id, 'dispatching',
            admission_epoch=epoch), journal_seconds)
        if not marked:
            raise _SendRejected('not_compiled')

    async def release():
        await db.commit()
        timer.reschedule(None)
        await record()

    boundary = AsyncMemoryBoundary(admit=admit, release=release)
    token = async_boundary.set(boundary)
    try:
        # Avoid constructing another provider operation for a consumed permit.
        # This is only a fast rejection; T1 rechecks under the guard and CAS.
        preflight = await asyncio.wait_for(db.scalar(select(MemoryUseManifest).where(
            MemoryUseManifest.id == manifest_id, MemoryUseManifest.owner_id == owner_id
        ).execution_options(populate_existing=True)), lock_seconds + start_seconds)
        if preflight is None or preflight.status != 'compiled':
            reason = ('manifest_missing' if preflight is None else 'already_admitted'
                      if preflight.status in ('admitted', 'dispatching') else 'not_compiled')
            await db.rollback()
            return dict(status='rejected', reason=reason)
        await db.rollback()
        # Connection acquisition is bounded too, before any row lock is held.
        async with asyncio.timeout(start_seconds + lock_seconds) as timer:
            result = await start()
            if not boundary.body_written_at:
                raise MemoryTransportError('memory_transport_boundary_unverified')
            await record()
        if isinstance(result, tuple) and len(result) == 3:
            iterator, first_part, empty = result
            return dict(status='dispatching', iterator=iterator, first_part=first_part,
                        empty=empty, epoch=epoch)
        return dict(status='dispatching', response=result, epoch=epoch)
    except _SendRejected as error:
        await db.rollback()
        if not marked:
            await asyncio.wait_for(_mark_dispatch_state(
                journal_factory, owner_id, manifest_id, 'rejected',
                '记忆发送未获准，本轮未使用旧上下文。'), journal_seconds)
        return dict(status='rejected', reason=error.reason)
    except BaseException as error:
        # The SDK wraps transport exceptions in APIConnectionError. Preserve
        # an explicit guard rejection through that wrapper, before any body.
        cause = error
        while cause is not None and not isinstance(cause, _SendRejected):
            cause = cause.__cause__
        if isinstance(cause, _SendRejected):
            await db.rollback()
            if not marked:
                await asyncio.wait_for(_mark_dispatch_state(
                    journal_factory, owner_id, manifest_id, 'rejected',
                    '记忆发送未获准，本轮未使用旧上下文。'), journal_seconds)
            return dict(status='rejected', reason=cause.reason)
        # Await transport cancellation/close before rolling the guard back.
        # A durable dispatching marker remains non-reusable if journaling fails.
        await db.rollback()
        try:
            if marked:
                await asyncio.wait_for(_mark_dispatch_unknown(
                    journal_factory, owner_id, manifest_id), journal_seconds)
            else:
                await asyncio.wait_for(_mark_dispatch_state(
                    journal_factory, owner_id, manifest_id, 'unknown',
                    '发送状态未知，未自动重试旧记忆上下文。'), journal_seconds)
            await record()
        except Exception:
            # A saturated journal pool must not leave a returned unknown call
            # reusable as compiled. The guard has already been rolled back;
            # use its own session for a bounded conservative terminal marker.
            try:
                async with asyncio.timeout(journal_seconds):
                    await db.execute(update(MemoryUseManifest).where(
                        MemoryUseManifest.id == manifest_id,
                        MemoryUseManifest.owner_id == owner_id,
                        MemoryUseManifest.status.in_(('compiled', 'dispatching', 'admitted'))
                    ).values(status='unknown', completed_at=now(), updated_at=now(),
                             notice='发送状态未知，未自动重试旧记忆上下文。'))
                    await db.commit()
            except Exception:
                await db.rollback()
        if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            raise
        return dict(status='unknown', reason='transport_start_failed',
                    error=error, error_type=type(error).__name__)
    finally:
        async_boundary.reset(token)
        boundary.expected_messages = None


async def complete_send(db: AsyncSession, owner_id: UUID, manifest_id: UUID, *,
                        delivered: bool, epoch: int | None) -> dict:
    manifest = await db.scalar(select(MemoryUseManifest).where(MemoryUseManifest.id == manifest_id,
        MemoryUseManifest.owner_id == owner_id).with_for_update())
    if manifest is None or manifest.status not in ('admitted', 'dispatching', 'completed', 'unknown'):
        return dict(status=manifest.status if manifest else 'missing')
    if manifest.status in ('admitted', 'dispatching'):
        manifest.status = 'completed' if delivered else 'unknown'
        manifest.completed_at = now()
        if epoch is not None and manifest.admission_epoch is not None and epoch != manifest.admission_epoch:
            manifest.notice = '本次回答沿已开始的冻结上下文完成；记忆在使用期间被撤销，后续请求不再使用。'
        manifest.updated_at = now()
    await db.commit()
    return dict(status=manifest.status, notice=manifest.notice)


async def mark_manifest(db: AsyncSession, owner_id: UUID, manifest_id: UUID, status: str,
                        notice: str | None = None) -> None:
    manifest = await db.scalar(select(MemoryUseManifest).where(MemoryUseManifest.id == manifest_id,
        MemoryUseManifest.owner_id == owner_id).with_for_update())
    if manifest is not None and manifest.status in ('compiled', 'admitted'):
        manifest.status = status
        manifest.notice = notice
        manifest.updated_at = now()
        if status in ('not_sent', 'rejected'):
            manifest.completed_at = now()
    await db.commit()


async def run_memory_view(db: AsyncSession, owner_id: UUID, run_id: UUID, run_terminal: bool) -> dict:
    manifests = await repository.run_manifests(db, owner_id, run_id)
    if not manifests:
        return dict(run_id=run_id, status='not_compiled', notice=None, provided=[],
            candidate_count=0, supplement_actions=[], manifests=[])
    manifest = manifests[-1]
    status = manifest.status
    if status in ('admitted', 'dispatching') and run_terminal:
        status = 'unknown'
    elif status == 'compiled' and run_terminal:
        status = 'not_sent'
    provided = []
    if status in ('admitted', 'dispatching', 'completed', 'unknown'):
        for index, ref in enumerate(manifest.revision_refs or [], 1):
            if ref.get('mode') == 'source_excerpt':
                entry = dict(index=index, item_id=ref.get('item_id'),
                    revision_id=ref.get('revision_id'), revision_no=ref.get('revision_no'),
                    topic_id=ref.get('topic_id'), topic_name=ref.get('topic_name'),
                    topic_status='active', attribute_key=ref.get('attribute_key'),
                    attribute_name='来源摘录', assertion_kind=None,
                    mode='source_excerpt', source_id=ref.get('source_id'),
                    source_seq=ref.get('source_seq'),
                    delivery=('unknown' if status == 'unknown' else 'provided'),
                    state='provided', value=None, conditions=[], valid_from=None,
                    valid_to=None, revision_status=None, sources=[])
                try:
                    source = await db.get(MemorySource, UUID(str(ref.get('source_id'))))
                except (TypeError, ValueError):
                    source = None
                if (source is None or source.owner_id != owner_id
                        or source.status != 'eligible'):
                    # A revoked excerpt must not keep claiming it is currently
                    # provided; the view is rendered after the original send.
                    entry.update(delivery=('unknown' if status == 'unknown' else 'revoked'),
                                 state='deleted', value=None)
                    provided.append(entry)
                    continue
                message = await db.get(Message, source.message_id)
                session_row = await db.get(QASession, message.session_id) if message else None
                if (message is None or session_row is None or message.role != 'user'
                        or session_row.deleted_at is not None):
                    entry.update(state='deleted', value=None)
                    provided.append(entry)
                    continue
                content = message.content or ''
                start = ref.get('excerpt_start')
                end = ref.get('excerpt_end')
                digest = ref.get('excerpt_hash')
                offsets_valid = (isinstance(start, int) and not isinstance(start, bool)
                                 and isinstance(end, int) and not isinstance(end, bool)
                                 and 0 <= start < end <= len(content))
                # Deletion can only mask further.  It is checked against the
                # stored send-time range, not today's generated window.
                masked = None
                if offsets_valid:
                    masked = await repository.excerpt_deletion_mask(
                        db, owner_id, source, int(start), int(end))
                if masked is not None:
                    entry.update(state='deleted', value=None)
                    provided.append(entry)
                    continue
                identity_valid = bool(
                    offsets_valid and isinstance(digest, str)
                    and policy.sha(content) == source.message_content_hash)
                excerpt = None
                if identity_valid:
                    excerpt = policy.redact_sensitive(content[int(start):int(end)])[0]
                    excerpt = policy.bounded_text(excerpt, 320)
                    if not excerpt or policy.sha(excerpt) != digest:
                        identity_valid = False
                if not identity_valid:
                    # An old manifest has no exact send-time identity.  Never
                    # regenerate a larger window from current eligibility.
                    entry.update(state='restricted', value=None)
                    provided.append(entry)
                    continue
                entry['value'] = {'text': excerpt}
                entry['sources'] = [dict(source_id=source.id,
                    message_id=source.message_id, status=source.status,
                    message_created_at=source.message_created_at,
                    quote=excerpt, quote_redacted=False)]
                provided.append(entry)
                continue
            item = await db.get(MemoryItem, UUID(str(ref['item_id'])))
            revision = await db.get(MemoryRevision, UUID(str(ref['revision_id'])))
            topic_row = await db.get(MemoryTopic, item.topic_id) if item and item.topic_id else None
            hidden = (item is None or item.deleted_at is not None or revision is None
                      or revision.redacted or item.owner_id != owner_id)
            entry = dict(index=index, item_id=ref.get('item_id'), revision_id=ref.get('revision_id'),
                revision_no=ref.get('revision_no'), topic_id=ref.get('topic_id'),
                topic_name=(topic_row.name if topic_row else ref.get('topic_name')),
                topic_status=(topic_row.status if topic_row else 'deleted'),
                attribute_key=ref.get('attribute_key'),
                attribute_name=policy.title_for_attribute(str(ref.get('attribute_key') or '')),
                assertion_kind=ref.get('assertion_kind'), mode=ref.get('mode', 'current'),
                delivery=('unknown' if status == 'unknown' else 'provided'),
                state='deleted' if hidden else (
                    'disabled' if not item.enabled else (
                        'superseded' if revision.status == 'superseded' else 'provided')),
                value=None, conditions=[], valid_from=None, valid_to=None, revision_status=None,
                sources=[])
            if not hidden:
                entry.update(value=revision.value, conditions=list(revision.conditions or []),
                    valid_from=revision.valid_from, valid_to=revision.valid_to,
                    revision_status=revision.status)
                sources = (await db.execute(select(MemoryRevisionSupport, MemorySource).join(
                    MemorySource, MemorySource.id == MemoryRevisionSupport.source_id).where(
                    MemoryRevisionSupport.revision_id == revision.id))).all()
                for support, source in sources:
                    entry['sources'].append(dict(source_id=source.id, message_id=source.message_id,
                        status=source.status, message_created_at=source.message_created_at,
                        quote=None if (support.quote_redacted or source.status != 'eligible')
                        else support.span_text,
                        quote_redacted=bool(support.quote_redacted or source.status != 'eligible')))
            provided.append(entry)
    return dict(run_id=run_id, status=status, notice=manifest.notice,
        topic=dict(id=manifest.topic_id, name=manifest.topic_name) if manifest.topic_id else None,
        created_at=manifest.created_at, admitted_at=manifest.admitted_at,
        completed_at=manifest.completed_at,
        provided=provided,
        not_provided_count=(0 if status in ('admitted', 'dispatching', 'completed', 'unknown')
                            else len(manifest.revision_refs or [])),
        candidate_count=len(manifest.candidate_refs or []),
        supplement_actions=list(manifest.supplement_actions or []),
        budget=manifest.budget or {},
        manifests=[dict(id=row.id, status=row.status, created_at=row.created_at) for row in manifests])
