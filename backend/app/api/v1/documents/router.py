import re
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.modules.knowledge_bases.models import KnowledgeBase
from app.api.dependencies import get_session
from app.processing.formats import format_capabilities
from app.processing.formats.probes import validate_file
from app.api.v1.documents.schemas import SourceView, DocumentPage, TaskPage, UploadCapabilities, UploadCheck, UploadCheckResult
from app.modules.documents.contracts import DocumentResponse, TaskResponse, UploadManifest, UploadResult
from app.modules.documents import operations
from app.modules.documents.validation import check_limits
from app.modules.documents.service import duplicate_matches, register_upload
from app.core.errors import ApiError
from app.api.exception_handlers import ErrorResponse
from app.api.dependencies import get_knowledge_base

router = APIRouter(prefix="/api/v1", tags=["documents"])
LIMIT = Annotated[int, Query(ge=1, le=100)]
OFFSET = Annotated[int, Query(ge=0)]


@router.get("/upload-capabilities", response_model=UploadCapabilities)
async def capabilities(request: Request):
    settings = request.app.state.settings
    formats = format_capabilities(settings)
    available = any(engine["available"] for format in formats for engine in format["engines"])
    return UploadCapabilities(formats=formats,
        max_file_bytes=settings.upload_max_file_bytes, max_batch_bytes=settings.upload_max_batch_bytes,
        max_files=settings.upload_max_files, max_pdf_pages=settings.mineru_max_pages, parsing_available=available,
        message="仅开放已验证且配置可用的格式与引擎组合；配置状态不能代替真实解析验收。")


@router.post("/knowledge-bases/{knowledge_base_id}/uploads/check", response_model=UploadCheckResult)
async def check_upload(payload: UploadCheck, request: Request,
                       kb: KnowledgeBase = Depends(get_knowledge_base), session: AsyncSession = Depends(get_session)):
    check_limits(payload.files, request.app.state.settings)
    return UploadCheckResult(duplicates=await duplicate_matches(session, kb.id, payload.files))


UPLOAD_BODY_SCHEMA = {
    "type": "object", "required": ["manifest", "files"],
    "properties": {
        "manifest": {"type": "string", "description": "JSON: batch_id UUID, parser_overrides {format: engine}, optional mineru_mode vlm|pipeline (required for MinerU routes), import_overrides, allow_duplicates"},
        "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
    },
}


