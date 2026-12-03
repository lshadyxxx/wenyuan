"""Local format handlers; each ticket owns its verification evidence."""
from importlib.util import find_spec

from app.processing.formats.registry import register_verified
from .. import LocalParserEngine
from ..image_ocr import VisionClient, vision_availability
from .docx import parse as parse_docx
from .html import parse as parse_html
from .markdown import parse as parse_markdown
from .image import FORMAT_HANDLERS as IMAGE_HANDLERS
from .extended_images import FORMAT_HANDLERS as EXTENDED_IMAGE_HANDLERS, availability as extended_image_availability
from .pdf import parse as parse_pdf, availability as pdf_availability
from .xlsx import parse as parse_xlsx
from .archives import FORMAT_HANDLERS as ARCHIVE_HANDLERS, availability as archive_availability
from .extended_office import FORMAT_HANDLERS as OFFICE_HANDLERS, availability as office_availability

FORMAT_HANDLERS = {
    'pdf': parse_pdf,
    'xlsx': parse_xlsx,
    'docx': parse_docx,
    'html': parse_html,
    'markdown': parse_markdown,
    **IMAGE_HANDLERS,
    **EXTENDED_IMAGE_HANDLERS,
    **ARCHIVE_HANDLERS,
    **OFFICE_HANDLERS,
}


def availability(settings):
    if find_spec('bs4') is None:
        return '内置解析缺少 beautifulsoup4，请按 pyproject.toml 安装服务端依赖'
    if find_spec('openpyxl') is None:
        return '内置 XLSX 解析缺少 openpyxl，请按 pyproject.toml 安装服务端依赖'
    return None


class BuiltinEngine(LocalParserEngine):
    name = 'builtin'
    adapter_version = 'builtin-v2'
    handlers = FORMAT_HANDLERS

    def __init__(self, settings, *, vision_client: VisionClient | None = None):
        super().__init__(settings)
        self.vision_client = vision_client

    def parse(self, source):
        if source.format in IMAGE_HANDLERS or source.format in EXTENDED_IMAGE_HANDLERS or source.format == 'pdf':
            return self.handlers[source.format](source, self.settings, client=self.vision_client)
        return super().parse(source)

    def check_available(self):
        return availability(self.settings) or super().check_available()


# Real PNG/JPG and mixed native/scanned PDF smoke passed on 2026-10-27.
# Keep required vision/rendering checks local to the formats that need them.
register_verified('builtin', FORMAT_HANDLERS, availability={
    format: ((lambda settings, fmt=format: office_availability(fmt, settings)) if format in OFFICE_HANDLERS else
             extended_image_availability if format in EXTENDED_IMAGE_HANDLERS else
             archive_availability if format in ARCHIVE_HANDLERS else
             vision_availability if format in IMAGE_HANDLERS else
             (lambda settings: pdf_availability(settings) or vision_availability(settings))
             if format == 'pdf' else availability)
    for format in FORMAT_HANDLERS
})
