"""Knowledge-base defaults; parsing options never become chunking parameters."""
from pydantic import Field, field_validator

from app.processing.chunking.config import ChunkOverrides
from app.processing.formats import BY_FORMAT, Engine, Format


class ProcessingDefaults(ChunkOverrides):
    """Sparse replacement: omitted fields restore their system defaults."""

    parser_overrides: dict[Format, Engine] = Field(default_factory=dict)
    xlsx_first_row_as_header: bool = False

    @field_validator("parser_overrides")
    @classmethod
    def declared_combinations(cls, value: dict[Format, Engine]) -> dict[Format, Engine]:
        # Availability is checked at upload time, not while saving preferences.
        if any(engine not in BY_FORMAT[format].engines for format, engine in value.items()):
            raise ValueError("Only declared format/engine combinations may be saved")
        return value

    def chunk_overrides(self) -> ChunkOverrides:
        return ChunkOverrides.model_validate(self.model_dump(
            include=set(ChunkOverrides.model_fields), exclude_unset=True,
        ))
