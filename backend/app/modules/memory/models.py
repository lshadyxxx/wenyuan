"""Account-private memory state.

PostgreSQL is the authority for eligibility and versions.  Derived projections
and indexes may be rebuilt; they never grant access on their own.  Deleted
revision bodies are redacted in place by the cleanup worker, while stable
non-body tombstones prevent an old source from recreating the same item.
"""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.identity import SHARED_WORKSPACE_ID
from app.db.base import Base
from app.db.types import JSON_VALUE


def utcnow():
    return datetime.now(UTC)


class MemorySubject(Base):
    """One private memory owner.  Created lazily, disabled until opted in."""
    __tablename__ = 'memory_subjects'
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=lambda: SHARED_WORKSPACE_ID)
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    # Incremented on every toggle.  Queued work from an older generation never commits.
    consent_generation: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    # Incremented on every change that can invalidate an already-compiled packet.
    revocation_epoch: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class MemoryTopic(Base):
    """Optional, account-private long-lived project/task scope.

    ``id`` is the identity.  Display names are unique per owner so an
    ambiguous name is never silently resolved; renaming does not change id.
    """
    __tablename__ = 'memory_topics'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=lambda: SHARED_WORKSPACE_ID)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    aliases: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='active')
    version: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint('owner_id', 'name', name='ux_memory_topics_owner_name'),
        Index('ix_memory_topics_owner_status', 'owner_id', 'status', 'updated_at'),
    )


class MemorySource(Base):
    """A committed user message eligible to support memory.

    Only a reference and hash are persisted.  The body stays in the original
    message; the capture worker re-reads it under the owner/consent checks.
    """
    __tablename__ = 'memory_sources'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=lambda: SHARED_WORKSPACE_ID)
    message_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)
    message_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    message_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_seq: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    consent_generation: Mapped[int] = mapped_column(Integer(), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='eligible')
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('message_id', name='ux_memory_sources_message'),
        Index('ix_memory_sources_owner_status_seq', 'owner_id', 'status', 'source_seq'),
    )


class MemoryAttributeDefinition(Base):
    """Standard attributes plus controlled extensions created by capture."""
    __tablename__ = 'memory_attribute_definitions'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    canonical_key: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    value_type: Mapped[str] = mapped_column(String(24), nullable=False, default='text')
    cardinality: Mapped[str] = mapped_column(String(16), nullable=False, default='single')
    scope_kind: Mapped[str] = mapped_column(String(16), nullable=False, default='any')
    update_policy: Mapped[str] = mapped_column(String(24), nullable=False, default='correct')
    schema_version: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    extension: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class MemoryItem(Base):
    """Stable identity for one attribute within one topic/scope.

    Deleted rows remain as non-readable identity anchors; their revision bodies
    are redacted by cleanup.  A future explicit statement after the deletion
    boundary may create a new item with the same identity.
    """
    __tablename__ = 'memory_items'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, default=lambda: SHARED_WORKSPACE_ID)
    topic_id: Mapped[UUID | None] = mapped_column(ForeignKey('memory_topics.id'))
    attribute_key: Mapped[str] = mapped_column(String(120), nullable=False)
    identity_key: Mapped[str] = mapped_column(String(200), nullable=False)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    assertion_kind: Mapped[str] = mapped_column(String(24), nullable=False, default='fact')
    normalized_scope: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    current_revision_id: Mapped[UUID | None] = mapped_column(Uuid())
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)
    conflict_pending: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidation_reason: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_id: Mapped[UUID | None] = mapped_column(Uuid())
    __table_args__ = (
        Index('ux_memory_items_owner_identity_live', 'owner_id', 'identity_hash', unique=True,
              postgresql_where=text('deleted_at IS NULL'), sqlite_where=text('deleted_at IS NULL')),
        Index('ix_memory_items_owner_topic', 'owner_id', 'topic_id', 'updated_at'),
        Index('ix_memory_items_owner_deleted', 'owner_id', 'deleted_at'),
    )


class MemoryRevision(Base):
    """Immutable value/conditions version; cleanup may redact the body."""
    __tablename__ = 'memory_revisions'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    item_id: Mapped[UUID] = mapped_column(ForeignKey('memory_items.id'), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    revision_no: Mapped[int] = mapped_column(Integer(), nullable=False)
    value: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    text_repr: Mapped[str] = mapped_column(Text(), nullable=False, default='')
    conditions: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    assertion_kind: Mapped[str] = mapped_column(String(24), nullable=False, default='fact')
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='current')
    supersedes_id: Mapped[UUID | None] = mapped_column(Uuid())
    source_seq_max: Mapped[int] = mapped_column(BigInteger(), nullable=False, default=0)
    redacted: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    redacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('item_id', 'revision_no', name='ux_memory_revisions_item_no'),
        Index('ix_memory_revisions_item_status', 'item_id', 'status'),
    )


class MemoryRevisionSupport(Base):
    """A user-message span supporting a revision.

    Assistant relays, summaries and repeated extraction of the same message are
    not independent support, so uniqueness is (revision, source).
    """
    __tablename__ = 'memory_revision_supports'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    revision_id: Mapped[UUID] = mapped_column(ForeignKey('memory_revisions.id'), nullable=False)
    source_id: Mapped[UUID] = mapped_column(ForeignKey('memory_sources.id'), nullable=False)
    source_seq: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    span_start: Mapped[int | None] = mapped_column(Integer())
    span_end: Mapped[int | None] = mapped_column(Integer())
    span_text: Mapped[str | None] = mapped_column(Text())
    quote_redacted: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    evidence_map: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('revision_id', 'source_id', name='ux_memory_support_revision_source'),
        Index('ix_memory_support_source', 'source_id'),
    )


