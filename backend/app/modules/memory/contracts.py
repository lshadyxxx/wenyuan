"""Wire/domain contracts for memory extraction and compiled packets."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class FieldEvidence(Contract):
    path: str = Field(max_length=160)
    unit_id: str = Field(max_length=24)
    redacted_start: int | None = Field(default=None, ge=0)
    redacted_end: int | None = Field(default=None, gt=0)
    # A unique literal locator is an alternative to model-counted coordinates.
    quote: str | None = Field(default=None, max_length=12000)


class UnitCoverage(Contract):
    unit_id: str = Field(max_length=24)
    status: Literal['captured', 'no_capture', 'uncertain', 'not_processed']
    operation_indexes: list[int] = Field(default_factory=list, max_length=12)
    reason: Literal['no_durable_information', 'sensitive_content', 'scope_unresolved',
                    'uncertain', 'overflow', 'oversized_claim', 'budget_exceeded'] | None = None


class ExtractedOperation(Contract):
    """One candidate produced by the production extraction adapter.

    ``quote`` must be a literal span of the redacted user message.  The server
    never trusts model-provided owner/scope identifiers beyond enum choices and
    verifies the quote before creating support.
    """
    action: Literal['create', 'add_support', 'correct', 'add_value', 'remove_value', 'no_capture'] = 'create'
    target_item_id: UUID | None = None
    attribute: str | None = None
    value: Any = None
    assertion_kind: Literal['fact', 'preference', 'decision', 'constraint', 'status', 'event',
        'experience', 'rule', 'user_reported_status'] = 'fact'
    scope: Literal['topic', 'global'] = 'topic'
    topic_id: UUID | None = None
    topic_name: str | None = None
    new_topic_name: str | None = None
    explicit_topic: bool = False
    identity: str | None = None
    conditions: list[Any] = Field(default_factory=list)
    valid_from: str | None = None
    valid_to: str | None = None
    update_kind: Literal['new', 'add_support', 'correction', 'uncertain', 'add_value', 'remove_value', 'event'] = 'new'
    quote: str = ''
    verification: Literal['user_stated', 'user_reported'] = 'user_stated'
    server_unit_id: str | None = Field(default=None, max_length=24)
    field_evidence: list[FieldEvidence] = Field(default_factory=list, max_length=64)

    @field_validator('conditions')
    @classmethod
    def bounded_conditions(cls, value):
        if len(value) > 8:
            raise ValueError('too many conditions')
        for item in value:
            if isinstance(item, dict) and len(str(item)) > 500:
                raise ValueError('condition too long')
            if not isinstance(item, (dict, str)) or len(str(item)) > 500:
                raise ValueError('condition type')
        return value

    @field_validator('quote')
    @classmethod
    def bounded_quote(cls, value):
        if len(value or '') > 12000:
            raise ValueError('quote exceeds complete-claim boundary')
        return value or ''


class ExtractionResult(Contract):
    _provider_observation: dict = PrivateAttr(default_factory=dict)
    schema_version: Literal[1, 2] = 1
    operations: list[ExtractedOperation] = Field(default_factory=list, max_length=12)
    skipped_reason: str | None = None
    input_units: list[UnitCoverage] = Field(default_factory=list, max_length=8)


@dataclass
class MemoryPacket:
    owner_id: UUID | None = None
    topic_id: UUID | None = None
    topic_name: str | None = None
    topic_status: str | None = None
    manifest_id: UUID | None = None
    call_id: UUID | None = None
    epoch: int = 0
    status: str = 'empty'
    reason: str | None = None
    notice: str | None = None
    prompt_message: dict | None = None
    refs: list[dict] = field(default_factory=list)
    candidate_refs: list[dict] = field(default_factory=list)
    supplement_actions: list[dict] = field(default_factory=list)
    budget: dict = field(default_factory=dict)
    input_bytes: int = 0

    def __bool__(self) -> bool:
        return bool(self.refs)

    @property
    def has_prompt(self) -> bool:
        return bool(self.prompt_message)


def _wire(value):
    if isinstance(value, (UUID,)):
        return str(value)
    return value


def as_manifest_refs(refs: list[dict]) -> list[dict]:
    """Strip body-bearing fields before persisting a manifest."""
    output = []
    for ref in refs:
        output.append({key: _wire(ref.get(key)) for key in (
            'item_id', 'revision_id', 'revision_no', 'topic_id', 'topic_name',
            'attribute_key', 'assertion_kind', 'mode', 'reason',
            'source_id', 'source_seq', 'support_id',
            'excerpt_start', 'excerpt_end', 'excerpt_hash') if ref.get(key) is not None})
    return output


def as_candidate_refs(refs: list[dict]) -> list[dict]:
    output = []
    for ref in refs:
        output.append({key: _wire(ref.get(key)) for key in (
            'item_id', 'revision_id', 'topic_id', 'topic_name', 'attribute_key', 'mode') if ref.get(key) is not None})
    return output
