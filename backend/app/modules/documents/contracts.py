from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.processing.chunking.config import ChunkOverrides
from app.processing.formats import Engine, Format


class UploadManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: UUID
    parser_overrides: dict[Format, Engine] = Field(default_factory=dict)
    mineru_mode: Literal["vlm", "pipeline"] | None = None
    pdf_force_scanned: bool = Field(default=False, strict=True)
    import_overrides: ChunkOverrides = Field(default_factory=ChunkOverrides)
    allow_duplicates: bool = False
    xlsx_first_row_as_header: StrictBool | None = None


class DocumentParserResponse(BaseModel):
    engine: Engine
    options: dict[str, object]
    sources: dict[str, str]


class TaskResponse(BaseModel):
    id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    filename: str
    format: Format
    status: Literal["queued", "running", "awaiting_parser", "waiting_parser", "waiting_timeout", "needs_attention", "awaiting_review", "failed"]
    stage: str
    received_files: int
    parsed_pages: int | None
    source_page_count: int | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    config_fingerprint: str | None
    mineru_mode: Literal["vlm", "pipeline"] | None
    dispatch_attempts: int
    dispatch_error_code: str | None


class DocumentResponse(BaseModel):
    id: UUID
    knowledge_base_id: UUID
    batch_id: UUID
    filename: str
    size_bytes: int
    sha256: str
    format: Format
    media_type: str
    parser: DocumentParserResponse | None
    page_count: int | None
    source_file_id: UUID
    current_draft_set_id: UUID | None
    created_at: datetime
    task: TaskResponse


class UploadResult(BaseModel):
    batch_id: UUID
    documents: list[DocumentResponse]
