"""Bounded, document-authorized projection of persistent execution evidence."""
from app.modules.tasks import timeline as timelines
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_session
from app.modules.tasks.views import TaskTimeline

router = APIRouter(prefix='/api/v1', tags=['processing'])


@router.get('/tasks/{task_id}/timeline', response_model=TaskTimeline)
async def timeline(task_id: UUID, generation_id: UUID | None = None,
        limit: int = Query(10, ge=1, le=50), offset: int = Query(0, ge=0),
        session: AsyncSession = Depends(get_session)):
    return await timelines.timeline(task_id,generation_id,limit,offset,session)
