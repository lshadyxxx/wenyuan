"""Shared chunk read model for preview, editing and review results."""
import hashlib
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.processing.normalization.output import ParseSegment

from app.processing.normalization.source import SourceLocator, source_locator


class SourceLocation(BaseModel):
    start: int
    end: int
    page: int | None = None
    locator: SourceLocator
    mapping: str
    source_id: str | None = None
    partial: bool = False
    bbox: list[float] | None = None

    @model_validator(mode='before')
    @classmethod
    def read_locator(cls, value):
        if isinstance(value, dict):
            locator = source_locator(value)
            value = {**value, 'locator': locator}
            if locator.kind == 'page':
                value['page'] = locator.page
            if hasattr(locator, 'bbox'):
                value['bbox'] = locator.bbox
        return value


class DraftChunkResponse(BaseModel):
    id: UUID
    parent_id: UUID | None
    kind: Literal['parent','child']
    seq: int
    revision_id: UUID
    revision: int
    content: str
    context_header: str
    source_start: int
    source_end: int
    source_locations: list[SourceLocation]
    warnings: list[str]
    enabled: bool = True
    edit_version: int = 1
    toggle_version: int = 1
    confirmation_version: int = 0
    confirmed_revision_id: UUID | None = None
    active_revision_id: UUID | None = None
    body_hash: str = ''
    precise_location: bool = True
    searchable: bool = False
    index_status: str = 'unconfirmed'
    missing_segments: list[ParseSegment] = Field(default_factory=list)


def draft_chunk(row, searchable=False, index_status=None):
    chunk,revision = row
    return DraftChunkResponse(id=chunk.id,parent_id=chunk.parent_id,kind=chunk.kind,seq=chunk.seq,
        revision_id=revision.id,revision=revision.revision,content=revision.content,context_header=revision.context_header,
        source_start=revision.source_start,source_end=revision.source_end,source_locations=revision.source_locations,warnings=revision.warnings,enabled=chunk.enabled,
        edit_version=chunk.edit_version,toggle_version=chunk.toggle_version,confirmation_version=chunk.confirmation_version,
        confirmed_revision_id=chunk.confirmed_revision_id,active_revision_id=chunk.active_revision_id,
        body_hash=hashlib.sha256(revision.content.encode()).hexdigest(),precise_location=revision.revision == 1,searchable=searchable,index_status=index_status or ('awaiting_configuration' if chunk.confirmed_revision_id else 'unconfirmed'))
