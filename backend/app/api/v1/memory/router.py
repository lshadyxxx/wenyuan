"""Account-private memory settings, topics, items, conflicts and run details."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_session as database
from app.api.v1.memory.schemas import (
    MemoryConflictResolve,
    MemoryItemToggle,
    MemoryOverview,
    MemoryRunDetail,
    MemorySettings,
    MemorySettingsPatch,
    MemoryTopic,
    MemoryTopicCreate,
    MemoryTopicPatch,
)
from app.modules.memory import service

router = APIRouter(prefix='/api/v1/memory', tags=['memory'])


def owner(db: AsyncSession) -> UUID:
    return db.info['principal_id']


@router.get('/settings', response_model=MemorySettings)
async def settings_view(request: Request, db: AsyncSession = Depends(database)):
    return await service.settings_view(db, owner(db))


@router.patch('/settings', response_model=MemorySettings)
async def patch_settings(payload: MemorySettingsPatch, request: Request,
                         db: AsyncSession = Depends(database)):
    return await service.patch_settings(db, owner(db), payload.enabled, payload.expected_generation)


@router.get('/topics', response_model=list[MemoryTopic])
async def topics(include_archived: bool = True, db: AsyncSession = Depends(database)):
    return await service.list_topics(db, owner(db), include_archived)


@router.post('/topics', response_model=MemoryTopic, status_code=201)
async def create_topic(payload: MemoryTopicCreate, db: AsyncSession = Depends(database)):
    return await service.create_topic(db, owner(db), payload.name, payload.aliases)


@router.patch('/topics/{topic_id}', response_model=MemoryTopic)
async def patch_topic(topic_id: UUID, payload: MemoryTopicPatch, db: AsyncSession = Depends(database)):
    return await service.patch_topic(db, owner(db), topic_id, name=payload.name,
        status=payload.status, expected_version=payload.expected_version)


@router.delete('/topics/{topic_id}')
async def delete_topic(topic_id: UUID, expected_version: int = Query(ge=1),
                       db: AsyncSession = Depends(database)):
    return await service.delete_topic(db, owner(db), topic_id, expected_version)


@router.get('/overview', response_model=MemoryOverview)
async def overview(db: AsyncSession = Depends(database)):
    return await service.overview(db, owner(db))


@router.get('/items')
async def items(topic_id: UUID | None = None,
                match_status: Literal['display'] | None = None,
                status: Literal['active', 'disabled', 'conflict', 'deleted'] | None = None,
                limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                db: AsyncSession = Depends(database)):
    return await service.list_items(db, owner(db), topic_id=topic_id, status=status,
        match_status=match_status, limit=limit, offset=offset)


@router.get('/items/{item_id}')
async def item(item_id: UUID, db: AsyncSession = Depends(database)):
    return await service.get_item(db, owner(db), item_id)


@router.patch('/items/{item_id}')
async def toggle_item(item_id: UUID, payload: MemoryItemToggle, db: AsyncSession = Depends(database)):
    return await service.toggle_item(db, owner(db), item_id, payload.enabled, payload.expected_version)


@router.delete('/items/{item_id}')
async def delete_item(item_id: UUID, request: Request, expected_version: int = Query(ge=1),
                      db: AsyncSession = Depends(database)):
    deadline = getattr(request.app.state.settings, 'memory_cleanup_deadline_hours', 24)
    return await service.delete_item(db, owner(db), item_id, expected_version, deadline)


@router.get('/deletions/{deletion_id}')
async def deletion(deletion_id: UUID, db: AsyncSession = Depends(database)):
    return await service.get_deletion(db, owner(db), deletion_id)


@router.get('/receipts/{receipt_id}')
async def receipt(receipt_id: UUID, db: AsyncSession = Depends(database)):
    return await service.get_receipt(db, owner(db), receipt_id)


@router.get('/conflicts')
async def conflicts(status: Literal['pending', 'resolved', 'dismissed'] | None = 'pending',
                    db: AsyncSession = Depends(database)):
    return await service.list_conflicts(db, owner(db), status)


@router.post('/conflicts/{conflict_id}/resolve')
async def resolve_conflict(conflict_id: UUID, payload: MemoryConflictResolve,
                           db: AsyncSession = Depends(database)):
    return await service.resolve_conflict(db, owner(db), conflict_id, payload.revision_id,
        payload.expected_version)


run_router = APIRouter(prefix='/api/v1', tags=['memory'])


@run_router.get('/runs/{run_id}/memory', response_model=MemoryRunDetail)
async def run_memory(run_id: UUID, db: AsyncSession = Depends(database)):
    from app.modules.qa.service import get_run, TERMINAL
    message = await get_run(db, run_id)
    terminal = message.run_state in TERMINAL
    return await service.run_memory_view(db, owner(db), run_id, terminal)
