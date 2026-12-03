"""Session-owned attachments; no knowledge-base/document/index side effects."""
import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import ApiError
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.conversations.service import get_session
from app.modules.attachments.models import Attachment, AttachmentBatch, AttachmentAttempt, AttachmentGeneration, AttachmentArtifact
from app.modules.attachments.contracts import (AttachmentResponse, AttachmentUploadResult, AttachmentUploadItem, AttachmentError, AttachmentCoverage, AttachmentCandidate, AttachmentSkipped, AttachmentCollection, AttachmentParsingEvent, AttachmentSource, canonical_ids)
from app.modules.tasks.models import ProcessingTask, TaskStep, TaskOutbox
from app.modules.documents.validation import resolve_parsers
from app.processing.formats import BY_FORMAT
from app.processing.formats.probes import validate_file
from app.modules.attachments.storage import read_verified


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def enabled(settings):
    if not settings.attachment_enabled:
        raise ApiError(503, 'attachments_not_ready', '会话附件尚未启用。')


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def expired(item):
    return utc(item.expires_at) <= datetime.now(UTC)


def response(item):
    return AttachmentResponse(id=item.id, session_id=item.session_id, workspace_id=item.workspace_id, batch_id=item.batch_id, client_id=item.client_id, filename=item.filename, format=item.format, media_type=item.media_type, size_bytes=item.size_bytes, source_hash=item.source_hash, parser=item.parser, parse_status='expired' if expired(item) else item.parse_status, attempt_id=item.current_attempt_id, generation_id=item.current_generation_id, coverage=item.coverage or {}, diagnostics=item.diagnostics or [], error=item.error or None, expires_at=item.expires_at, created_at=item.created_at)


async def attachment(db, sid, aid, *, active=True, lock=False):
    await get_session(db, sid, lock=lock)
    query = select(Attachment).where(Attachment.id == aid, Attachment.session_id == sid, Attachment.workspace_id == SHARED_WORKSPACE_ID, Attachment.deleted_at.is_(None))
    item = await db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise ApiError(404, 'attachment_not_found', '找不到此会话附件。')
    if active and expired(item):
        raise ApiError(410, 'attachment_expired', '附件已过期，请重新上传。')
    return item


async def validate_attachment_scope(db: AsyncSession, sid: UUID, attachment_ids: list[UUID]) -> list[Attachment]:
    await get_session(db, sid)
    result = []
    for aid in canonical_ids(attachment_ids):
        item = await attachment(db, sid, aid)
        if item.parse_status not in {'queued', 'parsing', 'ready', 'partially_ready'}:
            raise ApiError(422, 'attachment_unavailable', '所选附件没有可用内容。')
        result.append(item)
    return result


async def listing(db, sid):
    await get_session(db, sid)
    items = (await db.scalars(select(Attachment).where(Attachment.session_id == sid, Attachment.workspace_id == SHARED_WORKSPACE_ID, Attachment.deleted_at.is_(None)).order_by(Attachment.created_at, Attachment.id))).all()
    return {'items': [response(item) for item in items]}


def upload_identity(upload, max_bytes):
    upload.file.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := upload.file.read(1024 * 1024):
        size += len(chunk)
        if size > max_bytes:
            raise ApiError(413, 'file_too_large', '单个文件超过大小限制。')
        digest.update(chunk)
    upload.file.seek(0)
    return {'filename': upload.filename, 'sha256': digest.hexdigest(), 'size': size}


