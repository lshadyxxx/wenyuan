"""Decode extended images inside the existing killable upload probe."""
import warnings
from struct import error as StructError

from PIL import Image

from ._checks import ProbeRejected
from ._validation import validate_non_pdf

IMAGE_TYPES = {'gif': 'GIF', 'bmp': 'BMP', 'tiff': 'TIFF', 'webp': 'WEBP'}


def decoded_frames(path, limits, format):
    """Yield borrowed, loaded frames; enforce cumulative rather than per-page bounds.

    The caller must finish using a frame before advancing the iterator. No global
    Pillow safety flags are changed, including LOAD_TRUNCATED_IMAGES. Even GIF
    frames excluded from OCR are decoded and charged against the upload budget.
    """
    if format not in IMAGE_TYPES:
        raise ProbeRejected('file_type_mismatch')
    pixels = 0
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        warnings.filterwarnings('error', category=UserWarning, module=r'PIL[.]TiffImagePlugin')
        try:
            with Image.open(path) as image:
                if image.format != IMAGE_TYPES[format]:
                    raise ProbeRejected('file_type_mismatch')
                if format == 'gif':
                    position = image.fp.tell()
                    image.fp.seek(-1, 2)
                    if image.fp.read(1) != b';':
                        raise ProbeRejected()
                    image.fp.seek(position)
                index = 0
                while True:
                    if index >= limits['max_archive_entries']:
                        raise ProbeRejected('archive_limits_exceeded')
                    width, height = image.size
                    if width < 1 or height < 1:
                        raise ProbeRejected()
                    pixels += width * height
                    if pixels > limits['max_image_pixels']:
                        raise ProbeRejected('image_pixel_limit_exceeded')
                    # Budget canonical RGBA decoded memory as well as pixel count.
                    if pixels * 4 > limits['max_expanded_bytes']:
                        raise ProbeRejected('image_pixel_limit_exceeded')
                    image.load()
                    yield index + 1, image
                    index += 1
                    try:
                        image.seek(index)
                    except EOFError:
                        break
        except (Image.DecompressionBombWarning, Image.DecompressionBombError):
            raise ProbeRejected('image_pixel_limit_exceeded') from None
        except (OSError, SyntaxError, ValueError, EOFError, StructError, OverflowError, TypeError, KeyError, IndexError, UserWarning):
            raise ProbeRejected() from None


def inspect(path, limits, format):
    for _number, _image in decoded_frames(path, limits, format):
        pass


def validate_gif(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'gif')


def validate_bmp(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'bmp')


def validate_tiff(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'tiff')


def validate_webp(stream, filename, max_bytes, timeout):
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'webp')
