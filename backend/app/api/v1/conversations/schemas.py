from datetime import datetime
from typing import Any
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from app.modules.conversations.views import MessageResponse


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(default='新对话', min_length=1, max_length=100)


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    channel: str
    last_request_state: dict[str, Any]
    memory_topic_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class SessionPage(BaseModel):
    items: list[SessionResponse]
    next_cursor: str | None


class MessagePage(BaseModel):
    items: list[MessageResponse]
    related_items: list[MessageResponse] = Field(default_factory=list)
    next_cursor: str | None