async def new_attempt(db, item, request_id, settings, *, previous=None):
    from app.modules.ingestion.service import attempt_snapshot
    from app.processing.engines.registry import get_engine
    from app.processing.normalization.pipeline import PIPELINE_VERSION
    snapshot, digest = attempt_snapshot(item.config_snapshot, get_engine(item.parser, settings), settings)
    attempt = AttachmentAttempt(id=uuid4(), attachment_id=item.id, request_id=request_id, sequence=previous.sequence + 1 if previous else 1, previous_attempt_id=previous.id if previous else None, parser=item.parser, phase='preparing', config_snapshot=snapshot, config_fingerprint=digest)
    if previous and previous.remote_batch_id and previous.phase in {'prepared', 'waiting', 'upload_unknown', 'uploading', 'result_available'} and (previous.error or {}).get('code') != 'provider_parse_failed':
        # Recover the known remote identity by polling only; never create or upload again.
        attempt.phase = 'result_available' if previous.result_url else 'waiting'
        attempt.remote_batch_id, attempt.result_url = previous.remote_batch_id, previous.result_url
        attempt.wait_deadline = datetime.now(UTC) + timedelta(seconds=settings.mineru_wait_seconds)
        attempt.config_snapshot = {**snapshot, 'remote_attempt_id': str(previous.config_snapshot.get('remote_attempt_id', previous.id))}
        attempt.config_fingerprint = fingerprint(attempt.config_snapshot)
    db.add(attempt)
    await db.flush()
    task = await db.scalar(select(ProcessingTask).where(ProcessingTask.attachment_id == item.id))
    if task is None:
        task = ProcessingTask(id=uuid4(), attachment_id=item.id)
        db.add(task)
        await db.flush()
    task.status, task.stage, task.error_code, task.error_message = 'queued', 'waiting_attachment_dispatch', None, None
    task.config_snapshot, task.config_fingerprint = attempt.config_snapshot, attempt.config_fingerprint
    step = TaskStep(id=uuid4(), task_id=task.id, kind='attachment:' + str(attempt.id))
    db.add(step)
    await db.flush()
    attempt.step_id = step.id
    generation = AttachmentGeneration(id=uuid4(), attachment_id=item.id, attempt_id=attempt.id, source_hash=item.source_hash, pipeline_version=PIPELINE_VERSION)
    db.add(generation)
    db.add(TaskOutbox(id=uuid4(), step_id=step.id))
    item.current_attempt_id, item.current_generation_id = attempt.id, generation.id
    item.parse_status, item.error, item.coverage, item.diagnostics = 'queued', {}, {}, []
    await db.flush()


