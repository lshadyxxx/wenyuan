from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class QASession(Base):
    __tablename__ = 'sessions'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=lambda: SHARED_WORKSPACE_ID)
    principal_id: Mapped[UUID | None] = mapped_column(Uuid())
    memory_subject_id: Mapped[UUID | None] = mapped_column(Uuid())
    # Current topic is only a default for composition.  Every run freezes its
    # resolved scope; changing this column never rewrites old messages.
    memory_topic_id: Mapped[UUID | None] = mapped_column(Uuid())
    agent_id: Mapped[UUID | None] = mapped_column(Uuid())
    external_session_ref: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(100), nullable=False, default='新对话')
    description: Mapped[str] = mapped_column(Text(), nullable=False, default='')
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default='web')
    last_request_state: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index('ix_sessions_workspace_updated', 'workspace_id', 'updated_at', 'id'),
        Index('ix_sessions_principal_updated', 'principal_id', 'updated_at', 'id'),
        Index('ix_sessions_memory_topic', 'memory_topic_id'))


class Message(Base):
    """An assistant message is the sole authoritative QA run."""
    __tablename__ = 'messages'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    request_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    user_message_id: Mapped[UUID | None] = mapped_column(ForeignKey('messages.id'))
    retry_of_message_id: Mapped[UUID | None] = mapped_column(ForeignKey('messages.id'))
    attempt_no: Mapped[int] = mapped_column(nullable=False, default=1)
    content: Mapped[str] = mapped_column(Text(), nullable=False, default='')
    run_state: Mapped[str | None] = mapped_column(String(24))
    stage: Mapped[str | None] = mapped_column(String(40))
    execution_context: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    turn_context: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    planning_context: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict, server_default=text("'{}'"))
    result_context: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict, server_default=text("'{}'"))
    source_references: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    knowledge_references: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    usage: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    error: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    diagnostics: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    last_seq: Mapped[int] = mapped_column(nullable=False, default=0)
    owner: Mapped[str | None] = mapped_column(String(36))
    lease_epoch: Mapped[int] = mapped_column(nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default='web')
    agent_id: Mapped[UUID | None] = mapped_column(Uuid())
    model_id: Mapped[str | None] = mapped_column(String(255))
    agent_steps: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    used_memories: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    mentioned_items: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    images: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    attachments: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    is_fallback: Mapped[bool | None] = mapped_column(Boolean())
    agent_duration_ms: Mapped[int | None] = mapped_column(BigInteger())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    __table_args__ = (
        Index('ix_messages_session_order', 'session_id', 'created_at', 'id'),
        Index('ix_messages_claim', 'run_state', 'created_at'),
        Index('ux_messages_session_active', 'session_id', unique=True,
              postgresql_where=text("role = 'assistant' AND run_state IN ('queued','running','stopping')"),
              sqlite_where=text("role = 'assistant' AND run_state IN ('queued','running','stopping')")),
    )
