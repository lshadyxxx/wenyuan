from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel
from app.modules.chunks.views import DraftChunkResponse
from app.processing.chunking.config import ChunkConfig
from app.modules.documents.contracts import TaskResponse


class StageResponse(BaseModel):
    id: UUID
    parent_id: UUID | None
    retry_of_id: UUID | None
    name: str
    status: Literal['pending', 'running', 'waiting', 'completed', 'failed', 'paused', 'cancelled', 'interrupted']
    reason_code: str | None
    error_code: str | None
    error_message: str | None
    counts: dict[str, int]
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None



class ExecutionResponse(StageResponse):
    step_id: UUID
    kind: Literal['accept_source', 'parse_document', 'reprocess_saved', 'index_chunk']
    lease_epoch: int
    lease_expired: bool
    attempt_id: UUID | None
    generation_id: UUID | None
    children: list[StageResponse]



class TaskTimeline(BaseModel):
    task: TaskResponse
    current_draft_set_id: UUID | None
    active_generation_id: UUID | None
    executions: list[ExecutionResponse]
    total: int
    limit: int
    offset: int
    history_incomplete: bool
    observed_at: datetime
