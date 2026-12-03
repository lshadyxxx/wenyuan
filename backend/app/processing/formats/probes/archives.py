"""F4 inspection inside the existing killable validation subprocess."""
from pathlib import Path

from app.processing.engines import ParserInput
from app.processing.engines.builtin.archives import parse_bounded
from app.processing.engines.builtin.archives.safety import ArchiveInvalid, Bounds
from ._checks import ProbeRejected
from ._validation import validate_non_pdf


def inspect(path, limits, format):
    bounds = Bounds.probe(limits)
    if Path(path).stat().st_size > bounds.input_bytes:
        raise ProbeRejected('archive_limits_exceeded')
    with open(path, 'rb') as stream:
        data = stream.read(bounds.input_bytes + 1)
    try:
        parse_bounded(ParserInput(data, 'probe.' + format, format, None), bounds)
    except ArchiveInvalid as error:
        raise ProbeRejected(error.code) from None
    except (ValueError, TypeError, RecursionError):
        raise ProbeRejected() from None


def validate_epub(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'epub')


def validate_mhtml(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'mhtml')


def validate_xmind(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'xmind')
