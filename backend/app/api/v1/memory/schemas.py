"""HTTP contracts for private memory management."""
from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MemoryOverview(BaseModel):
    total_items: int = Field(ge=0)
    active_items: int = Field(ge=0)
    disabled_items: int = Field(ge=0)
    total_topics: int = Field(ge=0)
    active_topics: int = Field(ge=0)
    pending_conflicts: int = Field(ge=0)


class MemorySettings(BaseModel):
    enabled: bool
    consent_generation: int
    revocation_epoch: int
    updated_at: datetime | None = None


class MemorySettingsPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    expected_generation: int = Field(ge=0)


class MemoryTopic(BaseModel):
    id: UUID
    name: str
    aliases: list[str] = Field(default_factory=list)
    status: str
    version: int
    item_count: int = 0
    summary: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    archived_at: datetime | None = None


class MemoryTopicCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, max_length=10)


class MemoryTopicPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=80)
    status: Literal['active', 'archived'] | None = None
    expected_version: int = Field(ge=1)


class MemoryItemToggle(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    expected_version: int = Field(ge=1)


class MemoryConflictResolve(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision_id: UUID
    expected_version: int = Field(ge=1)


class MemoryRunDetail(BaseModel):
    run_id: UUID
    status: str
    notice: str | None = None
    provided: list[dict] = Field(default_factory=list)
    not_provided_count: int = 0
    candidate_count: int = 0
    supplement_actions: list[dict] = Field(default_factory=list)
    budget: dict = Field(default_factory=dict)
    manifests: list[dict] = Field(default_factory=list)
