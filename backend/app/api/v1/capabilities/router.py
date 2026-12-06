"""Administrator capability management and account-scoped Skill catalog."""
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from app.api.auth import require_admin, require_ready
from app.api.dependencies import get_session
from app.modules.capabilities import service
from app.modules.capabilities.models import CapabilityGrant

router = APIRouter(tags=['capabilities'])


class ToolTest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    args: dict = Field(default_factory=dict)


class GrantUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account_ids: list[UUID] = Field(max_length=1000)


class BindingUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    knowledge_base_ids: list[UUID] = Field(max_length=100)


class EnabledUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool


@router.get('/api/v1/skills')
async def skills(account=Depends(require_ready), db=Depends(get_session)):
    return {'items': await service.list_views(db, account)}


@router.get('/api/v1/capabilities')
async def list_capabilities(request: Request, admin=Depends(require_admin), db=Depends(get_session)):
    servers = [{'id': config['id'], 'url': config['url'], 'label': config.get('label') or config['id']}
               for config in request.app.state.settings.mcp_servers]
    return {'items': await service.list_views(db), 'servers': servers}


@router.post('/api/v1/capabilities/scan')
async def scan_capabilities(request: Request, admin=Depends(require_admin), db=Depends(get_session)):
    return await service.scan(db, request.app.state.settings)


@router.get('/api/v1/capabilities/{entry_id}')
async def detail(entry_id: UUID, request: Request, admin=Depends(require_admin), db=Depends(get_session)):
    return await service.detail(db, entry_id, request.app.state.settings)


@router.put('/api/v1/capabilities/{entry_id}/enabled', response_model=EnabledUpdate)
async def put_enabled(entry_id: UUID, payload: EnabledUpdate, admin=Depends(require_admin), db=Depends(get_session)):
    return await service.set_enabled(db, entry_id, payload.enabled)


@router.get('/api/v1/capabilities/{entry_id}/grants')
async def grants(entry_id: UUID, admin=Depends(require_admin), db=Depends(get_session)):
    await service.get_entry(db, entry_id, skill_only=True)
    return {'account_ids': list((await db.scalars(select(CapabilityGrant.account_id).where(CapabilityGrant.entry_id == entry_id))).all())}


@router.put('/api/v1/capabilities/{entry_id}/grants')
async def put_grants(entry_id: UUID, payload: GrantUpdate, admin=Depends(require_admin), db=Depends(get_session)):
    return {'account_ids': await service.replace_grants(db, entry_id, payload.account_ids, admin)}


@router.get('/api/v1/capabilities/{entry_id}/knowledge-bases')
async def bindings(entry_id: UUID, admin=Depends(require_admin), db=Depends(get_session)):
    await service.get_entry(db, entry_id, skill_only=True)
    return {'knowledge_base_ids': await service.bindings(db, entry_id)}


@router.put('/api/v1/capabilities/{entry_id}/knowledge-bases')
async def put_bindings(entry_id: UUID, payload: BindingUpdate, admin=Depends(require_admin), db=Depends(get_session)):
    return {'knowledge_base_ids': await service.replace_bindings(db, entry_id, payload.knowledge_base_ids)}


@router.post('/api/v1/capabilities/{entry_id}/test')
async def test_capability(entry_id: UUID, payload: ToolTest, request: Request, admin=Depends(require_admin), db=Depends(get_session)):
    return await service.run_test(db, request.app.state.settings, entry_id=entry_id, args=payload.args, account_id=admin.id)
