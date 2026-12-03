"""Required OCR for independently uploaded PNG/JPG documents."""
from ..image_ocr import parse_image

FORMAT_HANDLERS = {'png': parse_image, 'jpg': parse_image}
# No verified formats: a real configured vision-model smoke test is required.
VERIFIED_FORMATS = ()
