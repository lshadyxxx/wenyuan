"""Conversation and message HTTP operations."""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.dependencies import get_session as database
from app.api.v1.conversations.schemas import SessionCreate, SessionResponse, SessionPage, MessagePage
from app.modules.conversations import service as conversations

router = APIRouter(prefix='/api/v1', tags=['qa'])


@router.post('/sessions', response_model=SessionResponse, status_code=201)
async def create(payload: SessionCreate, db: AsyncSession = Depends(database)):
    return await conversations.create_session(db,payload.title)


@router.get('/sessions', response_model=SessionPage)
async def sessions(limit: int = Query(30, ge=1, le=100), cursor: str | None = None,
                   title: str = Query('', max_length=100), db: AsyncSession = Depends(database)):
    return await conversations.sessions(db, limit, cursor, title.strip())


@router.get('/sessions/{sid}', response_model=SessionResponse)
async def session(sid: UUID, db: AsyncSession = Depends(database)):
    return await conversations.get_session(db, sid)


@router.get('/sessions/{sid}/messages', response_model=MessagePage)
async def messages(sid: UUID, limit: int = Query(50, ge=1, le=100), cursor: str | None = None,
                   order: Literal['asc', 'desc'] = 'asc', db: AsyncSession = Depends(database)):
    return await conversations.messages(db, sid, limit, cursor, order)


@router.delete('/sessions/{sid}', status_code=204)
async def delete(sid: UUID, db: AsyncSession = Depends(database)):
    await conversations.delete_session(db, sid)
    return Response(status_code=204)
