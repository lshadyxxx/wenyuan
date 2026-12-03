"""Read and resume parsing through public, document-scoped APIs."""
from app.modules.ingestion import operations
from pathlib import PurePosixPath
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_session
from app.modules.documents.contracts import TaskResponse
from app.core.errors import ApiError
from app.modules.ingestion.contracts import DraftPage, ParsingResponse, ReselectParser, ReprocessParser, ReprocessConfig

router = APIRouter(prefix='/api/v1',tags=['parsing'])


@router.get('/documents/{document_id}/parsing',response_model=ParsingResponse)
async def parsing(document_id: UUID,session: AsyncSession = Depends(get_session)):
    return await operations.parsing(document_id,session)


@router.get('/documents/{document_id}/parsing/attempts',response_model=list[ParsingResponse])
async def parsing_attempts(document_id: UUID,session: AsyncSession = Depends(get_session)):
    return await operations.parsing_attempts(document_id,session)


@router.post('/documents/{document_id}/parsing/reselect',response_model=TaskResponse)
async def reselect(document_id: UUID,payload: ReselectParser,request: Request,session: AsyncSession = Depends(get_session)):
    return await operations.reselect(document_id,payload,request.app.state.settings,session)


@router.get('/documents/{document_id}/parsing/config', response_model=ReprocessConfig)
async def reprocess_config(document_id: UUID, session: AsyncSession = Depends(get_session)):
    return await operations.reprocess_config(document_id, session)


@router.post('/documents/{document_id}/parsing/reprocess', response_model=TaskResponse)
async def reprocess(document_id: UUID, payload: ReprocessParser, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.reselect(document_id, payload, request.app.state.settings, session, full_reprocess=True)


@router.get('/documents/{document_id}/chunks',response_model=DraftPage)
async def chunks(document_id: UUID,request: Request,session: AsyncSession = Depends(get_session),limit: int = Query(50,ge=1,le=100),offset: int = Query(0,ge=0),draft_set_id: UUID | None = None):
    return await operations.chunks(document_id,session,request.app.state.settings,limit,offset,draft_set_id)


@router.post('/documents/{document_id}/parsing/retry',response_model=TaskResponse)
async def retry(document_id: UUID,request: Request,session: AsyncSession = Depends(get_session)):
    return await operations.resume(document_id,request.app.state.settings,session,False)


@router.post('/documents/{document_id}/parsing/retry-failed-pages', response_model=TaskResponse)
async def retry_failed_pages(document_id: UUID, request: Request, expected_attempt_id: UUID = Query(...),
        session: AsyncSession = Depends(get_session)):
    return await operations.retry_failed_pages(document_id, expected_attempt_id, request.app.state.settings, session)


@router.post('/documents/{document_id}/parsing/continue',response_model=TaskResponse)
async def continue_parsing(document_id: UUID,request: Request,session: AsyncSession = Depends(get_session)):
    return await operations.resume(document_id,request.app.state.settings,session,True)


@router.post('/documents/{document_id}/parsing/recover-upload',response_model=TaskResponse)
async def recover_upload(document_id: UUID,request: Request,session: AsyncSession = Depends(get_session)):
    return await operations.resume(document_id,request.app.state.settings,session,False,True)


@router.get('/documents/{document_id}/artifacts/{artifact_id}',response_class=StreamingResponse)
async def artifact(document_id: UUID,artifact_id: UUID,request: Request,session: AsyncSession = Depends(get_session)):
    item = await operations.artifact(session, document_id, artifact_id)
    store = request.app.state.object_store
    await request.app.state.transfer_semaphore.acquire()
    try:
        body = await anyio.to_thread.run_sync(store.open,item.bucket,item.object_key,0,item.size_bytes)
    except Exception:
        request.app.state.transfer_semaphore.release()
        raise ApiError(503,'artifact_unavailable','解析产物暂不可读取') from None
    async def stream():
        try:
            while True:
                from app.api.auth import stream_authorized
                if not await stream_authorized(request):
                    return
                value = await anyio.to_thread.run_sync(body.read,65536)
                if not value:
                    break
                yield value
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await anyio.to_thread.run_sync(body.close)
                    await anyio.to_thread.run_sync(body.release_conn)
                finally:
                    request.app.state.transfer_semaphore.release()
    extension = PurePosixPath(item.name).suffix.lower()
    if extension not in {'.zip','.json','.md','.png','.jpg','.jpeg','.webp','.gif','.bmp','.tif','.tiff'}:
        extension = '.bin'
    return StreamingResponse(stream(),media_type='application/octet-stream',headers={
        'Content-Disposition':'attachment; filename=artifact'+extension,
        'X-Content-Type-Options':'nosniff','Content-Length':str(item.size_bytes),'Cache-Control':'private, no-cache'})

@router.get('/documents/{document_id}/generations/{generation_id}/resources/{resource_id}',response_class=StreamingResponse)
async def generation_resource(document_id:UUID,generation_id:UUID,resource_id:UUID,request:Request,session:AsyncSession=Depends(get_session)):
    from app.modules.ingestion.models import GenerationResource, ProcessingGeneration
    from app.modules.ingestion.generations import read_saved
    from fastapi.responses import Response
    resource, item = await operations.generation_resource(session, document_id, generation_id, resource_id)
    # Verify bytes before serving them as an inline image. A corrupt/replaced
    # private object must not become active content under a trusted MIME.
    async with request.app.state.transfer_semaphore:
        try:
            data = await anyio.to_thread.run_sync(read_saved,request.app.state.object_store,
                dict(bucket=item.bucket,key=item.object_key,size=item.size_bytes,sha256=item.sha256))
        except Exception:
            raise ApiError(503,'resource_unavailable','图片资源暂不可读取或校验失败') from None
    return Response(data,media_type=resource.media_type,headers={'Content-Disposition':'inline',
        'X-Content-Type-Options':'nosniff','Cache-Control':'private, no-cache','Content-Security-Policy':"default-src 'none'; sandbox"})
