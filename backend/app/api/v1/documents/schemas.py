from uuid import UUID
from pydantic import BaseModel, Field
from app.modules.documents.contracts import DocumentResponse, TaskResponse
from app.processing.formats import Engine, Format


class EngineOption(BaseModel):
    values: list[str]
    default: str


class EngineCapability(BaseModel):
    engine: Engine
    available: bool
    reason: str | None
    options: dict[str, EngineOption] = Field(default_factory=dict)


class FormatCapability(BaseModel):
    format: Format
    extensions: list[str]
    default_engine: Engine
    engines: list[EngineCapability]


class UploadCapabilities(BaseModel):
    formats: list[FormatCapability]
    max_file_bytes: int
    max_batch_bytes: int
    max_files: int
    max_pdf_pages: int
    parsing_available: bool
    message: str


class CheckFile(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(ge=1)


class UploadCheck(BaseModel):
    files: list[CheckFile] = Field(min_length=1, max_length=100)


class DuplicateMatch(BaseModel):
    file_index: int
    filename: str
    reasons: list[str]


class UploadCheckResult(BaseModel):
    duplicates: list[DuplicateMatch]


class DocumentPage(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class TaskPage(BaseModel):
    items: list[TaskResponse]
    total: int
    limit: int
    offset: int

class SourceViewUnit(BaseModel):
    text: str
    locator: dict


class SourceViewResource(BaseModel):
    reference: str
    url: str
    media_type: str
    sha256: str


class SourceView(BaseModel):
    source_file_id: UUID
    source_version: str
    document_id: UUID
    attempt_id: UUID
    generation_id: UUID | None
    format: Format
    current: bool
    units: list[SourceViewUnit]
    segments: list[dict]
    diagnostics: list[dict]
    warnings: list[str]
    manifest: dict | None
    resources: list[SourceViewResource]