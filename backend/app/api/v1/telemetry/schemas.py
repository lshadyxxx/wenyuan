"""Response shapes for trace and usage reads. No prompt, answer or full content fields."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictInt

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
    error_code: str | None
    error_message: str | None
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


class QuotaView(BaseModel):
    workspace_day: int | None
    workspace_month: int | None
    account_day: int | None
    account_month: int | None
    warn_ratio: int
    updated_by: str | None
    updated_at: datetime | None


class QuotaUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    workspace_day: StrictInt | None = None
    workspace_month: StrictInt | None = None
    account_day: StrictInt | None = None
    account_month: StrictInt | None = None
    warn_ratio: StrictInt = 80


class UsageAlertView(BaseModel):
    id: UUID
    scope: Literal['workspace', 'account']
    account_id: UUID | None
    username: str | None
    period: Literal['day', 'month']
    period_start: date
    level: Literal['warn', 'alert']
    limit_tokens: int
    warn_ratio: int
    used_tokens: int
    triggered_at: datetime
    acknowledged_by: str | None
    acknowledged_at: datetime | None


class UsageAlerts(BaseModel):
    open: list[UsageAlertView]
    acknowledged: list[UsageAlertView]


class AlertSummary(BaseModel):
    unread: int