async def register_upload(db, sid, manifest, uploads, store, settings):
    enabled(settings)
    if len(uploads) != len(manifest.client_ids) or not 1 <= len(uploads) <= settings.upload_max_files:
        raise ApiError(422, 'invalid_upload_manifest', '文件数与 client_ids 不一致或超过上限。')
    identities = []
    for upload in uploads:
        identities.append(await asyncio.to_thread(upload_identity, upload, settings.upload_max_batch_bytes))
    if sum(v['size'] for v in identities) > settings.upload_max_batch_bytes:
        raise ApiError(413, 'batch_too_large', '本批文件总大小超过限制。')
    digest = fingerprint({'manifest': manifest.model_dump(mode='json'), 'files': identities})
    session = await get_session(db, sid, lock=True)
    old = await db.scalar(select(AttachmentBatch).where(AttachmentBatch.session_id == sid, AttachmentBatch.request_id == manifest.request_id))
    if old:
        if old.payload_hash != digest:
            raise ApiError(409, 'idempotency_conflict', '请求标识已用于不同上传内容。')
        return AttachmentUploadResult(request_id=manifest.request_id, batch_id=old.id, items=old.results)
    batch = AttachmentBatch(id=uuid4(), session_id=sid, workspace_id=session.workspace_id, request_id=manifest.request_id, payload_hash=digest)
    db.add(batch)
    await db.flush()
    items = []
    for cid, upload, identity in zip(manifest.client_ids, uploads, identities, strict=True):
        key = None
        try:
            async with db.begin_nested():
                validated = await asyncio.to_thread(validate_file, upload.file, upload.filename, settings.upload_max_file_bytes, settings.upload_validation_timeout_seconds)
                if (validated.sha256, validated.size) != (identity['sha256'], identity['size']):
                    raise ApiError(409, 'source_version_mismatch', '上传文件在校验期间发生变化。')
                # Batch options apply only to their file format. An unavailable
                # override or PDF-only option must not fail another upload item.
                options = manifest.model_dump(exclude_unset=True, exclude={'pdf_force_scanned'} if validated.format != 'pdf' else set())
                options['parser_overrides'] = {key: value for key, value in manifest.parser_overrides.items() if key == validated.format}
                engine = options['parser_overrides'].get(validated.format, BY_FORMAT[validated.format].default_engine)
                # Older attachment clients always send false; only builtin PDF
                # consumes that disabled flag. True still goes through validation.
                if engine != 'builtin' and options.get('pdf_force_scanned') is False:
                    options.pop('pdf_force_scanned')
                scoped_manifest = type(manifest).model_validate(options)
                # Attachment uploads may omit MinerU's mode. Resolve on a copy so
                # request identity remains the raw manifest, not a runtime default.
                if engine == 'mineru_cloud' and manifest.mineru_mode is None:
                    scoped_manifest = scoped_manifest.model_copy(update={'mineru_mode': settings.mineru_default_mode})
                routes = await asyncio.to_thread(resolve_parsers, [validated.format], scoped_manifest, {}, settings)
                route = routes[validated.format]
                if route['engine'] == 'mineru_cloud' and manifest.mineru_mode is None:
                    route['sources']['mineru_mode'] = 'system_default'
                snapshot = {'parser': route, 'page_count': validated.pages}
                existing = await db.scalar(select(Attachment).where(Attachment.session_id == sid, Attachment.client_id == cid))
                if existing:
                    if existing.deleted_at or expired(existing) or (existing.filename, existing.source_hash, existing.config_snapshot) != (validated.filename, validated.sha256, snapshot):
                        raise ApiError(409, 'idempotency_conflict', 'client_id 已用于不同附件。')
                    items.append(AttachmentUploadItem(client_id=cid, filename=upload.filename, attachment=response(existing)))
                    continue
                aid = uuid4()
                key = f'attachments/{sid}/{aid}/original/{uuid4()}'
                await asyncio.to_thread(store.put_artifact, key, upload.file, validated.size, validated.media_type)
                item = Attachment(id=aid, session_id=sid, workspace_id=session.workspace_id, batch_id=batch.id, client_id=cid, filename=validated.filename, format=validated.format, media_type=validated.media_type, size_bytes=validated.size, source_hash=validated.sha256, bucket=settings.minio_bucket, object_key=key, parser=route['engine'], config_snapshot=snapshot, expires_at=datetime.now(UTC) + timedelta(hours=settings.attachment_ttl_hours))
                db.add(item)
                await db.flush()
                await new_attempt(db, item, manifest.request_id, settings)
                items.append(AttachmentUploadItem(client_id=cid, filename=upload.filename, attachment=response(item)))
        except Exception as error:
            if key:
                try:
                    await asyncio.to_thread(store.remove, key)
                except Exception:
                    pass
            err = AttachmentError(code=error.code, message=error.message) if isinstance(error, ApiError) else AttachmentError(code='upload_unavailable', message='此文件上传失败，请重试。')
            items.append(AttachmentUploadItem(client_id=cid, filename=upload.filename or '', error=err))
    batch.results = [item.model_dump(mode='json') for item in items]
    # An uncertain COMMIT never compensates objects referenced by a possibly committed row.
    await db.commit()
    return AttachmentUploadResult(request_id=manifest.request_id, batch_id=batch.id, items=items)


