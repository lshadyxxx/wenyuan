from fastapi import APIRouter, Request

from app.processing.chunking.config import resolve_config
from app.modules.chunks.preview import preview
from app.api.v1.chunks.preview_schemas import ConfigCapabilities, PreviewRequest, PreviewResponse
from app.api.exception_handlers import ErrorResponse

router = APIRouter(prefix="/api/v1/chunking", tags=["chunking"])


@router.post(
    "/preview", response_model=PreviewResponse,
    responses={503: {"model": ErrorResponse, "description": "预览并发已满"}},
)
async def preview_chunks(payload: PreviewRequest, request: Request):
    return await preview(payload.text, payload.overrides, request.app.state.settings,
        request.app.state.preview_runner, request.is_disconnected)


@router.get("/defaults", response_model=ConfigCapabilities)
async def get_chunking_capabilities(request: Request):
    settings = request.app.state.settings
    return ConfigCapabilities(
        system_defaults=resolve_config({}),
        preview_max_codepoints=settings.preview_max_codepoints,
        preview_timeout_seconds=settings.preview_timeout_seconds,
    )
