"""Knowledge-base HTTP contracts; business transactions live in modules."""
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_knowledge_base as knowledge_base_dependency
from app.api.v1.knowledge_bases.schemas import (
    KnowledgeOverview, DefaultsResponse, DefaultsUpdate, DeletionPreview, KnowledgeBaseCreate,
    KnowledgeBaseDelete, KnowledgeBaseResponse, KnowledgeBaseUpdate,
)
from app.processing.chunking.config import resolve_config
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.knowledge_bases.contracts import ProcessingDefaults
from app.api.dependencies import get_session
from app.api.exception_handlers import ErrorResponse
from app.modules.knowledge_bases import service

router = APIRouter(prefix="/api/v1/knowledge-bases", tags=["knowledge-bases"])
ERROR_RESPONSES = {
    409: {"model": ErrorResponse, "description": "同一共享工作空间内存在同名知识库"},
}


@router.post(
    "",
    response_model=KnowledgeBaseResponse,
    status_code=201,
    responses=ERROR_RESPONSES,
)
async def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    session: AsyncSession = Depends(get_session),
) -> KnowledgeBase:
    return await service.create_knowledge_base(
        session, name=payload.name, description=payload.description,
        processing_defaults=payload.processing_defaults,
    )


@router.get("", response_model=list[KnowledgeBaseResponse])
async def list_knowledge_bases(
    session: AsyncSession = Depends(get_session),
) -> list[KnowledgeBase]:
    return await service.list_knowledge_bases(session)


@router.get("/overview", response_model=KnowledgeOverview)
async def knowledge_overview(request: Request, session: AsyncSession = Depends(get_session)):
    from app.modules.knowledge_bases.overview import knowledge_overview as totals
    return await totals(session, request.app.state.settings)


@router.get("/{knowledge_base_id}", response_model=KnowledgeBaseResponse)
async def get_knowledge_base(
    knowledge_base_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> KnowledgeBase:
    return await service.get_knowledge_base(knowledge_base_id, session)


@router.get("/{knowledge_base_id}/processing-defaults", response_model=DefaultsResponse, response_model_exclude_unset=True)
async def get_processing_defaults(
    request: Request,
    knowledge_base: KnowledgeBase = Depends(knowledge_base_dependency),
) -> DefaultsResponse:
    return defaults_response(knowledge_base, request)


def defaults_response(knowledge_base: KnowledgeBase, request: Request) -> DefaultsResponse:
    settings = request.app.state.settings
    return DefaultsResponse(
        overrides=knowledge_base.processing_defaults,
        effective=resolve_config(ProcessingDefaults.model_validate(knowledge_base.processing_defaults).chunk_overrides()),
        system_defaults=resolve_config({}),
        config_version=knowledge_base.config_version,
        preview_max_codepoints=settings.preview_max_codepoints,
        preview_timeout_seconds=settings.preview_timeout_seconds,
    )


@router.patch(
    "/{knowledge_base_id}/processing-defaults", response_model=DefaultsResponse, response_model_exclude_unset=True,
    responses={409: {"model": ErrorResponse, "description": "配置已被其他请求修改"}},
)
async def update_processing_defaults(
    request: Request, payload: DefaultsUpdate,
    knowledge_base: KnowledgeBase = Depends(knowledge_base_dependency),
    session: AsyncSession = Depends(get_session),
) -> DefaultsResponse:
    knowledge_base = await service.update_processing_defaults(
        session, knowledge_base, overrides=payload.overrides,
        expected_config_version=payload.expected_config_version,
    )
    return defaults_response(knowledge_base, request)


@router.patch("/{knowledge_base_id}", response_model=KnowledgeBaseResponse, responses=ERROR_RESPONSES)
async def update_knowledge_base(knowledge_base_id: UUID, payload: KnowledgeBaseUpdate,
                                session: AsyncSession = Depends(get_session)):
    return await service.update_knowledge_base(
        knowledge_base_id, session, name=payload.name, description=payload.description,
        expected_edit_version=payload.expected_edit_version,
    )


@router.get("/{knowledge_base_id}/deletion-preview", response_model=DeletionPreview)
async def preview_deletion(knowledge_base_id: UUID, session: AsyncSession = Depends(get_session)):
    return await service.preview_deletion(knowledge_base_id, session)


@router.delete("/{knowledge_base_id}", status_code=204, response_class=Response,
               responses={409: {"model": ErrorResponse, "description": "删除范围发生变化，需重新确认"}})
async def remove_knowledge_base(knowledge_base_id: UUID, payload: KnowledgeBaseDelete,
                                session: AsyncSession = Depends(get_session)):
    await service.delete_knowledge_base(session, knowledge_base_id, payload.preview_token)
    return Response(status_code=204)
