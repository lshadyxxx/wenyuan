from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


RunState = Literal['queued', 'running', 'stopping', 'succeeded', 'failed', 'cancelled', 'interrupted']


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    session_id: UUID
    request_id: UUID
    role: Literal['user', 'assistant']
    user_message_id: UUID | None
    retry_of_message_id: UUID | None
    attempt_no: int
    content: str
    run_state: RunState | None
    stage: str | None
    execution_context: dict[str, Any]
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    turn_context: dict[str, Any] = Field(default_factory=dict)
    result_context: dict[str, Any] = Field(default_factory=dict)
    knowledge_references: list[dict[str, Any]]
    diagnostics: dict[str, Any]
    error: dict[str, Any]
    memory_receipt: dict[str, Any] | None = None
    last_seq: int
    created_at: datetime
    updated_at: datetime
