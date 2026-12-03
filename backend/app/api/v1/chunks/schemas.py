from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')


class RevisionCreate(StrictRequest):
    expected_edit_version: int = Field(ge=1)
    expected_revision_id: UUID
    content: str = Field(max_length=200000)

    @field_validator('content')
    @classmethod
    def valid_unicode(cls, value):
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value) or chr(0) in value:
            raise ValueError('Content must contain valid Unicode without NUL')
        return value


class RevisionCheck(StrictRequest):
    revision_id: UUID
    expected_edit_version: int = Field(ge=1)


class ConfirmRequest(RevisionCheck):
    check_id: UUID
    accepted_warning_codes: list[str] = Field(default_factory=list, max_length=100)
    accept_missing_content: bool = Field(default=False, strict=True)


class EnabledRequest(StrictRequest):
    enabled: bool
    expected_toggle_version: int = Field(ge=1)


class ReviewPreviewRequest(StrictRequest):
    draft_set_id: UUID
    chunk_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=100)


class BatchConfirmItem(ConfirmRequest):
    chunk_id: UUID


class BatchConfirmRequest(StrictRequest):
    draft_set_id: UUID
    items: list[BatchConfirmItem] = Field(min_length=1, max_length=100)

    @field_validator('items')
    @classmethod
    def distinct_chunks(cls, items):
        if len({item.chunk_id for item in items}) != len(items):
            raise ValueError('Each chunk can occur only once')
        return items
