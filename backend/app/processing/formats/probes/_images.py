"""Decode images in the bounded subprocess; never enable truncated loading."""
import warnings

from PIL import Image

from ._checks import ProbeRejected


def inspect_image(path, limits, expected):
    Image.MAX_IMAGE_PIXELS = limits["max_image_pixels"]
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(path) as image:
                if image.format != expected:
                    raise ProbeRejected("file_type_mismatch")
                width, height = image.size
                if width < 1 or height < 1:
                    raise ProbeRejected()
                if width * height > limits["max_image_pixels"]:
                    raise ProbeRejected("image_pixel_limit_exceeded")
                image.verify()
            # verify() alone does not decode JPEG pixel data. Reopen and load it.
            with Image.open(path) as image:
                image.load()
        except (Image.DecompressionBombWarning, Image.DecompressionBombError):
            raise ProbeRejected("image_pixel_limit_exceeded") from None
