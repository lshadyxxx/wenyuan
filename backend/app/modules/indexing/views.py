from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel
from app.modules.chunks.views import DraftChunkResponse
from app.processing.chunking.config import ChunkConfig
from app.modules.documents.contracts import TaskResponse


class IndexStatus(BaseModel):
    chunk_id: UUID
    index_id: UUID | None = None
    revision_id: UUID | None = None
    active_revision_id: UUID | None = None
    status: str
    phase: str | None = None
    retry_count: int = 0
    token_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    enabled: bool
    searchable: bool = False
    can_retry: bool = False
    updated_at: datetime | None = None



class DocumentIndexStatus(BaseModel):
    document_id: UUID
    total: int
    confirmed: int
    pending_review: int
    ready: int
    searchable: int
    failed: int
    pending: int
    status: str
