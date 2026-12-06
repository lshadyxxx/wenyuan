"""Capability registry and call records for MCP-backed and Skill capabilities.

These tables are the *administrative* record of what the agent runtime can call.
They are not an authority over what the model may request — that stays the QA
planner's ``capabilities`` contract, which reports ``capability_gap`` when a
task needs a capability that is not registered or not currently executable.

A registry entry records identity, provenance (source path / service), a schema
(Fernet-encodable JSON) and a current fingerprint.  ``capability_calls`` is an
append-only audit of who asked for what, whether it ran, and the doc/kind of
result — call payloads and results are stored as references (message ids, schema
fingerprints), never as loose plaintext, matching the reference-only discipline.
"""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import JSON_VALUE

# Capability provenance: from a declared Skill directory or an MCP service port.


class CapabilityEntry(Base):
    __tablename__ = 'capability_entries'

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # 'skill' | 'mcp'
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # Provenance: skill file path/version, or MCP service address + tool.
    origin_path: Mapped[str | None] = mapped_column(String(512))
    origin_version: Mapped[str | None] = mapped_column(String(64))
    schema_fingerprint: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(512), nullable=False, default='')
    # Status the agent runtime reports to the planner.
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='registered')
    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True, server_default=true())
    # Historical mock marker retained for migration/data compatibility only.
    mock_payload: Mapped[str | None] = mapped_column(String(32))
    server_id: Mapped[str | None] = mapped_column(String(64))
    access: Mapped[str] = mapped_column(String(8), nullable=False, default='read', server_default='read')
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSON_VALUE, nullable=False, default=dict, server_default='{}')
    status_reason: Mapped[str | None] = mapped_column(String(256))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    __table_args__ = (UniqueConstraint('source', 'name', name='uq_capability_source_name'),)


class CapabilityGrant(Base):
    __tablename__ = 'capability_grants'
    account_id: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), primary_key=True)
    entry_id: Mapped[UUID] = mapped_column(ForeignKey('capability_entries.id'), primary_key=True)
    granted_by: Mapped[UUID] = mapped_column(ForeignKey('accounts.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class SkillKnowledgeBinding(Base):
    __tablename__ = 'skill_kb_bindings'
    entry_id: Mapped[UUID] = mapped_column(ForeignKey('capability_entries.id'), primary_key=True)
    knowledge_base_id: Mapped[UUID] = mapped_column(ForeignKey('knowledge_bases.id'), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

class CapabilityCall(Base):
    __tablename__ = 'capability_calls'

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    entry_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, index=True)
    # Reference into the owning run/attempt, not a raw payload.
    run_id: Mapped[UUID | None] = mapped_column(Uuid())
    message_id: Mapped[UUID | None] = mapped_column(Uuid())
    args_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # ran | capability_gap | invalid_arg
    result_kind: Mapped[str | None] = mapped_column(String(32))  # erp | kb | calc | error
    result_ref: Mapped[str | None] = mapped_column(String(512))
    account_id: Mapped[UUID | None] = mapped_column(Uuid())
    skill_entry_id: Mapped[UUID | None] = mapped_column(Uuid())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    result_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
