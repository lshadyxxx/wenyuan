"""Bound the multipart body even for chunked transfers before disk spooling can grow unbounded."""
from uuid import uuid4
from starlette.responses import JSONResponse
from starlette.formparsers import MultiPartException


class UploadBodyLimit:
    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or not scope["path"].endswith("/uploads"):
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = 0
        if declared > self.max_bytes:
            request_id = str(uuid4())
            response = JSONResponse({"code": "batch_too_large", "message": "上传请求超过服务端总大小限制",
                                     "request_id": request_id, "details": {}}, status_code=413, headers={"X-Request-ID": request_id})
            return await response(scope, receive, send)
        received = 0
        async def bounded_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                scope.setdefault("state", {})["upload_limit_exceeded"] = True
                raise MultiPartException("Upload body exceeds the configured limit")
            return message
        return await self.app(scope, bounded_receive, send)


async def add_request_id(request, call_next):
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    if request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response
