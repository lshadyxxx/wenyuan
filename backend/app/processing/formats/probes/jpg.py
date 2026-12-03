"""JPG upload probe, using the PF-2 dispatch signature."""
from ._validation import validate_non_pdf


def validate_jpg(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, "jpg")


def inspect(path, limits):
    from ._images import inspect_image
    inspect_image(path, limits, "JPEG")
