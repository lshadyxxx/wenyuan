import asyncio
import hashlib
import json
import logging
from uuid import UUID, uuid4

import anyio

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.processing.chunking.config import ChunkOverrides
from app.modules.chunks.configuration import validated_config
from app.modules.documents.queries import document_query
from app.modules.documents.models import Document, SourceFile, UploadBatch
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStep
from app.core.identity import SHARED_WORKSPACE_ID
from app.processing.formats.probes import ValidatedFile
from app.modules.documents.validation import resolve_parsers
from app.modules.documents.contracts import DocumentResponse, TaskResponse, UploadManifest, UploadResult
from app.core.errors import ApiError

logger = logging.getLogger(__name__)


def fingerprint(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


async def lock_knowledge_base(session: AsyncSession, kb_id: UUID):
    # Serialize duplicate checks and client retry IDs across API processes in PostgreSQL.
    # The row lock also prevents changing defaults while their upload snapshot is read.
    result = await session.scalar(select(KnowledgeBase).where(
        KnowledgeBase.id == kb_id, KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
        KnowledgeBase.deleted_at.is_(None)).with_for_update().execution_options(populate_existing=True))
    if result is None:
        raise ApiError(404, "knowledge_base_not_found", "找不到该知识库")
    return result


async def duplicate_matches(session, kb_id: UUID, files: list[ValidatedFile | object]):
    result = []
    seen_names, seen_hashes = set(), set()
    for index, file in enumerate(files):
        names = await session.scalar(select(Document.id).where(Document.knowledge_base_id == kb_id, Document.deleted_at.is_(None), Document.filename == file.filename))
        sha = getattr(file, "sha256", None)
        content = await session.scalar(select(Document.id).where(Document.knowledge_base_id == kb_id, Document.deleted_at.is_(None), Document.sha256 == sha)) if sha else None
        reasons = []
        if names or file.filename in seen_names:
            reasons.append("same_name")
        if sha and (content or sha in seen_hashes):
            reasons.append("same_content")
        if reasons:
            result.append({"file_index": index, "filename": file.filename, "reasons": reasons})
        seen_names.add(file.filename)
        if sha:
            seen_hashes.add(sha)
    return result


async def serialize_document(session, row) -> DocumentResponse:
    doc, source, task, batch = row
    outbox = await session.execute(select(func.coalesce(func.sum(TaskOutbox.attempts), 0), func.max(TaskOutbox.last_error_code))
        .join(TaskStep, TaskStep.id == TaskOutbox.step_id).where(TaskStep.task_id == task.id))
    attempts, dispatch_error = outbox.one()
    return DocumentResponse(
        id=doc.id, knowledge_base_id=doc.knowledge_base_id, batch_id=doc.batch_id, filename=doc.filename,
        size_bytes=doc.size_bytes, sha256=doc.sha256, format=doc.format, media_type=doc.media_type, parser=(doc.config_snapshot or {}).get("parser"), page_count=doc.page_count, source_file_id=source.id, current_draft_set_id=doc.current_draft_set_id, created_at=doc.created_at,
        task=TaskResponse(id=task.id, document_id=doc.id, knowledge_base_id=doc.knowledge_base_id, filename=doc.filename, format=doc.format,
            status=task.status, stage=task.stage, received_files=task.received_files, parsed_pages=task.parsed_pages,
            source_page_count=doc.page_count, error_code=task.error_code, error_message=task.error_message,
            created_at=task.created_at, updated_at=task.updated_at, started_at=task.started_at,
            config_fingerprint=task.config_fingerprint, mineru_mode=batch.mineru_mode,
            dispatch_attempts=attempts, dispatch_error_code=dispatch_error))


async def batch_result(session, batch_id: UUID, kb_id: UUID) -> UploadResult:
    rows = (await session.execute(document_query().where(Document.batch_id == batch_id, Document.knowledge_base_id == kb_id)
                                  .order_by(Document.created_at, Document.id))).all()
    return UploadResult(batch_id=batch_id, documents=[await serialize_document(session, row) for row in rows])


async def register_upload(session, kb_id: UUID, manifest: UploadManifest, validated, uploads, store, bucket: str, settings) -> UploadResult:
    payload = {"files": [{"filename": f.filename, "sha256": f.sha256, "size": f.size} for f in validated],
               "mode": manifest.mineru_mode, "overrides": manifest.import_overrides.model_dump(exclude_unset=True)}
    if manifest.parser_overrides:
        payload["parser_overrides"] = manifest.parser_overrides
    if "pdf_force_scanned" in manifest.model_fields_set:
        payload["pdf_force_scanned"] = manifest.pdf_force_scanned
    if manifest.xlsx_first_row_as_header is not None:
        payload["xlsx_first_row_as_header"] = manifest.xlsx_first_row_as_header
    payload_hash = fingerprint(payload)
    if session.get_bind().dialect.name == "postgresql":
        # Serialize the global client batch UUID before taking a KB row lock.
        advisory_key = int.from_bytes(manifest.batch_id.bytes[:8], "big", signed=True)
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": advisory_key})
    kb = await lock_knowledge_base(session, kb_id)
    batch = await session.get(UploadBatch, manifest.batch_id)
    if batch:
        if batch.workspace_id != SHARED_WORKSPACE_ID or batch.knowledge_base_id != kb_id or batch.payload_hash != payload_hash:
            raise ApiError(409, "upload_request_conflict", "该批次请求标识已用于不同的上传内容，请创建新批次")
        deleted = await session.scalar(select(Document.id).where(Document.batch_id == batch.id, Document.deleted_at.is_not(None)).limit(1))
        if deleted:
            raise ApiError(409, 'upload_batch_contains_deleted_documents', '该批次包含已删除文档；如需重新导入，请创建新批次')
        return await batch_result(session, batch.id, kb_id)
    parsers = resolve_parsers([file.format for file in validated], manifest, kb.processing_defaults, settings)
    duplicates = await duplicate_matches(session, kb_id, validated)
    if duplicates and not manifest.allow_duplicates:
        raise ApiError(409, "duplicate_documents", "发现同名或相同内容的文件，请确认是否再次导入", {"duplicates": duplicates})
    overrides = manifest.import_overrides.model_dump(exclude_unset=True)
    # Select the chunking contract explicitly, excluding every format option.
    chunk_defaults = {key: value for key, value in kb.processing_defaults.items() if key in ChunkOverrides.model_fields}
    merged = ChunkOverrides.model_validate({**chunk_defaults, **overrides})
    resolved = validated_config(merged).model_dump(mode="json")
    snapshot = {"chunking": resolved, "mineru_mode": manifest.mineru_mode,
                "kb_config_version": kb.config_version, "parsers": parsers}
    # A current PDF-only batch has one route. Preserve the worker's batch snapshot
    # contract while exposing the same per-document route to the next engine slice.
    if len(parsers) == 1:
        snapshot["parser"] = next(iter(parsers.values()))
    document_snapshots = {format: {**snapshot, "parser": parser} for format, parser in parsers.items()}
    batch = UploadBatch(id=manifest.batch_id, workspace_id=SHARED_WORKSPACE_ID, knowledge_base_id=kb_id, payload_hash=payload_hash,
                        mineru_mode=manifest.mineru_mode, parser_overrides=manifest.parser_overrides, import_overrides=overrides, config_snapshot=snapshot,
                        config_fingerprint=fingerprint(snapshot), kb_config_version=kb.config_version)
    written_keys = []
    commit_started = False
    try:
        prepared = []
        for file, upload in zip(validated, uploads, strict=True):
            doc_id, source_id, task_id, step_id = uuid4(), uuid4(), uuid4(), uuid4()
            key = f"kb/{kb_id}/documents/{doc_id}/source/{source_id}"
            # Include uncertain object PUT outcomes in compensation; random keys never overwrite a source.
            written_keys.append(key)
            await anyio.to_thread.run_sync(store.put, key, upload.file, file.size)
            prepared.append((file, doc_id, source_id, task_id, step_id, key))
        session.add(batch)
        await session.flush()
        for file, doc_id, source_id, task_id, step_id, key in prepared:
            session.add(Document(id=doc_id, workspace_id=SHARED_WORKSPACE_ID, knowledge_base_id=kb_id, batch_id=batch.id,
                                 filename=file.filename, format=file.format, media_type=file.media_type,
                                 size_bytes=file.size, sha256=file.sha256, page_count=file.pages,
                                 config_snapshot=document_snapshots[file.format],
                                 config_fingerprint=fingerprint(document_snapshots[file.format])))
        await session.flush()
        for file, doc_id, source_id, task_id, step_id, key in prepared:
            session.add(SourceFile(id=source_id, document_id=doc_id, bucket=bucket, object_key=key))
            session.add(ProcessingTask(id=task_id, document_id=doc_id, status="queued", stage="waiting_dispatch",
                                       config_snapshot=document_snapshots[file.format],
                                       config_fingerprint=fingerprint(document_snapshots[file.format])))
        await session.flush()
        for file, doc_id, source_id, task_id, step_id, key in prepared:
            session.add(TaskStep(id=step_id, task_id=task_id, kind="accept_source"))
        await session.flush()
        for file, doc_id, source_id, task_id, step_id, key in prepared:
            session.add(TaskOutbox(id=uuid4(), step_id=step_id))
        await session.flush()
        commit_started = True
        await session.commit()
    except BaseException as error:
        await session.rollback()
        # Once COMMIT has been sent its outcome may be unknown. Do not delete a potentially referenced original.
        if not commit_started:
            for key in written_keys:
                try:
                    await anyio.to_thread.run_sync(store.remove, key)
                except Exception:
                    logger.warning("Upload compensation pending batch_id=%s", manifest.batch_id)
        if isinstance(error, (ApiError, asyncio.CancelledError)):
            raise
        logger.warning("Upload interrupted batch_id=%s error_type=%s commit_started=%s", manifest.batch_id, type(error).__name__, commit_started)
        raise ApiError(503, "upload_not_confirmed", "上传结果尚未确认，请保留所选文件并使用同一批次重试；不会覆盖原文") from None
    return await batch_result(session, batch.id, kb_id)
