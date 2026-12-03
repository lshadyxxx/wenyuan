"""Validate effective chunk settings independently of HTTP routing."""

from pydantic import ValidationError

from app.processing.chunking.config import ChunkConfig, ChunkOverrides, resolve_config
from app.core.errors import ApiError


def validated_config(overrides: ChunkOverrides) -> ChunkConfig:
    try:
        return resolve_config(overrides)
    except ValidationError as exc:
        raise ApiError(
            422,
            "invalid_chunk_config",
            "分块参数不兼容：重叠须小于当前目标大小，子目标不可大于父目标",
            {"fields": [list(error["loc"]) for error in exc.errors()]},
        ) from None
