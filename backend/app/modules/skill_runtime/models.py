"""Conversation-scoped business state. Execution leases remain owned by messages."""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSON_VALUE


class SkillTask(Base):
    __tablename__ = 'skill_tasks'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    principal_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    skill_id: Mapped[UUID] = mapped_column(ForeignKey('capability_entries.id'), nullable=False)
    skill_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='running')
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    origin_session_id: Mapped[UUID | None] = mapped_column(Uuid())
    runtime: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    parameters: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    field_sources: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    scope: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    last_run_id: Mapped[UUID | None] = mapped_column(Uuid())
    result_run_id: Mapped[UUID | None] = mapped_column(Uuid())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dock_hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    __table_args__ = (Index('ix_skill_tasks_session', 'session_id', 'updated_at'),)


class SkillInteraction(Base):
    __tablename__ = 'skill_interactions'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('skill_tasks.id'), nullable=False)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)
    task_version: Mapped[int] = mapped_column(nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='pending')
    payload: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    checkpoint: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    resume_at: Mapped[str] = mapped_column(String(32), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_request_id: Mapped[UUID | None] = mapped_column(Uuid())
    response_digest: Mapped[str | None] = mapped_column(String(64))
    response_run_id: Mapped[UUID | None] = mapped_column(Uuid())
    response: Mapped[dict | None] = mapped_column(JSON_VALUE)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    __table_args__ = (Index('ix_skill_interactions_task', 'task_id', 'status'),)


class SkillCommand(Base):
    __tablename__ = 'skill_commands'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('skill_tasks.id'), nullable=False)
    source_session_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='pending')
    result: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class SkillOperation(Base):
    __tablename__ = 'skill_operations'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('skill_tasks.id'), nullable=False)
    operation_key: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    receipts: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    __table_args__ = (UniqueConstraint('task_id', 'operation_key', name='uq_skill_operation'),)
