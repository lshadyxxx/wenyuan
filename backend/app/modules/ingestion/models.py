from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class ParsingAttempt(Base):
    __tablename__ = 'parsing_attempts'
    __table_args__ = (UniqueConstraint('document_id', 'sequence', name='ux_parsing_attempt_sequence'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('tasks.id'), nullable=False)
    sequence: Mapped[int] = mapped_column(nullable=False, default=1, server_default=text('1'))
    previous_attempt_id: Mapped[UUID | None] = mapped_column(ForeignKey('parsing_attempts.id'))
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey('task_steps.id'), unique=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey('documents.id'), nullable=False)
    parser: Mapped[str] = mapped_column(String(32), nullable=False, default='mineru_cloud')
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default='preparing')
    config_snapshot: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    remote_batch_id: Mapped[str | None] = mapped_column(String(128))
    upload_url: Mapped[str | None] = mapped_column(Text())
    result_url: Mapped[str | None] = mapped_column(Text())
    remote_state: Mapped[str | None] = mapped_column(String(32))
    retry_count: Mapped[int] = mapped_column(nullable=False, default=0)
    wait_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wait_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wait_windows: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    page_states: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class ParsingArtifact(Base):
    __tablename__ = 'parsing_artifacts'
    __table_args__ = (UniqueConstraint('attempt_id', 'name', name='ux_parsing_artifact_name'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('parsing_attempts.id'), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    bucket: Mapped[str] = mapped_column(String(63), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class ProcessingGeneration(Base):
    __tablename__ = 'processing_generations'
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    identity: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey('documents.id'), nullable=False, index=True)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('parsing_attempts.id'), nullable=False)
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey('task_steps.id'), unique=True)
    pipeline_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    config_snapshot: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='queued')
    error_code: Mapped[str | None] = mapped_column(String(64))
    warnings: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    resources: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    diagnostics: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    processed_artifact_id: Mapped[UUID | None] = mapped_column(ForeignKey('parsing_artifacts.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GenerationResource(Base):
    __tablename__ = 'generation_resources'
    __table_args__ = (UniqueConstraint('generation_id','artifact_id',name='ux_generation_resource_artifact'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    generation_id: Mapped[UUID] = mapped_column(ForeignKey('processing_generations.id'), nullable=False)
    artifact_id: Mapped[UUID] = mapped_column(ForeignKey('parsing_artifacts.id'), nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    width: Mapped[int] = mapped_column(nullable=False)
    height: Mapped[int] = mapped_column(nullable=False)
