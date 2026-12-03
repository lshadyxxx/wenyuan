import logging
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import ApiError

logger = logging.getLogger(__name__)


class ErrorResponse(BaseModel):
    code: str
    message: str
    request_id: str
    details: dict[str, Any] = Field(...)


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "unavailable")
    return JSONResponse(
        status_code=status_code,
        headers={"X-Request-ID": request_id},
        content={
            "code": code,
            "message": message,
            "request_id": request_id,
            "details": details or {},
        },
    )


async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(request, exc.status_code, exc.code, exc.message, exc.details)


async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    fields = [
        {"location": list(error["loc"]), "code": error["type"]}
        for error in exc.errors()
    ]
    return error_response(
        request,
        422,
        "validation_error",
        "请求参数无效",
        {"fields": fields},
    )


async def handle_http_error(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    if getattr(request.state, "upload_limit_exceeded", False):
        return error_response(request, 413, "batch_too_large", "上传请求超过服务端总大小限制")
    code = "not_found" if exc.status_code == 404 else "http_error"
    message = exc.detail if isinstance(exc.detail, str) else "请求无法处理"
    return error_response(request, exc.status_code, code, message)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "Unhandled API error request_id=%s error_type=%s",
        getattr(request.state, "request_id", "unavailable"),
        type(exc).__name__,
    )
    return error_response(request, 500, "internal_error", "服务内部错误")