async def retry(db, sid, aid, payload, settings):
    enabled(settings)
    item = await attachment(db, sid, aid, lock=True)
    old = await db.scalar(select(AttachmentAttempt).where(AttachmentAttempt.attachment_id == aid, AttachmentAttempt.request_id == payload.request_id))
    if old:
        if old.previous_attempt_id != payload.expected_attempt_id:
            raise ApiError(409, 'idempotency_conflict', '重试请求标识已用于其他尝试。')
        saved = next((v['response'] for v in old.warnings if v.get('kind') == 'retry_response'), None)
        if saved:
            return AttachmentResponse.model_validate(saved)
        generation = await db.scalar(select(AttachmentGeneration).where(AttachmentGeneration.attempt_id == old.id))
        value = response(item).model_copy(update={'attempt_id': old.id, 'generation_id': generation.id, 'parse_status': generation.status, 'coverage': AttachmentCoverage.model_validate(generation.coverage or {}), 'diagnostics': generation.diagnostics or [], 'error': AttachmentError.model_validate(generation.error) if generation.error else None})
        return value
    if item.current_attempt_id != payload.expected_attempt_id:
        raise ApiError(409, 'attachment_attempt_conflict', '当前解析尝试已改变。')
    previous = await db.get(AttachmentAttempt, item.current_attempt_id)
    effective_partial = item.parse_status == 'partially_ready' and any(v.get('status') == 'failed' for v in (item.coverage or {}).get('missing', []))
    if (item.parse_status != 'failed' and not effective_partial) or previous.phase in {'submitting', 'submission_unknown'}:
        raise ApiError(422, 'attachment_unavailable', '当前状态不支持重试；远端创建结果不明需人工核对。')
    await new_attempt(db, item, payload.request_id, settings, previous=previous)
    attempt = await db.get(AttachmentAttempt, item.current_attempt_id)
    result = response(item)
    attempt.warnings = [{'kind': 'retry_response', 'response': result.model_dump(mode='json')}]
    await db.commit()
    return result


async def resolve_generation(db, item, version, attempt_id=None, generation_id=None):
    if version != item.source_hash:
        raise ApiError(409, 'source_version_mismatch', '原件版本不匹配。')
    query = select(AttachmentGeneration).where(AttachmentGeneration.attachment_id == item.id)
    if generation_id:
        query = query.where(AttachmentGeneration.id == generation_id)
    elif attempt_id:
        query = query.where(AttachmentGeneration.attempt_id == attempt_id)
    else:
        query = query.where(AttachmentGeneration.id == item.current_generation_id)
    generation = await db.scalar(query)
    if not generation or (attempt_id and generation.attempt_id != attempt_id) or generation.source_hash != version:
        raise ApiError(409, 'source_version_mismatch', '解析尝试与代次不匹配。')
    if generation.status not in {'ready', 'partially_ready', 'no_text_content'}:
        raise ApiError(422, 'attachment_unavailable', '该代次没有可用解析产物。')
    return generation


async def read_bundle(db, store, generation):
    artifact = await db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.generation_id == generation.id, AttachmentArtifact.attachment_id == generation.attachment_id, AttachmentArtifact.attempt_id == generation.attempt_id, AttachmentArtifact.name == '__context.json'))
    if not artifact:
        raise ApiError(409, 'source_version_mismatch', '缺少指定代次的解析产物。')
    return json.loads(await asyncio.to_thread(read_verified, store, artifact))


async def get_attachment_source(db, store, sid: UUID, aid: UUID, *, version: str, attempt_id: UUID | None = None, generation_id: UUID | None = None) -> AttachmentSource:
    item = await attachment(db, sid, aid)
    generation = await resolve_generation(db, item, version, attempt_id, generation_id)
    bundle = await read_bundle(db, store, generation)
    return AttachmentSource(attachment_id=aid, session_id=sid, filename=item.filename, format=item.format, source_hash=version, attempt_id=generation.attempt_id, generation_id=generation.id, **{k: bundle[k] for k in ('units', 'segments', 'diagnostics', 'resources', 'manifest')})


async def original(db, store, sid, aid, version):
    item = await attachment(db, sid, aid)
    if item.source_hash != version:
        raise ApiError(409, 'source_version_mismatch', '原件版本不匹配。')
    return await asyncio.to_thread(read_verified, store, item), item.media_type


