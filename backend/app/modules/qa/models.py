from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Text, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

from app.db.types import JSON_VALUE
from app.core.identity import SHARED_WORKSPACE_ID


class QARequest(Base):
    __tablename__ = 'qa_requests'
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), primary_key=True)
    request_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_message_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)
    assistant_message_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)


class ConversationSummary(Base):
    """Derived, auditable memory of rounds older than the recent history window.

    Original messages are never deleted or rewritten.  Only one record per
    session may be ``active``; older ones remain for audit with a terminal
    status.  ``covered_rounds`` lets a later request detect deletions or edits
    of any covered message and invalidate the summary.
    """
    __tablename__ = 'conversation_summaries'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey('sessions.id'), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='active')
    generation: Mapped[int] = mapped_column(nullable=False, default=1)
    origin_user_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    origin_answer_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    covered_rounds: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    covered_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    covered_count: Mapped[int] = mapped_column(nullable=False)
    summary: Mapped[str] = mapped_column(Text(), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    estimated_input_bytes: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidation_reason: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        Index('ix_conversation_summaries_session_status', 'session_id', 'status'),
        Index('ux_conversation_summaries_active', 'session_id', unique=True,
              postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'")),
    )


class RunEvent(Base):
    __tablename__ = 'run_events'
    run_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    protocol_version: Mapped[int] = mapped_column(nullable=False, default=1)
    data: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
