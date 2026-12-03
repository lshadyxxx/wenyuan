"""A0 attachment HTTP contracts implemented without enabling the global route."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from starlette.responses import StreamingResponse
from pydantic import ValidationError
from app.api.dependencies import get_session
from app.core.errors import ApiError
from app.modules.attachments import service
from app.modules.attachments.contracts import AttachmentUploadManifest, AttachmentUploadResult, AttachmentResponse, AttachmentList, AttachmentRetry, AttachmentSource

router = APIRouter(prefix='/api/v1', tags=['attachments'])


def protected_bytes(request, data, media, headers):
    async def chunks():
        from app.api.auth import stream_authorized
        for offset in range(0, len(data), 64 * 1024):
            if not await stream_authorized(request):
                return
            yield data[offset:offset + 64 * 1024]
    if request.method == 'HEAD':
        return Response(media_type=media, headers=headers)
    return StreamingResponse(chunks(), media_type=media, headers=headers)


@router.post('/sessions/{sid}/attachments', response_model=AttachmentUploadResult, status_code=202)
async def upload(sid: UUID, request: Request, files: Annotated[list[UploadFile], File()], manifest: Annotated[str, Form()], db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    try:
        payload = AttachmentUploadManifest.model_validate_json(manifest)
    except (ValidationError, TypeError):
        raise ApiError(422, 'invalid_upload_manifest', '上传配置无效。') from None
    async with request.app.state.upload_semaphore:
        async with request.app.state.transfer_semaphore:
            return await service.register_upload(db, sid, payload, files, request.app.state.object_store, request.app.state.settings)


@router.get('/sessions/{sid}/attachments', response_model=AttachmentList)
async def listing(sid: UUID, request: Request, db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    return await service.listing(db, sid)


@router.get('/sessions/{sid}/attachments/{aid}', response_model=AttachmentResponse)
async def detail(sid: UUID, aid: UUID, request: Request, db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    return service.response(await service.attachment(db, sid, aid, active=False))


@router.post('/sessions/{sid}/attachments/{aid}/retry', response_model=AttachmentResponse, status_code=202)
async def retry(sid: UUID, aid: UUID, payload: AttachmentRetry, request: Request, db=Depends(get_session)):
    return await service.retry(db, sid, aid, payload, request.app.state.settings)


@router.get('/sessions/{sid}/attachments/{aid}/source', response_model=AttachmentSource)
async def source(sid: UUID, aid: UUID, version: str, request: Request, attempt_id: UUID | None = None, generation_id: UUID | None = None, db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    return await service.get_attachment_source(db, request.app.state.object_store, sid, aid, version=version, attempt_id=attempt_id, generation_id=generation_id)


@router.get('/sessions/{sid}/attachments/{aid}/original')
@router.head('/sessions/{sid}/attachments/{aid}/original')
async def original(sid: UUID, aid: UUID, version: str, request: Request, db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    data, media = await service.original(db, request.app.state.object_store, sid, aid, version)
    # Active document bytes are inert even when opened directly in a browser.
    if media in {'text/html', 'application/xhtml+xml', 'message/rfc822', 'multipart/related', 'application/xml', 'text/xml'}:
        media = 'text/plain'
    headers = {'Content-Length': str(len(data)), 'ETag': '"' + version + '"', 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff', 'Content-Disposition': 'inline', 'Content-Security-Policy': "sandbox; default-src 'none'; frame-ancestors 'none'"}
    return protected_bytes(request, data, media, headers)


@router.get('/sessions/{sid}/attachments/{aid}/resources/{name:path}')
async def resource(sid: UUID, aid: UUID, name: str, version: str, attempt_id: UUID, generation_id: UUID, request: Request, db=Depends(get_session)):
    service.enabled(request.app.state.settings)
    data, media = await service.resource(db, request.app.state.object_store, sid, aid, name, version, attempt_id, generation_id)
    return protected_bytes(request, data, media, {'Content-Length': str(len(data)), 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
