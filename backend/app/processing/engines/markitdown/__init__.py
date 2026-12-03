"""Verified MarkItDown formats, gated by local dependencies."""
from .. import LocalParserEngine
from app.processing.formats.registry import register_verified
from .common import availability
from .formats import parse_csv, parse_docx, parse_markdown, parse_pdf, parse_xlsx
from .pptx import parse_pptx

FORMAT_HANDLERS = {
    'pptx': parse_pptx, 'pdf': parse_pdf, 'docx': parse_docx,
    'xlsx': parse_xlsx, 'csv': parse_csv, 'markdown': parse_markdown,
}


class MarkItDownEngine(LocalParserEngine):
    name = 'markitdown'
    handlers = FORMAT_HANDLERS

    def check_available(self):
        return availability(self.settings)


register_verified('markitdown', FORMAT_HANDLERS, availability=availability)
