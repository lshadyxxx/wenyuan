"""Durable capture/cleanup worker and outbox dispatcher.

Celery only carries the job id.  PostgreSQL leases, consent generations and
revocation epochs decide whether a delivery may still commit.  The model call
happens outside the apply transaction; the apply step is fenced by the lease
epoch claimed for this delivery.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.modules.memory import policy
from app.modules.memory.capture import (
    _current_supports,
    apply_extraction,
    receipt_message,
    rebuild_projection,
)
from app.modules.conversations.models import Message, QASession
from app.modules.memory.extraction import ExtractionFailure, extract_operations
from app.modules.memory.models import (
    MemoryCleanupComponent,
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
from app.modules.tasks.durable import sync_url

logger = logging.getLogger(__name__)
TASK_NAME = 'wenyuan.memory_job'
WORKER_OWNER = 'memory-worker'
CAPTURE_STATUSES = ('queued', 'running')


def _now():
    return datetime.now(UTC)


def _utc(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def _next_dispatch(session: Session, job_id: UUID) -> int:
    latest = session.scalar(select(func.max(MemoryOutbox.dispatch_no)).where(
        MemoryOutbox.job_id == job_id))
    return int(latest or 0) + 1


def _fail_receipt(session: Session, job: MemoryJob, code: str, message: str) -> None:
    rows = session.scalars(select(MemoryReceipt).where(MemoryReceipt.job_id == job.id)).all()
    for row in rows:
        if row.status in ('saving', 'saved'):
            row.status = 'failed'
            row.error_code = code
            row.message = message
            row.updated_at = _now()


def cancel_capture_report(job: MemoryJob, code: str) -> None:
    if job.capture_report:
        import copy
        report = copy.deepcopy(job.capture_report)
        report.update(status='partial', reason=code)
        for attempt in report.get('attempts', []):
            if attempt.get('status') == 'started':
                attempt['status'] = 'unknown'
        for unit in report.get('units', []):
            if unit.get('status') in ('started', 'pending'):
                unit.update(status='uncertain', reason=code)
        job.capture_report = report


def _cancel_job(session: Session, job: MemoryJob, code: str) -> None:
    cancel_capture_report(job, code)
    job.status = 'cancelled'
    job.error_code = code
    job.lease_owner = None
    job.lease_until = None
    job.updated_at = _now()
    session.execute(update(MemoryOutbox).where(MemoryOutbox.job_id == job.id,
        MemoryOutbox.published_at.is_(None), MemoryOutbox.cancelled_at.is_(None))
        .values(cancelled_at=_now()))
    _fail_receipt(session, job, code, '长期记忆已关闭或内容已失效，本条未保存。')


def _schedule_retry(session: Session, job: MemoryJob, settings, code: str, delay: float) -> None:
    max_attempts = (settings.memory_cleanup_max_attempts if job.kind == 'cleanup'
                    else settings.memory_job_max_attempts)
    job.error_code = code
    job.updated_at = _now()
    job.lease_owner = None
    job.lease_until = None
    if job.attempts >= max_attempts:
        job.status = 'failed'
        _fail_receipt(session, job, code, '保存到长期记忆失败，请稍后重试。')
        return
    job.status = 'queued'
    job.available_at = _now() + timedelta(seconds=max(1, delay))
    session.add(MemoryOutbox(job_id=job.id, dispatch_no=_next_dispatch(session, job.id),
                             available_at=job.available_at))


def claim_job(engine, settings, job_id: UUID) -> dict | None:
    now = _now()
    with Session(engine) as session, session.begin():
        job = session.scalar(select(MemoryJob).where(MemoryJob.id == job_id, or_(
            (MemoryJob.status == 'queued') & (MemoryJob.available_at <= now),
            (MemoryJob.status == 'running') & (MemoryJob.lease_until < now),
        )).with_for_update(skip_locked=True))
        if job is None:
            return None
        max_attempts = (settings.memory_cleanup_max_attempts if job.kind == 'cleanup'
                        else settings.memory_job_max_attempts)
        if job.attempts >= max_attempts:
            job.status = 'failed'
            job.error_code = 'job_attempts_exhausted'
            job.lease_owner = None
            job.lease_until = None
            _fail_receipt(session, job, 'job_attempts_exhausted', '保存到长期记忆失败，请稍后重试。')
            if job.kind == 'cleanup' and job.deletion_id:
                deletion = session.get(MemoryDeletion, job.deletion_id)
                if deletion is not None and deletion.status not in ('completed',):
                    deletion.status = 'failed'
                    deletion.error_code = 'cleanup_attempts_exhausted'
                    for component in session.scalars(select(MemoryCleanupComponent).where(
                            MemoryCleanupComponent.deletion_id == deletion.id)).all():
                        if component.status != 'completed':
                            component.status = 'failed'
                            component.error_code = 'cleanup_attempts_exhausted'
                            component.updated_at = now
            return None
        job.status = 'running'
        job.attempts += 1
        job.lease_owner = WORKER_OWNER
        job.lease_epoch += 1
        job.lease_until = now + timedelta(seconds=settings.memory_job_lease_seconds)
        job.updated_at = now
        return dict(id=job.id, kind=job.kind, epoch=job.lease_epoch, attempts=job.attempts,
                    owner_id=job.owner_id)


def _eligible_capture_candidates(session: Session, owner_id: UUID,
                                 topic_hint_id: UUID | None) -> list[dict]:
    """Existing memory carried into an extraction prompt must be eligible.

    A candidate is provided to an external extraction model, so it follows the
    same owner/current/valid/source-chain rules as recall.  The caller holds
    the subject lock while this list is sent.
    """
    now = _now()
    active_topics = {row.id: row for row in session.scalars(select(MemoryTopic).where(
        MemoryTopic.owner_id == owner_id, MemoryTopic.status == 'active')).all()}
    rows = (session.execute(select(MemoryItem, MemoryRevision).join(
        MemoryRevision, MemoryRevision.id == MemoryItem.current_revision_id).where(
        MemoryItem.owner_id == owner_id, MemoryItem.deleted_at.is_(None),
        MemoryItem.enabled.is_(True), MemoryItem.conflict_pending.is_(False),
        or_(MemoryItem.topic_id.is_(None), MemoryItem.topic_id == topic_hint_id))
        .order_by(MemoryItem.updated_at.desc()).limit(40))).all()
    candidates = []
    for item, revision in rows:
        if revision.status != 'current' or revision.redacted:
            continue
        if item.topic_id is not None and item.topic_id not in active_topics:
            continue
        if policy.is_future(_utc(revision.valid_from), now):
            continue
        if policy.is_expired(_utc(revision.valid_to), now):
            continue
        if _current_supports(session, revision.id) == 0:
            continue
        topic_row = active_topics.get(item.topic_id) if item.topic_id else None
        candidates.append(dict(item_id=item.id, topic_id=item.topic_id,
            topic_name=topic_row.name if topic_row else None, attribute_key=item.attribute_key,
            value_text=value_text(revision.value)))
    return candidates


def _run_capture(engine, settings, claimed: dict) -> None:
    """Use the v2 journal; no provider inference holds Job/Subject locks."""
    from app.modules.memory.capture_runtime import run_capture
    run_capture(engine, settings, claimed)


def _cancel_context(engine, claimed: dict, reason: str) -> None:
    with Session(engine) as session, session.begin():
        job = session.scalar(select(MemoryJob).where(MemoryJob.id == claimed['id']).with_for_update())
        if job is None or job.status != 'running' or job.lease_epoch != claimed['epoch']:
            return
        _cancel_job(session, job, reason)


def _finish_capture(engine, settings, claimed: dict, operations, extracted_text: str) -> None:
    with Session(engine) as session, session.begin():
        job = session.scalar(select(MemoryJob).where(MemoryJob.id == claimed['id']).with_for_update())
        if job is None or job.status != 'running' or job.lease_epoch != claimed['epoch']:
            return
        subject = session.scalar(select(MemorySubject).where(
            MemorySubject.owner_id == job.owner_id).with_for_update())
        source = session.scalar(select(MemorySource).where(MemorySource.id == job.source_id).with_for_update())
        message = session.get(Message, source.message_id) if source else None
        qa_session = session.get(QASession, message.session_id) if message else None
        if (subject is None or not subject.enabled or not settings.memory_enabled
                or source is None or source.status != 'eligible' or message is None
                or message.role != 'user'
                or qa_session is None or qa_session.deleted_at is not None
                or subject.consent_generation != source.consent_generation
                or (job.consent_generation is not None
                    and subject.consent_generation != job.consent_generation)):
            _cancel_job(session, job, 'revoked_before_apply')
            return
        result = apply_extraction(session, settings=settings, job=job, source=source,
            message=message, subject=subject, session_topic_id=job.topic_hint_id,
            operations=operations, extracted_text=extracted_text)
        applied, supports = int(result['applied']), int(result['supports'])
        conflicts = int(result['conflicts'])
        reasons = [row.get('reason') for row in result['outcomes'] if row.get('reason')]
        if applied or supports:
            job.status = 'succeeded'
            job.error_code = None
        else:
            job.status = 'skipped'
            job.error_code = reasons[0] if reasons else 'no_capture'
        job.lease_owner = None
        job.lease_until = None
        job.updated_at = _now()
        receipts = list(session.scalars(select(MemoryReceipt).where(MemoryReceipt.job_id == job.id)).all())
        for receipt in receipts:
            if applied or supports:
                receipt.status = 'saved'
                receipt.error_code = None
                receipt.message = ('已保存到长期记忆，但存在未决冲突，暂不作为当前事实。'
                                   if conflicts else '已保存到长期记忆。')
            else:
                receipt.status = 'failed'
                receipt.error_code = job.error_code
                receipt.message = '未发现可长期保存的信息，或该内容已被撤销。'
            receipt.updated_at = _now()


def _cleanup_target(session: Session, deletion: MemoryDeletion) -> tuple[MemoryItem, list[UUID]]:
    item = session.get(MemoryItem, deletion.target_id)
    if item is None or item.owner_id != deletion.owner_id:
        raise ValueError('cleanup_target_missing')
    revision_ids = list(session.scalars(select(MemoryRevision.id).where(
        MemoryRevision.item_id == item.id)).all())
    return item, revision_ids


def _all_manifests(session, owner_id):
    """Keyset to EOF; deletion proof may not stop at the newest 5000 rows."""
    cursor = None
    while True:
        query = select(MemoryUseManifest).where(MemoryUseManifest.owner_id == owner_id)
        if cursor is not None:
            query = query.where(MemoryUseManifest.id > cursor)
        rows = session.scalars(query.order_by(MemoryUseManifest.id).limit(200)).all()
        if not rows:
            return
        yield from rows
        cursor = rows[-1].id


def clear_report_claims(job, revision_ids):
    import copy
    removed = {str(value) for value in revision_ids}
    if not job.capture_report:
        return
    report = copy.deepcopy(job.capture_report)
    for unit in report.get('units', []):
        unit['claim_revision_ids'] = [ref for ref in unit.get('claim_revision_ids', [])
                                     if ref not in removed]
    job.capture_report = report


def _clear_capture_claims(session, owner_id, revision_ids):
    for job in session.scalars(select(MemoryJob).where(MemoryJob.owner_id == owner_id,
                                                     MemoryJob.kind == 'capture')):
        clear_report_claims(job, revision_ids)


def verify_cleanup_component(session: Session, deletion: MemoryDeletion, component: str) -> dict:
    """Return coverage proof or raise when the body copy still exists."""
    item, revision_ids = _cleanup_target(session, deletion)
    if component == 'revision_text':
        revisions = list(session.scalars(select(MemoryRevision).where(
            MemoryRevision.id.in_(revision_ids))).all()) if revision_ids else []
        bad = [row for row in revisions if (not row.redacted or row.text_repr
               or row.conditions or row.value != {'redacted': True})]
        if bad or item.current_revision_id is not None:
            raise ValueError('cleanup_proof_revision_text')
        return dict(verified=True, component=component, revisions=len(revisions))
    if component == 'support_quotes':
        supports = list(session.scalars(select(MemoryRevisionSupport).where(
            MemoryRevisionSupport.revision_id.in_(revision_ids))).all()) if revision_ids else []
        bad = [row for row in supports if (row.span_text or row.span_start is not None
               or row.span_end is not None or not row.quote_redacted or row.evidence_map)]
        if bad:
            raise ValueError('cleanup_proof_support_quotes')
        removed = {str(value) for value in revision_ids}
        for job in session.scalars(select(MemoryJob).where(MemoryJob.owner_id == item.owner_id,
                                                         MemoryJob.kind == 'capture')):
            if any(removed.intersection(unit.get('claim_revision_ids', []))
                   for unit in (job.capture_report or {}).get('units', [])):
                raise ValueError('cleanup_proof_capture_report')
        return dict(verified=True, component=component, supports=len(supports))
    if component == 'derived_projections':
        removed = set(map(str,revision_ids))
        active = [row for row in session.scalars(select(MemoryProjection).where(
            MemoryProjection.owner_id == item.owner_id))
            if ((item.topic_id and row.topic_id == item.topic_id) or
                removed.intersection(map(str,row.revision_ids or [])))
            and (row.content or row.revision_ids or row.status == 'active')]
        if active:
            raise ValueError('cleanup_proof_projection')
        return dict(verified=True, component=component, projections=0)
    if component == 'manifests':
        target = str(item.id)
        rows = _all_manifests(session, item.owner_id)
        referenced = 0
        for manifest in rows:
            refs = list(manifest.revision_refs or []) + list(manifest.candidate_refs or [])
            if any(str(row.get('item_id')) == target for row in refs):
                referenced += 1
                if '已删除' not in (manifest.notice or ''):
                    raise ValueError('cleanup_proof_manifest_notice')
                if any(key in row for row in refs for key in ('value', 'value_text', 'quote',
                                                               'text', 'span_text')):
                    raise ValueError('cleanup_proof_manifest_body')
        return dict(verified=True, component=component, manifests=referenced)
    if component == 'source_cache':
        remaining = session.scalar(select(func.count()).select_from(MemoryRevisionSupport).where(
            MemoryRevisionSupport.revision_id.in_(revision_ids))) if revision_ids else 0
        if remaining:
            raise ValueError('cleanup_proof_source_cache')
        return dict(verified=True, component=component, supports=0)
    if component == 'item_identity':
        if (item.deleted_at is None or item.identity_key != '' or item.normalized_scope != {}
                or item.current_revision_id is not None or item.enabled):
            raise ValueError('cleanup_proof_item_identity')
        return dict(verified=True, component=component, identity='cleared')
    if component == 'tombstone_metadata':
        rows = list(session.scalars(select(MemoryTombstone).where(
            MemoryTombstone.item_id == item.id)).all())
        if deletion.tombstone_id and not any(row.id == deletion.tombstone_id for row in rows):
            raise ValueError('cleanup_proof_tombstone_missing')
        for row in rows:
            if set((row.metadata_json or {}).keys()) - {'reason'}:
                raise ValueError('cleanup_proof_tombstone_metadata')
        return dict(verified=True, component=component, tombstones=len(rows))
    raise ValueError('unknown_cleanup_component')


def cleanup_component(session: Session, deletion: MemoryDeletion, component: str) -> dict:
    item, revision_ids = _cleanup_target(session, deletion)
    now = _now()
    if component == 'revision_text':
        if revision_ids:
            session.execute(update(MemoryRevision).where(MemoryRevision.id.in_(revision_ids)).values(
                value={'redacted': True}, text_repr='', conditions=[], redacted=True, redacted_at=now))
        item.current_revision_id = None
        item.invalidated_at = item.invalidated_at or now
        item.updated_at = now
    elif component == 'support_quotes':
        if revision_ids:
            session.execute(update(MemoryRevisionSupport).where(
                MemoryRevisionSupport.revision_id.in_(revision_ids)).values(
                span_start=None, span_end=None, span_text=None, quote_redacted=True,
                evidence_map=None))
        _clear_capture_claims(session, item.owner_id, revision_ids)
    elif component == 'derived_projections':
        removed = set(map(str,revision_ids))
        for row in session.scalars(select(MemoryProjection).where(MemoryProjection.owner_id == item.owner_id)):
            if ((item.topic_id and row.topic_id == item.topic_id) or
                    removed.intersection(map(str,row.revision_ids or []))):
                row.status, row.content, row.revision_ids = 'invalidated', '', []
                row.invalidated_at = row.updated_at = now
    elif component == 'manifests':
        # Manifests hold refs and digests only, never memory bodies.  Keep the
        # refs so the run detail can re-verify each entry and render the
        # deleted state instead of silently dropping the disclosure.
        target = str(item.id)
        rows = _all_manifests(session, item.owner_id)
        for manifest in rows:
            refs = list(manifest.revision_refs or [])
            candidates = list(manifest.candidate_refs or [])
            if any(str(row.get('item_id')) == target for row in refs + candidates):
                from app.modules.memory.contracts import as_manifest_refs, as_candidate_refs
                manifest.revision_refs = as_manifest_refs(refs)
                manifest.candidate_refs = as_candidate_refs(candidates)
                manifest.notice = '该次回答引用的部分个人记忆已删除，详情不再展示其内容。'
                manifest.updated_at = now
    elif component == 'source_cache':
        if revision_ids:
            session.execute(delete(MemoryRevisionSupport).where(
                MemoryRevisionSupport.revision_id.in_(revision_ids)))
    elif component == 'item_identity':
        item.identity_key = ''
        item.normalized_scope = {}
        item.current_revision_id = None
        item.enabled = False
        item.updated_at = now
    elif component == 'tombstone_metadata':
        session.execute(update(MemoryTombstone).where(MemoryTombstone.item_id == item.id).values(
            metadata_json={'reason': 'user_deleted'}))
    else:
        raise ValueError('unknown_cleanup_component')
    session.flush()
    return verify_cleanup_component(session, deletion, component)


def _run_cleanup(engine, settings, claimed: dict) -> None:
    with Session(engine) as session, session.begin():
        job = session.scalar(select(MemoryJob).where(MemoryJob.id == claimed['id']).with_for_update())
        if job is None or job.status != 'running' or job.lease_epoch != claimed['epoch']:
            return
        deletion = session.scalar(select(MemoryDeletion).where(
            MemoryDeletion.id == job.deletion_id).with_for_update())
        if deletion is None:
            job.status = 'failed'
            job.error_code = 'deletion_missing'
            job.lease_owner = job.lease_until = None
            return
        components = list(session.scalars(select(MemoryCleanupComponent).where(
            MemoryCleanupComponent.deletion_id == deletion.id).order_by(
            MemoryCleanupComponent.component).with_for_update()).all())
        error_code = None
        for component in components:
            if component.status == 'completed':
                continue
            component.attempts += 1
            component.updated_at = _now()
            try:
                proof = cleanup_component(session, deletion, component.component)
                if not isinstance(proof, dict) or not proof.get('verified'):
                    raise ValueError('cleanup_proof_missing')
                component.proof = proof
                component.status = 'completed'
                component.completed_at = _now()
                component.error_code = None
            except Exception:
                error_code = 'cleanup_failed'
                component.status = 'pending'
                component.error_code = error_code
                component.proof = {}
                if component.attempts >= settings.memory_cleanup_max_attempts or _now() >= _utc(component.deadline_at):
                    component.status = 'failed'
        if all(component.status == 'completed' for component in components):
            deletion.status = 'completed'
            deletion.completed_at = _now()
            deletion.error_code = None
            job.status = 'succeeded'
            job.error_code = None
            job.lease_owner = job.lease_until = None
        elif any(component.status == 'failed' for component in components):
            deletion.status = 'failed'
            deletion.error_code = error_code or 'cleanup_failed'
            job.status = 'failed'
            job.error_code = deletion.error_code
            job.lease_owner = job.lease_until = None
        else:
            job.error_code = error_code
            _schedule_retry(session, job, settings, error_code or 'cleanup_pending',
                            settings.memory_cleanup_retry_seconds)
        job.updated_at = _now()


def process_memory_job(settings, job_id) -> None:
    from sqlalchemy import create_engine
    engine = create_engine(sync_url(settings.database_url), pool_pre_ping=True)
    try:
        claimed = claim_job(engine, settings, UUID(str(job_id)))
        if claimed is None:
            return
        if claimed['kind'] == 'capture':
            _run_capture(engine, settings, claimed)
        elif claimed['kind'] == 'cleanup':
            _run_cleanup(engine, settings, claimed)
        else:
            with Session(engine) as session, session.begin():
                job = session.get(MemoryJob, claimed['id'])
                if job is not None and job.status == 'running' and job.lease_epoch == claimed['epoch']:
                    job.status = 'failed'
                    job.error_code = 'unknown_job_kind'
                    job.lease_owner = job.lease_until = None
    finally:
        engine.dispose()


def recover_memory_jobs(engine, settings, now=None) -> int:
    now = now or _now()
    count = 0
    with Session(engine) as session, session.begin():
        expired = list(session.scalars(select(MemoryJob).where(
            MemoryJob.status == 'running', MemoryJob.lease_until < now).with_for_update(
            skip_locked=True)).all())
        for job in expired:
            job.status = 'queued'
            job.available_at = now
            job.lease_owner = None
            job.lease_until = None
            job.lease_epoch += 1
            job.updated_at = now
        jobs = list(session.scalars(select(MemoryJob).where(
            MemoryJob.status == 'queued', MemoryJob.available_at <= now
        ).order_by(MemoryJob.available_at).limit(100).with_for_update(skip_locked=True)).all())
        for job in jobs:
            events = list(session.scalars(select(MemoryOutbox).where(
                MemoryOutbox.job_id == job.id).order_by(MemoryOutbox.dispatch_no.desc())).all())
            if any(event.published_at is None and event.cancelled_at is None for event in events):
                continue
            latest = events[0] if events else None
            if (latest is not None and latest.published_at is not None
                    and _utc(latest.published_at) + timedelta(seconds=settings.memory_job_lease_seconds) > now):
                continue
            session.add(MemoryOutbox(job_id=job.id, dispatch_no=(latest.dispatch_no + 1 if latest else 1),
                                     available_at=now))
            count += 1
    return count


class MemoryDispatcher:
    """Publishes memory outbox rows; never trusts Celery for job state."""

    def __init__(self, settings, publisher):
        from sqlalchemy import create_engine
        self.settings, self.publisher = settings, publisher
        self.engine = create_engine(sync_url(settings.database_url), pool_pre_ping=True)
        self.last_recovery = None

    def close(self):
        self.engine.dispose()

    def tick(self) -> int:
        now = _now()
        if self.last_recovery is None or (now - self.last_recovery).total_seconds() >= self.settings.memory_job_lease_seconds:
            recover_memory_jobs(self.engine, self.settings, now)
            self.last_recovery = now
        sent = 0
        for _ in range(10):
            with Session(self.engine) as session, session.begin():
                event = session.scalar(select(MemoryOutbox).join(
                    MemoryJob, MemoryJob.id == MemoryOutbox.job_id).where(
                    MemoryOutbox.published_at.is_(None), MemoryOutbox.cancelled_at.is_(None),
                    MemoryOutbox.available_at <= _now(), MemoryJob.status == 'queued',
                    MemoryJob.available_at <= _now()).order_by(
                    MemoryOutbox.available_at).limit(1).with_for_update(skip_locked=True))
                if event is None:
                    break
                event.attempts += 1
                job = session.get(MemoryJob, event.job_id)
                if job is None or job.status != 'queued':
                    event.cancelled_at = _now()
                    continue
                try:
                    self.publisher.publish(TASK_NAME, str(job.id), str(event.id))
                except Exception:
                    event.last_error_code = 'broker_unavailable'
                    event.available_at = _now() + timedelta(seconds=min(2 ** min(event.attempts, 5), 30))
                    break
                event.published_at = _now()
                event.last_error_code = None
                sent += 1
        return sent
