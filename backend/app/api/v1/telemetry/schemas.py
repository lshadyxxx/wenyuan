"""Response shapes for trace and usage reads. No prompt, answer or full content fields."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

RunStatus = Literal['running', 'succeeded', 'failed', 'cancelled', 'interrupted']


class TraceRun(BaseModel):
    id: UUID
    account_id: UUID | None
    username: str | None
    started_at: datetime
    kind: Literal['qa', 'skill']
    skill_name: str | None
    model_calls: int
    tool_calls: int
    input_tokens: int | None
    output_tokens: int | None
    cost_micro: int | None
    currency: str | None
    duration_ms: int | None
    status: RunStatus
    missing_usage: int


class TraceRunPage(BaseModel):
    items: list[TraceRun]
    next_cursor: str | None


class TraceSpanView(BaseModel):
    id: UUID
    kind: Literal['chat', 'tool']
    operation: str
    purpose: str
    method: str | None
    request_model: str | None
    response_model: str | None
    tool_name: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_micro: int | None
    currency: str | None
    started_at: datetime
    duration_ms: int
    first_token_ms: int | None
    status: Literal['ok', 'error', 'cancelled']
    error_code: str | None
    finish_reason: str | None
    background: bool


class TraceRunSpans(BaseModel):
    run_id: UUID
    items: list[TraceSpanView]


class AccountUsage(BaseModel):
    account_id: UUID
    username: str
    tokens: int
    missing_usage: int


class UsagePeriod(BaseModel):
    start: date
    end: date
    workspace_tokens: int | None
    workspace_missing_usage: int | None
    accounts: list[AccountUsage]


class UsageSummary(BaseModel):
    date: date
    day: UsagePeriod
    month: UsagePeriod