class MemoryConflict(Base):
    __tablename__ = 'memory_conflicts'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    item_id: Mapped[UUID] = mapped_column(ForeignKey('memory_items.id'), nullable=False)
    attribute_key: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='pending')
    revision_ids: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    detail: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_revision_id: Mapped[UUID | None] = mapped_column(Uuid())
    __table_args__ = (
        Index('ix_memory_conflicts_owner_status', 'owner_id', 'status', 'created_at'),
        Index('ix_memory_conflicts_item', 'item_id'),
    )


class MemoryJob(Base):
    """Durable background work.  Leases fence late workers after revocation."""
    __tablename__ = 'memory_jobs'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default='capture')
    source_id: Mapped[UUID | None] = mapped_column(ForeignKey('memory_sources.id'))
    deletion_id: Mapped[UUID | None] = mapped_column(Uuid())
    # Topic visible in the conversation when this message was sent.  It is a
    # cue for item attribution, not a durable fact about the message.
    topic_hint_id: Mapped[UUID | None] = mapped_column(ForeignKey('memory_topics.id'))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='queued')
    attempts: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_epoch: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_generation: Mapped[int | None] = mapped_column(Integer())
    explicit: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    error_code: Mapped[str | None] = mapped_column(String(64))
    capture_report: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    # Run (assistant message id) whose question queued this capture; used only for tracing.
    trace_id: Mapped[UUID | None] = mapped_column(Uuid())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        Index('ix_memory_jobs_status_available', 'status', 'available_at'),
        Index('ix_memory_jobs_owner_kind', 'owner_id', 'kind', 'created_at'),
    )


class MemoryOutbox(Base):
    __tablename__ = 'memory_outbox'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(ForeignKey('memory_jobs.id'), nullable=False)
    dispatch_no: Mapped[int] = mapped_column(Integer(), nullable=False, default=1)
    attempts: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint('job_id', 'dispatch_no', name='ux_memory_outbox_job_dispatch'),
        Index('ix_memory_outbox_pending', 'available_at', postgresql_where=text('published_at IS NULL')),
    )


class MemoryReceipt(Base):
    """Independent explicit-save receipt; never inferred from answer success."""
    __tablename__ = 'memory_receipts'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    message_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)
    job_id: Mapped[UUID | None] = mapped_column(ForeignKey('memory_jobs.id'))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='saving')
    error_code: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(300), nullable=False, default='')
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('message_id', name='ux_memory_receipts_message'),
        Index('ix_memory_receipts_owner', 'owner_id', 'created_at'),
    )


class MemoryDeletion(Base):
    __tablename__ = 'memory_deletions'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    target_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='pending')
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    tombstone_id: Mapped[UUID | None] = mapped_column(Uuid())
    __table_args__ = (Index('ix_memory_deletions_owner', 'owner_id', 'created_at'),)


class MemoryCleanupComponent(Base):
    __tablename__ = 'memory_cleanup_components'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    deletion_id: Mapped[UUID] = mapped_column(ForeignKey('memory_deletions.id'), nullable=False)
    component: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='pending')
    attempts: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    proof: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint('deletion_id', 'component', name='ux_memory_cleanup_component'),
        Index('ix_memory_cleanup_status', 'status', 'updated_at'),
    )


class MemoryTombstone(Base):
    """Non-body anti-resurrection marker.

    Old sources at or below ``source_seq_max`` cannot recreate this identity.
    A genuinely new explicit statement after the boundary may do so.
    """
    __tablename__ = 'memory_tombstones'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    item_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    topic_id: Mapped[UUID | None] = mapped_column(Uuid())
    attribute_key: Mapped[str] = mapped_column(String(120), nullable=False)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_seq_max: Mapped[int] = mapped_column(BigInteger(), nullable=False, default=0)
    # Non-body claim coordinates used to distinguish an overlapping paraphrase
    # of a deleted event from a different occurrence in the same old message.
    claim_spans: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    deletion_id: Mapped[UUID] = mapped_column(ForeignKey('memory_deletions.id'), nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (Index('ix_memory_tombstones_owner_identity', 'owner_id', 'identity_hash'),)


class MemoryUseManifest(Base):
    """Per-call reference manifest.  Contains no memory body.

    Candidate/compiled/admitted/completed/unknown are distinct so UI never
    presents a candidate as actually provided.
    """
    __tablename__ = 'memory_use_manifests'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('messages.id'), nullable=False)
    call_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, unique=True)
    topic_id: Mapped[UUID | None] = mapped_column(Uuid())
    topic_name: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='compiled')
    visibility: Mapped[str] = mapped_column(String(24), nullable=False, default='current')
    packet_epoch: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    admission_epoch: Mapped[int | None] = mapped_column(Integer())
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False, default='')
    prompt_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default='')
    revision_refs: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    candidate_refs: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    supplement_actions: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    budget: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict)
    notice: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        Index('ix_memory_manifests_run', 'run_id', 'created_at'),
        Index('ix_memory_manifests_owner', 'owner_id', 'created_at'),
    )


class MemoryProjection(Base):
    """Rebuildable topic summary; invalidated by delete/update/source revocation."""
    __tablename__ = 'memory_projections'
    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    topic_id: Mapped[UUID] = mapped_column(ForeignKey('memory_topics.id'), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default='topic_summary')
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='active')
    revision_ids: Mapped[list] = mapped_column(JSON_VALUE, nullable=False, default=list)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, default='')
    content: Mapped[str] = mapped_column(Text(), nullable=False, default='')
    policy_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index('ux_memory_projection_active', 'owner_id', 'topic_id', 'kind', unique=True,
              postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'")),
    )
