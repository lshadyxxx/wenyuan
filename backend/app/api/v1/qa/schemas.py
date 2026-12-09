from app.modules.conversations.views import MessageResponse
from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.modules.skill_runtime.contracts import SkillTurn


class SuggestionOrigin(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: UUID
    suggestion_id: UUID


class SkillSuggestionOrigin(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: UUID
    task_id: str = Field(pattern=r'^t[1-9][0-9]*$', max_length=16)
    choice: Literal['skill', 'plain']


class QuestionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    question: str = Field(min_length=1, max_length=4000)
    knowledge_base_ids: list[UUID] = Field(default_factory=list, max_length=100)

    attachment_ids: list[UUID] = Field(default_factory=list, max_length=20)

    skill_id: UUID | None = None
    skill_selection: Literal['explicit', 'default'] = 'explicit'
    skill_turn: SkillTurn | None = None
    clarification_of: UUID | None = None
    suggestion_of: SuggestionOrigin | None = None
    skill_suggestion_of: SkillSuggestionOrigin | None = None
    memory_topic_id: UUID | None = None
    clear_memory_topic: bool = False

    @model_validator(mode='after')
    def exclusive_continuation(self):
        if self.skill_turn is not None and (self.clarification_of is not None or self.suggestion_of is not None):
            raise ValueError('skill_turn and legacy continuation are mutually exclusive')
        if self.clarification_of is not None and self.suggestion_of is not None:
            raise ValueError('clarification_of and suggestion_of are mutually exclusive')
        if self.skill_suggestion_of is not None:
            if (self.skill_turn is not None or self.clarification_of is not None
                    or self.suggestion_of is not None):
                raise ValueError('skill_suggestion_of excludes other continuations')
            if (self.skill_suggestion_of.choice == 'skill') != (self.skill_id is not None):
                raise ValueError('skill choice requires skill_id; plain choice forbids it')
            if self.skill_selection != 'explicit':
                raise ValueError('skill_suggestion_of requires explicit skill_selection')
        if self.memory_topic_id is not None and self.clear_memory_topic:
            raise ValueError('memory_topic_id and clear_memory_topic are mutually exclusive')
        return self

    @field_validator('knowledge_base_ids', 'attachment_ids')
    @classmethod
    def canonical_scope(cls, value):
        return sorted(set(value), key=str)

    @field_validator('question')
    @classmethod
    def nonblank(cls, value):
        value = value.strip()
        if not value:
            raise ValueError('question cannot be blank')
        return value


RunState = Literal['queued', 'running', 'stopping', 'succeeded', 'failed', 'cancelled', 'interrupted']


class MemoryReceiptView(BaseModel):
    id: UUID
    message_id: UUID
    status: str
    error_code: str | None = None
    message: str
    created_at: datetime
    updated_at: datetime


class QuestionResponse(BaseModel):
    user_message: MessageResponse
    assistant_message: MessageResponse
    memory_receipt: MemoryReceiptView | None = None


class RunEnvelope(BaseModel):
    version: Literal[1] = 1
    session_id: UUID
    run_id: UUID
    seq: int
    time: datetime
    data: dict[str, Any]


class RetryCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
