from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.modules.chunks.views import DraftChunkResponse


class CheckIssue(BaseModel):
    code: str
    severity: Literal['blocker','warning','info']
    message: str
    related_chunk_ids: list[UUID] = Field(default_factory=list)

class CheckResponse(BaseModel):
    id: UUID
    revision_id: UUID
    body_hash: str
    rules_version: str
    config_fingerprint: str
    fingerprint: str
    status: Literal['blocked','warnings','passed']
    blocker_count: int
    warning_count: int
    checks: list[CheckIssue]
    created_at: datetime

class ReviewResponse(BaseModel):
    chunk: DraftChunkResponse
    check: CheckResponse


class ConfirmResponse(BaseModel):
    chunk: DraftChunkResponse
    confirmation_id: UUID
    confirmation_version: int
    state: Literal['confirmed_pending_index'] = 'confirmed_pending_index'
    indexed: Literal[False] = False


class ReviewPage(BaseModel):
    document_id: UUID
    draft_set_id: UUID
    total: int
    offset: int
    limit: int
    items: list[ReviewResponse]


class BatchConfirmResult(BaseModel):
    chunk_id: UUID
    revision_id: UUID
    status: Literal['confirmed','rejected']
    code: str | None = None
    message: str
    confirmation: ConfirmResponse | None = None


class BatchConfirmResponse(BaseModel):
    document_id: UUID
    draft_set_id: UUID
    results: list[BatchConfirmResult]
