"""Reference-only, write-fenced agent checkpoints and pending writes.

The checkpointer stores only control state (references into artifacts, the
step counter, and the hooks a node is waiting on).  Model context and tool
results live outside these tables; a checkpoint therefore never carries plaintext
conversation content.  Table writes are guarded by the same application lease as
the owning assistant run, so an execution whose lease/epoch no longer matches the
Message row cannot progress or overwrite a successor.
"""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, LargeBinary, Uuid, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSON_VALUE


class AgentCheckpoint(Base):
    __tablename__ = 'ai_graph_checkpoints'

    thread_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(32))
    passed_checkpoint_config: Mapped[str | None] = mapped_column(String(1024))
    checkpoint: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False)
    metadata_: Mapped[dict] = mapped_column('metadata', JSON_VALUE, nullable=False)

    # Wall-clock fence (mirrors Message.lease_until) and run fence (run_id).
    fence_owning_run_id: Mapped[UUID] = mapped_column('graph_run_id', Uuid(), nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fence_until_lease: Mapped[bool] = mapped_column('_v1_fence', nullable=False, default=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))


class AgentCheckpointWrite(Base):
    __tablename__ = 'ai_graph_writes'

    thread_id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idx: Mapped[int] = mapped_column(BigInteger(), primary_key=True)
    channel: Mapped[str] = mapped_column(String(128), primary_key=True)
    type: Mapped[str | None] = mapped_column(String(64))
    serialized_value: Mapped[bytes] = mapped_column(LargeBinary())