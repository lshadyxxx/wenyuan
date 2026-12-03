"""Business indexing status and per-chunk retry, independent from parser progress."""
from app.modules.indexing import operations
from app.modules.indexing.views import DocumentIndexStatus, IndexStatus
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.chunks.review_service import chunk_gate
from app.api.dependencies import get_session
router=APIRouter(prefix='/api/v1',tags=['indexing'])
class RetryInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    index_id: UUID


@router.get('/chunks/{chunk_id}/indexing',response_model=IndexStatus)
async def chunk_index(chunk_id:UUID,request:Request,session:AsyncSession=Depends(get_session)):
    doc,chunk=await chunk_gate(session,chunk_id)
    return await operations.status_for(session,doc,chunk,request.app.state.settings)

@router.post('/chunks/{chunk_id}/indexing/retry',response_model=IndexStatus)
async def retry_index(chunk_id:UUID,payload:RetryInput,request:Request,session:AsyncSession=Depends(get_session)):
    return await operations.retry_index(chunk_id,payload,request.app.state.settings,session)

@router.get('/documents/{document_id}/indexing',response_model=DocumentIndexStatus)
async def document_index(document_id:UUID,request:Request,session:AsyncSession=Depends(get_session)):
    return await operations.document_index(document_id,request.app.state.settings,session)