async def resource(db, store, sid, aid, name, version, attempt_id, generation_id):
    from app.processing.normalization.result import safe_name
    try:
        if safe_name(name) != name:
            raise ValueError()
    except Exception:
        raise ApiError(404, 'resource_not_found', '找不到该资源。') from None
    item = await attachment(db, sid, aid)
    generation = await resolve_generation(db, item, version, attempt_id, generation_id)
    row = await db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.attachment_id == aid, AttachmentArtifact.attempt_id == attempt_id, AttachmentArtifact.generation_id == generation.id, AttachmentArtifact.name == name, AttachmentArtifact.kind == 'resource'))
    if not row or row.media_type not in {'image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/tiff', 'image/webp'}:
        raise ApiError(404, 'resource_not_found', '找不到可内联读取的图片资源。')
    return await asyncio.to_thread(read_verified, store, row), row.media_type


async def collect_attachment_context(*, factory, settings, sid: UUID, attachment_ids: list[UUID], deadline: float, cancel_check, on_progress=None, expected_attempt_ids: dict[UUID, UUID] | None = None) -> AttachmentCollection:
    from app.integrations.minio import MinioObjectStore
    enabled(settings)
    started = time.monotonic()
    deadline = min(deadline, started + min(settings.attachment_wait_timeout_seconds, 60))
    pending = canonical_ids(attachment_ids)
    result = AttachmentCollection()
    attempts = {UUID(str(k)): UUID(str(v)) for k, v in (expected_attempt_ids or {}).items()}
    store = await asyncio.to_thread(MinioObjectStore, settings)
    try:
        while pending:
            if await cancel_check():
                raise asyncio.CancelledError()
            waiting = []
            for aid in pending:
                async with factory() as db:
                    try:
                        item = await attachment(db, sid, aid)
                        if aid not in attempts:
                            attempts[aid] = item.current_attempt_id
                        frozen_attempt = await db.scalar(select(AttachmentAttempt).where(AttachmentAttempt.id == attempts[aid], AttachmentAttempt.attachment_id == aid))
                        if frozen_attempt is None:
                            raise ApiError(404, 'attachment_attempt_not_found', '找不到此附件的解析尝试。')
                        generation = await db.scalar(select(AttachmentGeneration).where(AttachmentGeneration.attachment_id == aid, AttachmentGeneration.attempt_id == frozen_attempt.id))
                        state = generation.status if generation else 'queued'
                        if state in {'ready', 'partially_ready'}:
                            if generation.source_hash != item.source_hash:
                                raise ApiError(409, 'source_version_mismatch', '解析代次的原件身份不匹配。')
                            bundle = await read_bundle(db, store, generation)
                            if not bundle['text'].strip() or hashlib.sha256(bundle['text'].encode()).hexdigest() != bundle['content_hash']:
                                raise ApiError(409, 'source_version_mismatch', '解析文字校验失败。')
                            result.candidates.append(AttachmentCandidate(attachment_id=aid, session_id=sid, filename=item.filename, format=item.format, source_hash=item.source_hash, attempt_id=generation.attempt_id, generation_id=generation.id, text=bundle['text'], content_hash=bundle['content_hash'], units=bundle.get('units', []), segments=bundle.get('segments', []), source_locations=bundle['locations'], coverage=generation.coverage))
                        elif state in {'queued', 'parsing'} and time.monotonic() < deadline:
                            waiting.append(aid)
                        else:
                            reason = 'attachment_timeout' if state in {'queued', 'parsing'} else state
                            result.skipped.append(AttachmentSkipped(attachment_id=aid, filename=item.filename, reason=reason, message='本轮未取得此附件的可用内容。'))
                    except ApiError as error:
                        if error.status_code in {404, 409}:
                            raise
                        result.skipped.append(AttachmentSkipped(attachment_id=aid, filename='', reason=error.code, message=error.message))
            pending = waiting
            if on_progress:
                await on_progress(AttachmentParsingEvent(attachment_ids=canonical_ids(attachment_ids), ready_ids=[v.attachment_id for v in result.candidates], skipped=result.skipped, waiting=bool(pending), timeout_seconds=max(0, min(60, deadline - time.monotonic()))))
            if pending:
                await asyncio.sleep(min(.1, max(0, deadline - time.monotonic())))
        result.waited_seconds = time.monotonic() - started
        return result
    finally:
        await asyncio.to_thread(store.close)
