"""Structured text inspection runs only inside the existing killable probe child."""
from pathlib import Path
from types import SimpleNamespace

from app.core.parsing_errors import ParserError
from app.processing.engines.lightweight.decoding import decode
from app.processing.engines.lightweight.structured.safety import (
    Bounds, InvalidStructure, StructureLimit, check_structure)
from ._checks import ProbeRejected
from ._text import inspect_text
from ._validation import validate_non_pdf


def inspect(path, limits, format):
    limit = limits['max_expanded_bytes']
    if Path(path).stat().st_size > limit:
        raise ProbeRejected('archive_limits_exceeded')
    inspect_text(path, limits)  # Includes binary signatures and strict readability.
    with open(path, 'rb') as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise ProbeRejected('archive_limits_exceeded')
    try:
        text, _ = decode(content, SimpleNamespace(
            parser_max_zip_bytes=limit, parser_max_text_codepoints=limit))
        check_structure(text, format, Bounds(expanded_chars=limit))
    except StructureLimit:
        raise ProbeRejected('archive_limits_exceeded') from None
    except (ParserError, InvalidStructure):
        raise ProbeRejected() from None


def validate_xml(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'xml')


def validate_yaml(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'yaml')


def validate_log(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'log')
