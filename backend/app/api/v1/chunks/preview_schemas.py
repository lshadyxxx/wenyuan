from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.processing.chunking.config import ChunkConfig, ChunkOverrides


class ConfigCapabilities(BaseModel):
    system_defaults: ChunkConfig
    preview_max_codepoints: int
    preview_timeout_seconds: float


    # Complete replacement of sparse overrides: absent keys restore system defaults.


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=1048576)
    overrides: ChunkOverrides = Field(default_factory=ChunkOverrides)

    @model_validator(mode="after")
    def meaningful_text(self):
        if not self.text.strip() or any(0xD800 <= ord(char) <= 0xDFFF for char in self.text):
            raise ValueError("Sample must contain valid nonblank Unicode text")
        return self


class PreviewChunk(BaseModel):
    seq: int
    start: int
    end: int
    content: str
    context_header: str
    parent_index: int | None


class TierRejection(BaseModel):
    strategy: str
    reason: str


class StrategyDiagnostic(BaseModel):
    selected_strategy: str
    tier_chain: list[str]
    rejected: list[TierRejection]


class PreviewDiagnostics(StrategyDiagnostic):
    child_runs: list[StrategyDiagnostic]
    warnings: list[str]
    oversized_chunk_seqs: list[int]
    model_limits_checked: Literal[False]


class PreviewResponse(BaseModel):
    core_version: str
    normalized_codepoints: int
    parents: list[PreviewChunk]
    chunks: list[PreviewChunk]
    diagnostics: PreviewDiagnostics
    effective: ChunkConfig
    config_fingerprint: str
    elapsed_ms: int
