"""One-shot capture units with a durable budget and a short sync send guard."""
from __future__ import annotations

import copy
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.integrations.models.chat import Models
from app.integrations.models.memory_transport import SyncMemoryBoundary, sync_boundary
from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import evidence, policy
from app.modules.memory.extraction import ExtractionFailure, extract_operations
from app.modules.memory.models import MemoryJob, MemorySource, MemorySubject, MemoryTopic, MemoryReceipt
from app.modules.telemetry.context import TraceScope, bind_trace, span_purpose
from app.modules.telemetry.sink import SyncSpanSink, content_store


def now():
    return datetime.now(UTC)


def utc(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def _context(session, job, settings):
    account = session.get(Account, job.owner_id, populate_existing=True)
    subject = session.scalar(select(MemorySubject).where(
        MemorySubject.owner_id == job.owner_id).with_for_update())
    source = session.scalar(select(MemorySource).where(
        MemorySource.id == job.source_id).with_for_update())
    message = session.get(Message, source.message_id) if source else None
    conversation = session.get(QASession, message.session_id) if message else None
    from app.core.identity import SHARED_WORKSPACE_ID
    if (not settings.memory_enabled or not account or not account.enabled or account.must_change_password
            or not subject or not subject.enabled or not source
            or source.status != 'eligible' or not message or message.role != 'user'
            or not conversation or conversation.deleted_at is not None
            or conversation.principal_id != job.owner_id or source.owner_id != job.owner_id
            or source.workspace_id != SHARED_WORKSPACE_ID
            or conversation.workspace_id != SHARED_WORKSPACE_ID
            or policy.sha(message.content or '') != source.message_content_hash
            or source.consent_generation != subject.consent_generation
            or job.consent_generation not in (None, subject.consent_generation)):
        raise ExtractionFailure('revoked_before_capture')
    return subject, source, message


def _report(source, original, settings, *, legacy_unknown=False):
    units = evidence.make_units(original, settings)
    if legacy_unknown:
        for unit in units:
            if unit['status'] == 'pending':
                unit.update(status='not_processed', reason='legacy_attempt_unknown')
    return dict(version=1, status='partial', source_id=str(source.id),
        source_message_sha256=source.message_content_hash, calls_reserved=0,
        elapsed_ms_reserved=0, units=units, attempts=[], reason=None)


def _job(session, claimed):
    # Serialize account disable/password reset with every local apply commit,
    # not just with the network body. Account is always before Job/Subject.
    session.scalar(select(Account).where(Account.id == claimed['owner_id']).with_for_update(read=True))
    row = session.scalar(select(MemoryJob).where(MemoryJob.id == claimed['id']).with_for_update())
    if (not row or row.status != 'running' or row.lease_epoch != claimed['epoch']
            or not row.lease_until or utc(row.lease_until) <= now()):
        raise ExtractionFailure('capture_lease_lost')
    return row


def _complete_report(session, job):
    report = copy.deepcopy(job.capture_report)
    complete = all(u['status'] in ('captured', 'no_capture') for u in report['units'])
    report['status'] = 'complete' if complete else 'partial'
    saved = any(u.get('claim_revision_ids') for u in report['units'])
    job.status = 'succeeded' if saved else 'skipped'
    job.error_code = None if complete else 'partial_capture'
    job.lease_owner = job.lease_until = None
    job.updated_at = now()
    job.capture_report = report
    for receipt in session.scalars(select(MemoryReceipt).where(MemoryReceipt.job_id == job.id)):
        receipt.status = 'saved' if saved else 'failed'
        receipt.error_code = job.error_code or (None if saved else 'no_capture')
        receipt.message = ('已保存到长期记忆。' if complete and saved else
                           '部分内容已保存，另有内容未完整确认。' if saved else
                           '本次未保存完整记忆，请在管理页核对。')
        receipt.updated_at = now()


def run_capture(engine, settings, claimed):
    from app.modules.memory.jobs import _cancel_context
    from app.modules.memory.capture import apply_extraction
    # Initialize the journal before constructing a model request. No provider
    # work is permitted while these Job/Subject/Source locks are held.
    try:
        with Session(engine) as session, session.begin():
            job = _job(session, claimed)
            # Background extraction is traced under the run that triggered it.
            trace = TraceScope(trace_id=job.trace_id, account_id=job.owner_id,
                sink=SyncSpanSink(engine, content_store(settings), settings), background=True)
            _, source, message = _context(session, job, settings)
            if job.capture_report is None:
                job.capture_report = _report(source, message.content or '', settings,
                                             legacy_unknown=job.attempts > 1)
            report = copy.deepcopy(job.capture_report)
            if report.get('source_message_sha256') != source.message_content_hash:
                raise ExtractionFailure('source_changed')
            # A crashed started attempt is unknown and consumes its reservation.
            for attempt in report['attempts']:
                if attempt['status'] == 'started':
                    attempt['status'] = 'unknown'
                    for unit in report['units']:
                        if unit['unit_id'] in attempt['unit_ids']:
                            unit.update(status='uncertain', reason='unknown_delivery')
            job.capture_report = report
    except ExtractionFailure as error:
        _cancel_context(engine, claimed, error.code)
        return

    # Clients (including TLS/SDK construction) are prepared outside every lock.
    models = Models(settings)
    guard = Session(engine)
    try:
        models._private_chat()
        wall_deadline = time.monotonic() + settings.memory_capture_total_timeout_seconds
        while True:
            try:
                with Session(engine) as session, session.begin():
                    job = _job(session, claimed)
                    subject, source, message = _context(session, job, settings)
                    original = message.content or ''
                    report = copy.deepcopy(job.capture_report)
                    pending = [u for u in report['units'] if u['status'] == 'pending']
                    remaining_ms = min(int((wall_deadline - time.monotonic()) * 1000),
                        int(settings.memory_capture_total_timeout_seconds * 1000) - report['elapsed_ms_reserved'])
                    if (not pending or report['calls_reserved'] >= settings.memory_capture_max_calls
                            or remaining_ms <= 0):
                        for unit in pending:
                            unit.update(status='not_processed', reason='budget_exceeded')
                        job.capture_report = report
                        _complete_report(session, job)
                        return
                    unit = pending[0]
                    call_id = str(uuid4())
                    timeout_ms = min(int(settings.memory_extraction_timeout_seconds * 1000), remaining_ms)
                    attempt = dict(segment_call_id=call_id, unit_ids=[unit['unit_id']],
                        status='started', request_hash=None, timeout_reserved_ms=timeout_ms,
                        elapsed_ms=None)
                    report['attempts'].append(attempt)
                    report['calls_reserved'] += 1
                    report['elapsed_ms_reserved'] += timeout_ms
                    unit['status'] = 'started'
                    job.capture_report = report
                    # A valid lease cannot be taken over during T1/T2.
                    job.lease_until = max(utc(job.lease_until), now() + timedelta(
                        milliseconds=remaining_ms + settings.memory_send_start_timeout_ms + 5000))
                    frozen = dict(owner_id=job.owner_id, source_id=source.id,
                        message_hash=source.message_content_hash, consent=subject.consent_generation,
                        epoch=subject.revocation_epoch, explicit=job.explicit,
                        topic_id=job.topic_hint_id)
                    topic = session.get(MemoryTopic, job.topic_hint_id) if job.topic_hint_id else None
                    topic_data = (dict(id=str(topic.id), name=topic.name, status=topic.status)
                        if topic and topic.owner_id == job.owner_id and topic.status == 'active' else None)
            except ExtractionFailure as error:
                _cancel_context(engine, claimed, error.code)
                return

            def admit():
                if guard.bind.dialect.name == 'postgresql':
                    guard.execute(text(f'SET LOCAL lock_timeout = {settings.memory_send_lock_timeout_ms}'))
                    guard.execute(text(f'SET LOCAL statement_timeout = {settings.memory_send_start_timeout_ms}'))
                account = guard.scalar(select(Account).where(Account.id == frozen['owner_id'])
                                       .with_for_update(read=True))
                subject = guard.scalar(select(MemorySubject).where(
                    MemorySubject.owner_id == frozen['owner_id']).with_for_update())
                job = guard.get(MemoryJob, claimed['id'], populate_existing=True)
                source = guard.get(MemorySource, frozen['source_id'], populate_existing=True)
                message = guard.get(Message, source.message_id, populate_existing=True) if source else None
                conversation = guard.get(QASession, message.session_id, populate_existing=True) if message else None
                clock = guard.scalar(select(func.clock_timestamp())) if guard.bind.dialect.name == 'postgresql' else now()
                horizon = clock + timedelta(milliseconds=settings.memory_send_start_timeout_ms)
                if (not account or not account.enabled or account.must_change_password
                        or not subject or not subject.enabled or subject.revocation_epoch != frozen['epoch']
                        or subject.consent_generation != frozen['consent'] or not job
                        or job.status != 'running' or job.lease_epoch != claimed['epoch']
                        or not job.lease_until or utc(job.lease_until) <= horizon
                        or not source or source.status != 'eligible' or not message
                        or source.owner_id != frozen['owner_id'] or message.role != 'user'
                        or source.consent_generation != frozen['consent']
                        or policy.sha(message.content or '') != frozen['message_hash']
                        or not conversation or conversation.deleted_at is not None
                        or conversation.principal_id != frozen['owner_id']
                        or conversation.workspace_id != source.workspace_id):
                    raise ExtractionFailure('revoked_before_dispatch')

            boundary = SyncMemoryBoundary(admit=admit, release=guard.commit,
                start_timeout_seconds=settings.memory_send_start_timeout_ms / 1000,
                call_deadline=time.monotonic() + timeout_ms / 1000)
            token = sync_boundary.set(boundary)
            started = time.monotonic()
            result, failure = None, None
            observation = {}
            try:
                with bind_trace(trace), span_purpose('memory_extract'):
                    result = extract_operations(settings, text=original,
                        topics=[topic_data] if topic_data else [], current_topic=topic_data,
                        candidates=[], explicit=frozen['explicit'], units=evidence.public_units([unit], original),
                        models=models, timeout=timeout_ms / 1000)
                observation = result._provider_observation
                if not boundary.body_written_at:
                    raise ExtractionFailure('capture_transport_unverified')
            except Exception as error:
                failure = error.code if isinstance(error, ExtractionFailure) else 'extraction_provider_error'
                observation = getattr(error, 'observation', {})
            finally:
                guard.rollback()
                sync_boundary.reset(token)
                boundary.expected_messages = None
            elapsed_ms = min(timeout_ms, max(0, int((time.monotonic() - started) * 1000)))

            try:
                with Session(engine) as session, session.begin():
                    job = _job(session, claimed)
                    subject, source, message = _context(session, job, settings)
                    report = copy.deepcopy(job.capture_report)
                    attempt = next(a for a in report['attempts'] if a['segment_call_id'] == call_id)
                    target = next(u for u in report['units'] if u['unit_id'] == unit['unit_id'])
                    known = result is not None or (boundary.response_started_at is not None
                        and failure in ('extraction_schema_invalid', 'extraction_invalid_json',
                                        'extraction_invalid_shape', 'extraction_coverage_invalid'))
                    known = known or (boundary.response_started_at is not None and failure == 'extraction_output_limit')
                    attempt.update(status='completed' if known else 'unknown',
                        request_hash=boundary.request_body_sha256, transport=boundary.summary(),
                        provider=observation,
                        elapsed_ms=elapsed_ms if known else None)
                    if known:
                        report['elapsed_ms_reserved'] -= timeout_ms - elapsed_ms
                    if failure:
                        target.update(status='uncertain', reason=failure)
                    else:
                        coverage = result.input_units[0]
                        applied = apply_extraction(session, settings=settings, job=job, source=source,
                            message=message, subject=subject, session_topic_id=job.topic_hint_id,
                            operations=result.operations, extracted_text=evidence.redacted_mapping(original)[0],
                            input_units=[unit])
                        bad = [r for r in applied['outcomes'] if r['status'] in ('rejected', 'skipped', 'conflict')]
                        revision_ids = {r['revision_id'] for r in applied['outcomes'] if r.get('revision_id')}
                        if applied['supports'] and not revision_ids:
                            from app.modules.memory.models import MemoryItem
                            for outcome in applied['outcomes']:
                                if outcome.get('item_id'):
                                    from uuid import UUID
                                    item = session.get(MemoryItem, UUID(outcome['item_id']))
                                    if item and item.current_revision_id:
                                        revision_ids.add(str(item.current_revision_id))
                        target.update(status='uncertain' if bad else coverage.status,
                            reason=bad[0].get('reason') if bad else coverage.reason,
                            claim_revision_ids=sorted(revision_ids))
                    job.capture_report = report
            except ExtractionFailure as error:
                _cancel_context(engine, claimed, error.code)
                return
    finally:
        guard.close()
        models.close_sync()