@router.post("/knowledge-bases/{knowledge_base_id}/uploads", response_model=UploadResult, status_code=201,
    responses={409: {"model": ErrorResponse}, 413: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": UPLOAD_BODY_SCHEMA}}}})
async def upload_pdf(request: Request, kb: KnowledgeBase = Depends(get_knowledge_base), session: AsyncSession = Depends(get_session)):
    settings = request.app.state.settings
    async with request.app.state.upload_semaphore:
        async with request.form(max_files=settings.upload_max_files, max_fields=1, max_part_size=65536) as form:
            if any(key not in {"manifest", "files"} for key in form) or len(form.getlist("manifest")) != 1:
                raise ApiError(422, "invalid_upload_manifest", "上传表单必须包含一个 manifest 和 files")
            try:
                manifest = UploadManifest.model_validate_json(form["manifest"])
            except (ValidationError, TypeError):
                raise ApiError(422, "invalid_upload_manifest", "上传批次配置无效") from None
            uploads = form.getlist("files")
            if not uploads or not all(isinstance(file, UploadFile) for file in uploads):
                raise ApiError(422, "missing_pdf", "请选择 PDF 文件")
            # Actual spool sizes come from the parser, not client metadata.
            if len(uploads) > settings.upload_max_files or sum(f.size or 0 for f in uploads) > settings.upload_max_batch_bytes:
                raise ApiError(413, "batch_too_large", "本批文件数量或总大小超过服务端限制")
            validated = []
            for file in uploads:
                result = await anyio.to_thread.run_sync(validate_file, file.file, file.filename,
                                                settings.upload_max_file_bytes, settings.upload_validation_timeout_seconds)
                validated.append(result)
            async with request.app.state.transfer_semaphore:
                return await register_upload(session, kb.id, manifest, validated, uploads, request.app.state.object_store, settings.minio_bucket, settings)


@router.get("/knowledge-bases/{knowledge_base_id}/documents", response_model=DocumentPage)
async def documents(kb: KnowledgeBase = Depends(get_knowledge_base), session: AsyncSession = Depends(get_session), limit: LIMIT = 50, offset: OFFSET = 0):
    return await operations.documents(session, kb.id, limit, offset)


@router.get('/documents/{document_id}', response_model=DocumentResponse)
async def document(document_id: UUID, knowledge_base_id: UUID | None = None, session: AsyncSession = Depends(get_session)):
    from app.modules.documents.queries import document_row
    from app.modules.documents.service import serialize_document
    row = await document_row(session, document_id)
    if knowledge_base_id is not None and row[0].knowledge_base_id != knowledge_base_id:
        raise ApiError(404, 'document_not_found', '此知识库中找不到该文档')
    return await serialize_document(session, row)


@router.get("/tasks", response_model=TaskPage)
async def tasks(session: AsyncSession = Depends(get_session), knowledge_base_id: UUID | None = None, limit: LIMIT = 50, offset: OFFSET = 0):
    return await operations.tasks(session, knowledge_base_id, limit, offset)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
async def task(task_id: UUID, session: AsyncSession = Depends(get_session)):
    return await operations.task(session, task_id)


def parse_range(value: str | None, size: int):
    if not value:
        return 0, size, False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
    if not match or not any(match.groups()):
        raise ValueError
    first, last = match.groups()
    if not first:
        suffix = int(last)
        if suffix < 1:
            raise ValueError
        start, end = max(0, size - suffix), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError
    return start, end - start + 1, True


# HTML is intentionally served as inert source text.
SOURCE_MEDIA_TYPES = {
    'pdf': 'application/pdf',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'csv': 'text/csv', 'txt': 'text/plain', 'markdown': 'text/markdown',
    'json': 'application/json', 'html': 'text/plain', 'png': 'image/png', 'jpg': 'image/jpeg',
    'xml': 'text/plain', 'yaml': 'text/plain', 'log': 'text/plain',
    'gif': 'image/gif', 'bmp': 'image/bmp', 'tiff': 'image/tiff', 'webp': 'image/webp',
    'doc': 'application/msword', 'xls': 'application/vnd.ms-excel', 'ppt': 'application/vnd.ms-powerpoint',
    'docm': 'application/vnd.ms-word.document.macroEnabled.12',
    'xlsm': 'application/vnd.ms-excel.sheet.macroEnabled.12',
    'pptm': 'application/vnd.ms-powerpoint.presentation.macroEnabled.12',
    'odt': 'application/vnd.oasis.opendocument.text', 'ods': 'application/vnd.oasis.opendocument.spreadsheet',
    'odp': 'application/vnd.oasis.opendocument.presentation', 'rtf': 'application/rtf',
    'epub': 'application/epub+zip', 'mhtml': 'text/plain', 'xmind': 'application/x-xmind',
}


@router.head("/files/{file_id}", response_class=Response, operation_id="head_original_file")
@router.get("/files/{file_id}", response_class=Response, operation_id="get_original_file",
    responses={200: {"content": {media: {"schema": {"type": "string", "format": "binary"}} for media in set(SOURCE_MEDIA_TYPES.values())}},
               206: {"description": "单范围原件"}, 304: {"description": "ETag 未修改"}, 416: {"description": "范围无效"}})
async def original(file_id: UUID, request: Request, download: bool = False, version: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None, session: AsyncSession = Depends(get_session)):
    doc, source = await operations.original(session, file_id, version)
    store = request.app.state.object_store
    try:
        async with request.app.state.transfer_semaphore:
            stored_size = await anyio.to_thread.run_sync(store.stat, source.bucket, source.object_key)
        if stored_size != doc.size_bytes:
            raise ValueError("Source metadata mismatch")
    except Exception:
        raise ApiError(503, "source_unavailable", "原文件暂时不可读取，请稍后重试") from None
    media_type = SOURCE_MEDIA_TYPES.get(doc.format, 'application/octet-stream')
    extension = {'markdown': 'md'}.get(doc.format, doc.format)
    etag = f'"{doc.sha256}"'
    headers = {"ETag": etag, "Accept-Ranges": "bytes", "Cache-Control": "private, no-cache",
               "X-Content-Type-Options": "nosniff",
               "Content-Disposition": f"{'attachment' if download else 'inline'}; filename=source.{extension}; filename*=UTF-8''{quote(doc.filename, safe='')}"}
    if request.headers.get("if-none-match") in {etag, "*"}:
        return Response(status_code=304, headers=headers)
    range_header = request.headers.get("range")
    if request.headers.get("if-range") and request.headers["if-range"] != etag:
        range_header = None
    try:
        offset, length, partial = parse_range(range_header, doc.size_bytes)
    except (ValueError, OverflowError):
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{doc.size_bytes}"})
    headers["Content-Length"] = str(length)
    if partial:
        headers["Content-Range"] = f"bytes {offset}-{offset+length-1}/{doc.size_bytes}"
    if request.method == "HEAD":
        return Response(status_code=206 if partial else 200, headers=headers, media_type=media_type)
    semaphore, store = request.app.state.transfer_semaphore, request.app.state.object_store
    await semaphore.acquire()
    try:
        body = await anyio.to_thread.run_sync(store.open, source.bucket, source.object_key, offset, length)
    except Exception:
        semaphore.release()
        raise ApiError(503, "source_unavailable", "原文件暂时不可读取，请稍后重试") from None

    async def chunks():
        remaining = length
        try:
            while remaining:
                from app.api.auth import stream_authorized
                if not await stream_authorized(request):
                    return
                chunk = await anyio.to_thread.run_sync(body.read, min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
        finally:
            with anyio.CancelScope(shield=True):
                def close():
                    try:
                        body.close()
                    finally:
                        body.release_conn()
                try:
                    await anyio.to_thread.run_sync(close)
                finally:
                    semaphore.release()
    return StreamingResponse(chunks(), status_code=206 if partial else 200, headers=headers, media_type=media_type)


@router.delete("/documents/{document_id}", status_code=204, response_class=Response)
async def remove_document(document_id: UUID, session: AsyncSession = Depends(get_session)):
    from app.modules.documents.lifecycle import delete_document
    await delete_document(session, document_id)
    return Response(status_code=204)

@router.get('/files/{file_id}/view', response_model=SourceView)
async def extracted_source_view(file_id: UUID, request: Request,
        version: Annotated[str, Query(pattern=r'^[0-9a-f]{64}$')],
        generation_id: UUID | None = None, attempt_id: UUID | None = None,
        session: AsyncSession = Depends(get_session)):
    from app.modules.documents.source_view import source_view
    from app.api.v1.documents.schemas import SourceView
    async with request.app.state.transfer_semaphore:
        value = await source_view(session, file_id, version, generation_id, attempt_id,
            request.app.state.object_store, request.app.state.settings)
    return SourceView.model_validate(value)