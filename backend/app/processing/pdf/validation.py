"""Validate PDF structure in a killable process; uploads are never read into one bytes value."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import BinaryIO

from app.core.errors import ApiError


@dataclass
class ValidatedPdf:
    filename: str
    size: int
    sha256: str
    pages: int


def validate_pdf(stream: BinaryIO, filename: str | None, max_bytes: int, timeout: float) -> ValidatedPdf:
    name = (filename or "").strip()
    if (not name or len(name) > 255 or any(ord(char) < 32 for char in name)
            or any(char in name for char in ("/", chr(92))) or not name.lower().endswith(".pdf")):
        raise ApiError(422, "invalid_pdf_filename", "请选择文件名不超过 255 字符的 PDF，不允许路径或控制字符")
    digest, size = hashlib.sha256(), 0
    # The named temporary copy is deleted on all normal error paths, including timeout.
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temporary:
            path = temporary.name
            stream.seek(0)
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ApiError(413, "file_too_large", "单个 PDF 超过服务端大小限制", {"filename": name, "max_bytes": max_bytes})
                digest.update(chunk)
                temporary.write(chunk)
        if size == 0:
            raise ApiError(422, "invalid_pdf", "不能上传空文件", {"filename": name})
        try:
            result = subprocess.run([sys.executable, "-m", "app.processing.pdf.probe", path],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False,
                                    cwd=str(Path(__file__).resolve().parents[3]),
                                    env={key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "LC_ALL"}})
        except subprocess.TimeoutExpired:
            raise ApiError(422, "pdf_validation_timeout", "PDF 结构校验超时，请检查文件或拆分后重试", {"filename": name}) from None
        if result.returncode != 0:
            raise ApiError(422, "invalid_pdf", "PDF 损坏、加密或缺少可读取页面，请使用有效的未加密 PDF", {"filename": name})
        pages = json.loads(result.stdout)["pages"]
        return ValidatedPdf(name, size, digest.hexdigest(), pages)
    finally:
        stream.seek(0)
        if path:
            os.unlink(path)
