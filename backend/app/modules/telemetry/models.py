"""Trace span rows.

A span records metadata of one chat model call or one tool call: purpose,
token usage, timing, cost snapshot and hashes.  Prompts, answers and full
request bodies are never stored here; optional full content lives in a
separate private object bucket referenced by ``content_ref``.
"""
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Index, Integer, String, UniqueConstraint, Uuid,
    false)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TraceSpan(Base):
    __tablename__ = 'trace_spans'

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    # Run id (assistant messages.id); empty for calls outside any run.
    trace_id: Mapped[UUID | None] = mapped_column(Uuid())
    task_id: Mapped[UUID | None] = mapped_column(Uuid())
    account_id: Mapped[UUID | None] = mapped_column(Uuid())
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # chat | tool
    operation: Mapped[str] = mapped_column(String(32), nullable=False)  # chat | execute_tool
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    method: Mapped[str | None] = mapped_column(String(16))
    request_model: Mapped[str | None] = mapped_column(String(128))
    response_model: Mapped[str | None] = mapped_column(String(128))
    provider_config_sha256: Mapped[str | None] = mapped_column(String(64))
    prompt_id: Mapped[str | None] = mapped_column(String(96))
    tool_name: Mapped[str | None] = mapped_column(String(128))
    tool_schema_sha256: Mapped[str | None] = mapped_column(String(64))
    # Provider-reported usage only; never a local estimate.
    input_tokens: Mapped[int | None] = mapped_column(Integer())
    output_tokens: Mapped[int | None] = mapped_column(Integer())
    cost_micro: Mapped[int | None] = mapped_column(BigInteger())
    currency: Mapped[str | None] = mapped_column(String(3))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC))
    duration_ms: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    first_token_ms: Mapped[int | None] = mapped_column(Integer())
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok | error | cancelled
    error_code: Mapped[str | None] = mapped_column(String(64))
    finish_reason: Mapped[str | None] = mapped_column(String(32))
    # Skill BudgetedModels dispatch id; only Skill calls have one.
    dispatch_id: Mapped[str | None] = mapped_column(String(36))
    background: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default=false())
    request_sha256: Mapped[str | None] = mapped_column(String(64))
    response_sha256: Mapped[str | None] = mapped_column(String(64))
    content_captured: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default=false())
    content_ref: Mapped[str | None] = mapped_column(String(256))

    __table_args__ = (
        Index('ix_trace_spans_trace_started', 'trace_id', 'started_at'),
        Index('ix_trace_spans_account_started', 'account_id', 'started_at'),
        Index('ix_trace_spans_started', 'started_at'),
        Index('ix_trace_spans_purpose_started', 'purpose', 'started_at'),
    )


class UsageQuota(Base):
    """Single row (``id = 1``) of token quotas; an empty limit is not enforced."""
    __tablename__ = 'usage_quota'

    id: Mapped[int] = mapped_column(Integer(), primary_key=True)
    workspace_day: Mapped[int | None] = mapped_column(BigInteger())
    workspace_month: Mapped[int | None] = mapped_column(BigInteger())
    account_day: Mapped[int | None] = mapped_column(BigInteger())
    account_month: Mapped[int | None] = mapped_column(BigInteger())
    warn_ratio: Mapped[int] = mapped_column(Integer(), nullable=False, default=80, server_default='80')
    updated_by: Mapped[UUID | None] = mapped_column(Uuid())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageAlert(Base):
    """One quota reaching one level in one period, under the limit and ratio in force then."""
    __tablename__ = 'usage_alerts'

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # usage_quota
    scope: Mapped[str] = mapped_column(String(16), nullable=False)  # workspace | account
    # 'workspace' or the account id, so the unique key has no nullable column.
    account_key: Mapped[str] = mapped_column(String(36), nullable=False)
    period: Mapped[str] = mapped_column(String(8), nullable=False)  # day | month
    period_start: Mapped[date] = mapped_column(Date(), nullable=False)
    level: Mapped[str] = mapped_column(String(8), nullable=False)  # warn | alert
    limit_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    warn_ratio: Mapped[int] = mapped_column(Integer(), nullable=False)
    used_tokens: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_by: Mapped[UUID | None] = mapped_column(Uuid())
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint('source_type', 'scope', 'account_key', 'period', 'period_start', 'level',
            'limit_tokens', 'warn_ratio', name='uq_usage_alerts_current'),
        Index('ix_usage_alerts_period', 'period', 'period_start'),
    )
