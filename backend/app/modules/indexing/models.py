from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class ChunkIndex(Base):
    __tablename__ = 'chunk_indexes'
    __table_args__ = (Index('ix_chunk_indexes_state', 'status', 'created_at'),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey('chunks.id'), nullable=False, index=True)
    revision_id: Mapped[UUID] = mapped_column(ForeignKey('chunk_revisions.id'), nullable=False)
    confirmation_id: Mapped[UUID] = mapped_column(ForeignKey('chunk_confirmations.id'), nullable=False, unique=True)
    step_id: Mapped[UUID] = mapped_column(ForeignKey('task_steps.id'), nullable=False, unique=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_count: Mapped[int | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='queued')
    phase: Mapped[str] = mapped_column(String(24), nullable=False, default='pending')
    vector: Mapped[list | None] = mapped_column(JSON_VALUE, nullable=True)
    retry_count: Mapped[int] = mapped_column(nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
