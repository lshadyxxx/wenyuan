"""Explicit, document-scoped saved-result reprocessing API."""
from app.modules.ingestion import operations
from uuid import UUID
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_session
from app.api.v1.documents.parsing_schemas import ProcessingPreviewRequest, RebuildRequest
from app.modules.ingestion.contracts import ProcessingPreview, GenerationResponse

router = APIRouter(prefix='/api/v1',tags=['processing'])


@router.post('/documents/{document_id}/processing/preview',response_model=ProcessingPreview)
async def preview(document_id:UUID,payload:ProcessingPreviewRequest,session:AsyncSession=Depends(get_session)):
    return (await operations.preview_data(document_id,payload,session))[0]

@router.post('/documents/{document_id}/processing/rebuild',response_model=GenerationResponse,status_code=202)
async def rebuild(document_id:UUID,payload:RebuildRequest,session:AsyncSession=Depends(get_session)):
    return await operations.rebuild(document_id,payload,session)

@router.get('/documents/{document_id}/generations',response_model=list[GenerationResponse])
async def generations(document_id:UUID,session:AsyncSession=Depends(get_session)):
    return await operations.generations(document_id,session)
