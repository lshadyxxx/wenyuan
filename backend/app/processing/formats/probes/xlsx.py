"""XLSX upload probe, using the PF-2 dispatch signature."""
from ._validation import validate_non_pdf


def validate_xlsx(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, "xlsx")


def inspect(path, limits):
    from ._office import inspect_office
    inspect_office(path, limits, "xlsx")
