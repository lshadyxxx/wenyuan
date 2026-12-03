"""Public review API with explicit revision/check identities and bounded batches."""
from app.modules.chunks import operations
from app.modules.chunks.contracts import ConfirmResponse, ReviewResponse
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.chunks.schemas import (BatchConfirmRequest, ConfirmRequest, EnabledRequest,
    RevisionCheck, RevisionCreate, ReviewPreviewRequest)
from app.modules.chunks.contracts import BatchConfirmResponse, ReviewPage
from app.api.dependencies import get_session
from app.api.exception_handlers import ErrorResponse
from app.modules.chunks.views import DraftChunkResponse

router = APIRouter(prefix='/api/v1', tags=['chunk-review'], responses={409: {'model': ErrorResponse}})

@router.get('/chunks/{chunk_id}', response_model=DraftChunkResponse)
async def get_chunk(chunk_id: UUID, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.get_chunk(chunk_id,request.app.state.settings,session)

@router.post('/chunks/{chunk_id}/revisions', response_model=ReviewResponse)
async def edit_chunk(chunk_id: UUID, payload: RevisionCreate, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.edit_chunk(chunk_id,payload,request.app.state.settings,session)

@router.post('/chunks/{chunk_id}/check', response_model=ReviewResponse)
async def check_chunk(chunk_id: UUID, payload: RevisionCheck, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.check_chunk(chunk_id,payload,request.app.state.settings,session)

@router.post('/chunks/{chunk_id}/confirm', response_model=ConfirmResponse)
async def confirm_chunk(chunk_id: UUID, payload: ConfirmRequest, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.confirm_chunk(chunk_id,payload,request.app.state.settings,session)

@router.patch('/chunks/{chunk_id}/enabled', response_model=DraftChunkResponse)
async def toggle_chunk(chunk_id: UUID, payload: EnabledRequest, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.toggle_chunk(chunk_id,payload,request.app.state.settings,session)

@router.post('/documents/{document_id}/review', response_model=ReviewPage)
async def review_document(document_id: UUID, payload: ReviewPreviewRequest, request: Request,
    session: AsyncSession = Depends(get_session), limit: int = Query(50,ge=1,le=100), offset: int = Query(0,ge=0)):
    return await operations.review_document(document_id,payload,request.app.state.settings,session,limit,offset)

@router.post('/documents/{document_id}/confirm', response_model=BatchConfirmResponse)
async def confirm_document(document_id: UUID, payload: BatchConfirmRequest, request: Request, session: AsyncSession = Depends(get_session)):
    return await operations.confirm_document(document_id,payload,request.app.state.settings,session)
