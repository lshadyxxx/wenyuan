"""Durable session sources; immutable attempts/generations outlive the current pointer."""
from datetime import UTC, datetime
from uuid import UUID, uuid4
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.db.types import JSON_VALUE


def utcnow():
    return datetime.now(UTC)


class AttachmentBatch(Base):
    __tablename__ = 'attachment_batches'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    results: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (UniqueConstraint('session_id', 'request_id', name='ux_attachment_batch_request'),)


class Attachment(Base):
    __tablename__ = 'attachments'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    batch_id: Mapped[UUID] = mapped_column(ForeignKey('attachment_batches.id'), nullable=False)
    client_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    bucket: Mapped[str] = mapped_column(String(63), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    parser: Mapped[str] = mapped_column(String(32), nullable=False)
    config_snapshot: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default='queued')
    current_attempt_id: Mapped[UUID | None] = mapped_column(Uuid())
    current_generation_id: Mapped[UUID | None] = mapped_column(Uuid())
    coverage: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    diagnostics: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    error: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('session_id','client_id',name='ux_attachment_client'),
        Index('ix_attachments_session_created','session_id','created_at','id'),
        Index('ix_attachments_expiry','expires_at','cleaned_at'),
    )


class AttachmentAttempt(Base):
    __tablename__ = 'attachment_attempts'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    attachment_id: Mapped[UUID] = mapped_column(ForeignKey('attachments.id'), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    previous_attempt_id: Mapped[UUID | None] = mapped_column(ForeignKey('attachment_attempts.id'))
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey('task_steps.id'), unique=True)
    parser: Mapped[str] = mapped_column(String(32), nullable=False)
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default='preparing')
    config_snapshot: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    remote_batch_id: Mapped[str | None] = mapped_column(String(128))
    upload_url: Mapped[str | None] = mapped_column(Text())
    result_url: Mapped[str | None] = mapped_column(Text())
    remote_state: Mapped[str | None] = mapped_column(String(32))
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    wait_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wait_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    warnings: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    error: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('attachment_id','sequence',name='ux_attachment_attempt_sequence'),
        UniqueConstraint('attachment_id','request_id',name='ux_attachment_attempt_request'),
    )


class AttachmentGeneration(Base):
    __tablename__ = 'attachment_generations'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    attachment_id: Mapped[UUID] = mapped_column(ForeignKey('attachments.id'), nullable=False)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('attachment_attempts.id'), nullable=False, unique=True)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pipeline_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='queued')
    coverage: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    diagnostics: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    error: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AttachmentArtifact(Base):
    __tablename__ = 'attachment_artifacts'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    attachment_id: Mapped[UUID] = mapped_column(ForeignKey('attachments.id'), nullable=False)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('attachment_attempts.id'), nullable=False)
    generation_id: Mapped[UUID | None] = mapped_column(ForeignKey('attachment_generations.id'))
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    bucket: Mapped[str] = mapped_column(String(63), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (UniqueConstraint('attempt_id','name',name='ux_attachment_artifact_name'),)
