"""Spool and hash uploads; only the killable child inspects their structure."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import BinaryIO

from app.core.errors import ApiError
from ..registry import BY_FORMAT
from ._checks import ERRORS
from .types import ValidatedFile


def validate_non_pdf(stream: BinaryIO, filename: str | None, max_bytes: int, timeout: float, format: str) -> ValidatedFile:
    # Keep the PF-2 four-argument public dispatch contract unchanged. Limits come
    # from the same deployment settings, and are passed explicitly: the child
    # never inherits application secrets or configuration environment variables.
    from app.core.config import Settings
    from . import upload_format
    definition = upload_format(filename)
    name = (filename or "").strip()
    if definition.format != format:
        raise ApiError(422, "file_type_mismatch", ERRORS["file_type_mismatch"], {"filename": name, "format": format})
    settings = Settings()
    limits = {
        "max_expanded_bytes": settings.upload_probe_max_expanded_bytes,
        "max_archive_entries": settings.upload_probe_max_archive_entries,
        "max_image_pixels": settings.upload_probe_max_image_pixels,
    }
    digest, size, path = hashlib.sha256(), 0, None
    details = {"filename": name, "format": format}
    try:
        with tempfile.NamedTemporaryFile(suffix=Path(name).suffix, delete=False) as temporary:
            path = temporary.name
            stream.seek(0)
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ApiError(413, "file_too_large", "单个文件超过服务端大小限制", {**details, "max_bytes": max_bytes})
                digest.update(chunk)
                temporary.write(chunk)
        if not size:
            raise ApiError(422, "invalid_file", "不能上传空文件", details)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "app.processing.formats.probes._runner", format, json.dumps(limits), path],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False,
                cwd=str(Path(__file__).resolve().parents[4]),
                env={key: value for key, value in os.environ.items()
                     if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "LC_ALL"}},
            )
        except subprocess.TimeoutExpired:
            raise ApiError(422, "file_validation_timeout", ERRORS["file_validation_timeout"], details) from None
        try:
            outcome = json.loads(result.stdout)
        except (ValueError, UnicodeError):
            outcome = {}
        if result.returncode != 0 or outcome != {"ok": True}:
            code = outcome.get("error") if isinstance(outcome, dict) else None
            if not isinstance(code, str) or code not in ERRORS:
                code = "invalid_file"
            raise ApiError(422, code, ERRORS[code], details)
        return ValidatedFile(name, size, digest.hexdigest(), None, format, BY_FORMAT[format].media_type)
    finally:
        try:
            stream.seek(0)
        finally:
            if path:
                os.unlink(path)
