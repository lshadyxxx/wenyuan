from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class UploadBatch(Base):
    __tablename__ = "upload_batches"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    knowledge_base_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge_bases.id"), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    mineru_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    parser_overrides: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict, server_default=text("'{}'"))
    import_overrides: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    config_snapshot: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    kb_config_version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_kb_created", "knowledge_base_id", "created_at"),
        Index("ix_documents_kb_sha256", "knowledge_base_id", "sha256"),
        Index("ix_documents_kb_filename", "knowledge_base_id", "filename"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    knowledge_base_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge_bases.id"), nullable=False)
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("upload_batches.id"), nullable=False)
    current_parsing_attempt_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    current_draft_set_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    processing_generation_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="pdf", server_default=text("'pdf'"))
    media_type: Mapped[str] = mapped_column(String(128), nullable=False, default="application/pdf")
    config_snapshot: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    config_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    page_count: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class SourceFile(Base):
    __tablename__ = "source_files"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id"), nullable=False, unique=True)
    bucket: Mapped[str] = mapped_column(String(63), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
