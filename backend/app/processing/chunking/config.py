"""Shared configuration for sample preview and future document ingestion."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BUILTIN_SEPARATORS = ["\n\n", "\n", "。", "！", "？", ";", "；"]
Strategy = Literal["auto", "heading", "heuristic", "legacy"]
Language = Literal["zh", "en", "de", "mixed"]


class ChunkOverrides(BaseModel):
    """Use exclude_unset=True: omission inherits; falsy values are real overrides."""
    model_config = ConfigDict(extra="forbid", strict=True)

    strategy: Strategy = "auto"
    parent_child_enabled: bool = True
    parent_size: int = Field(default=4096, ge=128, le=12000)
    child_size: int = Field(default=384, ge=64, le=4000)
    chunk_size: int = Field(default=512, ge=64, le=4000)
    chunk_overlap: int = Field(default=80, ge=0, le=11999)
    token_limit: int = Field(default=0, ge=0, le=131072)
    languages: list[Language] = Field(default_factory=list, max_length=4)
    separators: list[str] = Field(default_factory=lambda: list(BUILTIN_SEPARATORS), max_length=32)

    @field_validator("separators")
    @classmethod
    def literal_separators(cls, value: list[str]) -> list[str]:
        if any(not item or len(item) > 64 or "\x00" in item for item in value):
            raise ValueError("Each separator must contain 1 to 64 codepoints without NUL")
        if len(value) != len(set(value)):
            raise ValueError("Separators must be unique and ordered")
        return value

    @field_validator("languages")
    @classmethod
    def unique_languages(cls, value: list[Language]) -> list[Language]:
        if len(value) != len(set(value)):
            raise ValueError("Language hints must be unique")
        return value


class ChunkConfig(ChunkOverrides):
    strategy: Strategy
    parent_child_enabled: bool
    parent_size: int = Field(ge=128, le=12000)
    child_size: int = Field(ge=64, le=4000)
    chunk_size: int = Field(ge=64, le=4000)
    chunk_overlap: int = Field(ge=0, le=11999)
    token_limit: int = Field(ge=0, le=131072)
    languages: list[Language] = Field(max_length=4)
    separators: list[str] = Field(max_length=32)

    @model_validator(mode="after")
    def valid_relationships(self):
        size = self.parent_size if self.parent_child_enabled else self.chunk_size
        if self.chunk_overlap >= size:
            raise ValueError("chunk_overlap must be less than the active target size")
        if self.parent_child_enabled and self.child_size > self.parent_size:
            raise ValueError("child_size must not exceed parent_size")
        return self


def resolve_config(overrides: ChunkOverrides | dict) -> ChunkConfig:
    sparse = overrides.model_dump(exclude_unset=True) if isinstance(overrides, ChunkOverrides) else overrides
    values = ChunkOverrides().model_dump() | sparse
    if not values["separators"]:
        values["separators"] = list(BUILTIN_SEPARATORS)
    return ChunkConfig.model_validate(values)
