from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class DraftSet(Base):
    __tablename__ = 'draft_sets'
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('parsing_attempts.id'), nullable=False)
    generation_id: Mapped[UUID | None] = mapped_column(ForeignKey('processing_generations.id'), unique=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey('documents.id'), nullable=False)
    source_file_id: Mapped[UUID] = mapped_column(ForeignKey('source_files.id'), nullable=False)
    core_version: Mapped[str] = mapped_column(String(64), nullable=False)
    diagnostics: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON_VALUE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class Chunk(Base):
    __tablename__ = 'chunks'
    __table_args__ = (UniqueConstraint('draft_set_id', 'kind', 'seq', name='ux_chunks_draft_order'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    draft_set_id: Mapped[UUID] = mapped_column(ForeignKey('draft_sets.id'), nullable=False)
    document_id: Mapped[UUID] = mapped_column(ForeignKey('documents.id'), nullable=False)
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey('chunks.id'))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    seq: Mapped[int] = mapped_column(nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)
    edit_version: Mapped[int] = mapped_column(nullable=False, default=1)
    toggle_version: Mapped[int] = mapped_column(nullable=False, default=1, server_default=text("1"))
    confirmation_version: Mapped[int] = mapped_column(nullable=False, default=0, server_default=text("0"))
    # Independent pointers are application-validated; drafts never imply confirmation.
    draft_revision_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    confirmed_revision_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    active_revision_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    active_index_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))


class ChunkRevision(Base):
    __tablename__ = 'chunk_revisions'
    __table_args__ = (UniqueConstraint('chunk_id', 'revision', name='ux_chunk_revision'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey('chunks.id'), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False, default=1)
    content: Mapped[str] = mapped_column(Text(), nullable=False)
    context_header: Mapped[str] = mapped_column(Text(), nullable=False, default='')
    source_start: Mapped[int] = mapped_column(nullable=False)
    source_end: Mapped[int] = mapped_column(nullable=False)
    source_locations: Mapped[list] = mapped_column(JSON_VALUE, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON_VALUE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class ChunkCheck(Base):
    __tablename__ = 'chunk_checks'
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    revision_id: Mapped[UUID] = mapped_column(ForeignKey('chunk_revisions.id'), nullable=False, index=True)
    body_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rules_version: Mapped[str] = mapped_column(String(64), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    report: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class ChunkConfirmation(Base):
    __tablename__ = 'chunk_confirmations'
    __table_args__ = (UniqueConstraint('chunk_id', 'version', name='ux_chunk_confirmation_version'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey('chunks.id'), nullable=False)
    revision_id: Mapped[UUID] = mapped_column(ForeignKey('chunk_revisions.id'), nullable=False)
    check_id: Mapped[UUID] = mapped_column(ForeignKey('chunk_checks.id'), nullable=False, unique=True)
    version: Mapped[int] = mapped_column(nullable=False)
    accepted_warning_codes: Mapped[list] = mapped_column(JSON_VALUE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
