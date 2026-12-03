"""Request dependencies shared by HTTP routes."""
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_bases.models import KnowledgeBase
from collections.abc import AsyncIterator
from fastapi import Request
from app.modules.knowledge_bases import service


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


async def get_knowledge_base(
    knowledge_base_id: UUID, session: AsyncSession = Depends(get_session),
) -> KnowledgeBase:
    return await service.get_knowledge_base(knowledge_base_id, session)
