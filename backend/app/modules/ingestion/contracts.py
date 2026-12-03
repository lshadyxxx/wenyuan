from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from app.modules.chunks.views import DraftChunkResponse, SourceLocation
from app.processing.chunking.config import ChunkConfig, ChunkOverrides
from app.modules.documents.contracts import TaskResponse
from app.processing.formats import Engine, Format


class ArtifactResponse(BaseModel):
    id: UUID
    name: str
    kind: str
    media_type: str
    size_bytes: int
    sha256: str



class ParsingResponse(BaseModel):
    id: UUID
    document_id: UUID
    sequence: int
    previous_attempt_id: UUID | None
    step_id: UUID | None
    is_current: bool
    format: Format
    options: dict[str, object]
    parser: str
    phase: str
    config_fingerprint: str
    mineru_mode: Literal['vlm','pipeline'] | None
    remote_batch_id: str | None
    remote_state: str | None
    retry_count: int
    wait_started_at: datetime | None
    wait_deadline: datetime | None
    wait_windows: list[dict[str,str]]
    warnings: list[str]
    page_states: list[dict[str,int | str]]
    created_at: datetime
    updated_at: datetime
    artifacts: list[ArtifactResponse]



class ReselectOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mineru_mode: Literal['vlm', 'pipeline'] | None = None
    pdf_force_scanned: bool = Field(default=False, strict=True)
    xlsx_first_row_as_header: bool = Field(default=False, strict=True)


class ReselectParser(BaseModel):
    model_config = ConfigDict(extra='forbid')
    engine: Engine
    expected_attempt_id: UUID
    options: ReselectOptions = Field(default_factory=ReselectOptions)


class ReprocessParser(ReselectParser):
    expected_config_fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    chunking: ChunkOverrides = Field(default_factory=ChunkOverrides)


class ReprocessConfig(BaseModel):
    attempt_id: UUID
    format: Format
    engine: Engine
    options: dict[str, object]
    chunking: ChunkConfig
    config_fingerprint: str
    can_rebuild: bool
    busy: bool


class DraftPage(BaseModel):
    document_id: UUID
    filename: str
    source_file_id: UUID
    draft_set_id: UUID | None
    generation_id: UUID | None
    is_current: bool
    core_version: str | None
    warnings: list[str]
    items: list[DraftChunkResponse]
    parents: list[DraftChunkResponse]
    total: int
    limit: int
    offset: int



class ProcessingPreview(BaseModel):
    document_id: UUID
    attempt_id: UUID
    input_artifact_id: UUID
    input_sha256: str
    pipeline_version: str
    config_fingerprint: str
    chunking: ChunkConfig
    current_draft_set_id: UUID | None
    current_children: int
    edited_children: int
    confirmed_children: int
    active_children: int
    disabled_children: int
    provider_call_required: Literal[False] = False
    preview_token: str
    warnings: list[str]



class GenerationResourceResponse(BaseModel):
    state: Literal['stored','filtered_icon','unreadable','missing','unsafe_path','external_not_imported','unsupported_image_type']
    reference: str | None = None
    url: str | None
    media_type: str | None
    width: int | None
    height: int | None
    start: int
    end: int | None = None
    source_locations: list[SourceLocation] = Field(default_factory=list)



class GenerationResponse(BaseModel):
    id: UUID
    document_id: UUID
    attempt_id: UUID
    step_id: UUID | None
    status: str
    pipeline_version: str
    input_sha256: str
    config_fingerprint: str
    chunking: dict
    draft_set_id: UUID | None
    is_current: bool
    error_code: str | None
    warnings: list[str]
    resources: list[GenerationResourceResponse]
    diagnostics: dict
    created_at: datetime
    completed_at: datetime | None
