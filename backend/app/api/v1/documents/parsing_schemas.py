from pydantic import BaseModel


from pydantic import ConfigDict, Field
from app.processing.chunking.config import ChunkOverrides

class ProcessingPreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    chunking: ChunkOverrides = Field(default_factory=ChunkOverrides)

class RebuildRequest(ProcessingPreviewRequest):
    preview_token: str = Field(min_length=64,max_length=64)
