from typing import Any, Literal
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator


class SkillTurn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task_id: UUID
    expected_version: int = Field(ge=1)
    action: Literal['auto', 'continue', 'explain', 'exit', 'respond'] = 'auto'
    result_run_id: UUID | None = None
    interaction_id: UUID | None = None
    response: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode='after')
    def response_identity(self):
        if (self.action == 'respond') != (self.interaction_id is not None):
            raise ValueError('respond requires an interaction_id')
        if self.action != 'respond' and self.response:
            raise ValueError('response is only accepted for respond')
        return self


class InteractionReply(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    expected_version: int = Field(ge=1)
    interaction_id: UUID
    action: Literal['confirm', 'submit', 'select', 'multi_select', 'text', 'skip', 'cancel']
    values: dict[str, Any] = Field(default_factory=dict, max_length=32)
    option_id: str | None = Field(default=None, max_length=128)
    option_ids: list[str] = Field(default_factory=list, max_length=10)
    source_session_id: UUID | None = None
    text: str = Field(default='', max_length=4000)


class InteractionView(BaseModel):
    id: UUID
    kind: Literal['inputs', 'confirm', 'select', 'multi_select', 'text']
    payload: dict[str, Any]
    expires_at: datetime
    task_version: int


class SkillTaskView(BaseModel):
    id: UUID
    session_id: UUID
    skill_id: UUID
    name: str
    display_name: str
    status: Literal['running', 'waiting', 'ready', 'paused', 'pausing', 'blocked', 'ended', 'closed', 'expired']
    version: int
    parameters: dict[str, Any]
    field_sources: dict[str, Any]
    scope: list[UUID]
    input_schema: dict[str, Any]
    result_run_id: UUID | None
    last_run_id: UUID | None
    expires_at: datetime
    interaction: InteractionView | None
    ended_at: datetime | None = None
    outcome: str = 'none'
    permitted_actions: list[str] = Field(default_factory=list)
    transferred_to: UUID | None = None


class SkillTaskPage(BaseModel):
    items: list[SkillTaskView]
    active_task: SkillTaskView | None
    selection_revision: int = 0
    capacity: int = 5
    server_time: datetime | None = None


class TaskCommandCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    command_id: UUID
    source_session_id: UUID
    expected_version: int = Field(ge=1)
    expected_selection_revision: int = Field(ge=0)
    action: Literal['pause', 'resume', 'close', 'transfer_to_new_session']


class TaskCommandView(BaseModel):
    command_id: UUID
    status: str
    task: SkillTaskView | None = None
    target_session_id: UUID | None = None
    resume_request_id: UUID | None = None
    resume_status: str | None = None
    resume_run_id: UUID | None = None
    error_code: str | None = None
