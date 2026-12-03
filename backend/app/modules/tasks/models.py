from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class ProcessingTask(Base):
    __tablename__ = "tasks"
    __table_args__ = (CheckConstraint("(document_id IS NOT NULL AND attachment_id IS NULL) OR (document_id IS NULL AND attachment_id IS NOT NULL)", name="ck_task_single_source"),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID | None] = mapped_column(ForeignKey("documents.id"), nullable=True, unique=True)
    attachment_id: Mapped[UUID | None] = mapped_column(ForeignKey("attachments.id"), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="waiting_dispatch")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    received_files: Mapped[int] = mapped_column(nullable=False, default=1)
    parsed_pages: Mapped[int | None] = mapped_column(nullable=True)
    config_snapshot: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    config_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskStep(Base):
    __tablename__ = "task_steps"
    __table_args__ = (UniqueConstraint("task_id", "kind", name="ux_task_steps_business_key"),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False, default="accept_source")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_epoch: Mapped[int] = mapped_column(nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskOutbox(Base):
    __tablename__ = "task_outbox"
    __table_args__ = (
        UniqueConstraint("step_id", "dispatch_no", name="ux_outbox_step_dispatch"),
        Index("ix_outbox_pending", "available_at", postgresql_where=text("published_at IS NULL")),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    step_id: Mapped[UUID] = mapped_column(ForeignKey("task_steps.id"), nullable=False)
    dispatch_no: Mapped[int] = mapped_column(nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TaskStage(Base):
    """Execution evidence only. TaskStep and its lease remain the authority."""
    __tablename__ = 'task_stages'
    __table_args__ = (
        UniqueConstraint('step_id', 'lease_epoch', 'name', name='ux_task_stage_execution_name'),
        Index('ix_task_stages_task_created', 'task_id', 'created_at'),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('tasks.id'), nullable=False)
    step_id: Mapped[UUID] = mapped_column(ForeignKey('task_steps.id'), nullable=False)
    lease_epoch: Mapped[int] = mapped_column(nullable=False)
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey('task_stages.id'))
    retry_of_id: Mapped[UUID | None] = mapped_column(ForeignKey('task_stages.id'))
    attempt_id: Mapped[UUID | None] = mapped_column(ForeignKey('parsing_attempts.id'))
    generation_id: Mapped[UUID | None] = mapped_column(ForeignKey('processing_generations.id'))
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(64))
    counts: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


# Direct worker/ingestion imports also need the newly referenced source table.
# Attachment models use string task foreign keys and do not import task models.
from app.modules.attachments import models as _attachment_models
