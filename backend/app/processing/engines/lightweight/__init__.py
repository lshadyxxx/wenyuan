"""Local text handlers are verified separately from vision-dependent images."""
from .. import LocalParserEngine
from ..image_ocr import VisionClient, vision_availability
from app.processing.formats.registry import register_verified
from .handlers import parse_csv, parse_json, parse_markdown, parse_text
from .image import FORMAT_HANDLERS as IMAGE_HANDLERS
from .structured import FORMAT_HANDLERS as STRUCTURED_HANDLERS, availability as structured_availability

FORMAT_HANDLERS = {
    'txt': parse_text, 'markdown': parse_markdown, 'csv': parse_csv, 'json': parse_json,
    **IMAGE_HANDLERS,
    **STRUCTURED_HANDLERS,
}


class LightweightEngine(LocalParserEngine):
    name = 'lightweight'
    handlers = FORMAT_HANDLERS

    def __init__(self, settings, *, vision_client: VisionClient | None = None):
        super().__init__(settings)
        self.vision_client = vision_client

    def parse(self, source):
        if source.format in IMAGE_HANDLERS:
            return self.handlers[source.format](source, self.settings, client=self.vision_client)
        return super().parse(source)

    def check_available(self):
        if any(format not in IMAGE_HANDLERS for format in self.handlers):
            return super().check_available()
        return vision_availability(self.settings)


# Real PNG/JPG fixture smoke passed on 2026-10-27.
register_verified('lightweight', FORMAT_HANDLERS, availability={
    format: vision_availability if format in IMAGE_HANDLERS else
            structured_availability if format in STRUCTURED_HANDLERS else
            (lambda settings: LightweightEngine(settings).check_available())
    for format in FORMAT_HANDLERS
})
