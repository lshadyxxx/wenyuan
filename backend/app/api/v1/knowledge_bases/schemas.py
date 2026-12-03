from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


from app.processing.chunking.config import ChunkConfig
from app.modules.knowledge_bases.contracts import ProcessingDefaults


class KnowledgeBaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    processing_defaults: ProcessingDefaults = Field(default_factory=ProcessingDefaults)
    name: str
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        name = value.strip()
        if not name or len(name) > 100:
            raise ValueError("name must contain 1 to 100 characters")
        return name


class KnowledgeBaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str
    type: Literal["document"]
    processing_defaults: dict[str, object]
    config_version: int
    edit_version: int
    created_at: datetime
    updated_at: datetime


class KnowledgeBaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    description: str = Field(max_length=2000)
    expected_edit_version: int = Field(ge=1)

    normalize_name = field_validator("name")(KnowledgeBaseCreate.normalize_name.__func__)


class DeletionPreview(BaseModel):
    knowledge_base_id: UUID
    name: str
    document_count: int
    preview_token: str


class KnowledgeBaseDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_token: str = Field(pattern="^[a-f0-9]{64}$")


class DefaultsResponse(BaseModel):
    overrides: ProcessingDefaults
    effective: ChunkConfig
    system_defaults: ChunkConfig
    config_version: int
    preview_max_codepoints: int
    preview_timeout_seconds: float


class DefaultsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_config_version: int = Field(ge=1)
    overrides: ProcessingDefaults
    # Complete replacement: absent override keys restore system defaults.


class KnowledgeOverview(BaseModel):
    document_count: int = Field(ge=0)
    searchable_chunk_count: int = Field(ge=0)
    pending_review_count: int = Field(ge=0)
