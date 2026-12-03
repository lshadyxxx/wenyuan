"""TXT upload probe, using the PF-2 dispatch signature."""
from ._validation import validate_non_pdf


def validate_txt(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, "txt")


def inspect(path, limits):
    from ._text import inspect_text
    inspect_text(path, limits, html=False)
