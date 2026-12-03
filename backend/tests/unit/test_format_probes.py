from io import BytesIO
from pathlib import Path
import subprocess

import pytest
from pypdf import PdfWriter

from app.core.errors import ApiError
from app.processing.formats.probes import validate_file
from app.processing.formats.probes import pdf


def test_pdf_probe_dispatch_preserves_stream_and_isolates_subprocess(monkeypatch):
    observed = {}
    def run(args, **options):
        observed.update(args=args, options=options, path=Path(args[-1]))
        assert observed["path"].exists()
        return subprocess.CompletedProcess(args, 0, b'{"pages": 2}')
    monkeypatch.setattr(pdf.subprocess, "run", run)
    monkeypatch.setenv("MINERU_API_KEY", "must-not-reach-probe")
    stream = BytesIO(b"%PDF-probe")
    result = validate_file(stream, "原文.PDF", 1024, 1.5)
    assert result.pages == 2 and result.format == "pdf" and result.media_type == "application/pdf"
    assert stream.tell() == 0 and not observed["path"].exists()
    assert observed["args"][2] == "app.processing.formats.probes._pdf"
    assert Path(observed["options"]["cwd"]) == Path(pdf.__file__).resolve().parents[4]
    assert "MINERU_API_KEY" not in observed["options"]["env"]


def test_pdf_probe_timeout_cleans_temporary_copy_and_rewinds(monkeypatch):
    paths = []
    def run(args, **options):
        paths.append(Path(args[-1]))
        raise subprocess.TimeoutExpired(args, options["timeout"])
    monkeypatch.setattr(pdf.subprocess, "run", run)
    stream = BytesIO(b"%PDF-probe")
    with pytest.raises(ApiError) as error:
        validate_file(stream, "a.pdf", 1024, 0.1)
    assert error.value.code == "pdf_validation_timeout"
    assert stream.tell() == 0 and all(not path.exists() for path in paths)


@pytest.mark.parametrize("encrypted, empty", [(True, False), (False, True)])
def test_moved_pdf_probe_still_rejects_encryption_and_no_pages(encrypted, empty):
    writer = PdfWriter()
    if not empty:
        writer.add_blank_page(width=72, height=72)
    if encrypted:
        writer.encrypt("password")
    stream = BytesIO()
    writer.write(stream)
    with pytest.raises(ApiError) as error:
        validate_file(stream, "a.pdf", 4096, 10)
    assert error.value.code == "invalid_pdf"
    assert stream.tell() == 0
