"""Strict, bounded text decoding with explicit provenance; never Latin-1."""
import codecs
import unicodedata

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParseDiagnostic

BOMS = (
    (codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
    (codecs.BOM_UTF8, 'utf-8-sig'),
    (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16'),
)
CANDIDATES = ('utf-8', 'gb18030', 'big5')


def readable(text):
    return all((unicodedata.category(char) not in {'Cc', 'Cs', 'Co', 'Cn'}
                or char in '\t\r\n\f') and char != '\ufffd' for char in text)


def decode(content, settings):
    if not content or len(content) > settings.parser_max_zip_bytes:
        raise ParserError('archive_budget_exceeded', '原文为空或超过本地解析大小限制')
    declared = next((encoding for bom, encoding in BOMS if content.startswith(bom)), None)
    for encoding in (declared,) if declared else CANDIDATES:
        try:
            text = content.decode(encoding, errors='strict')
        except UnicodeError:
            continue
        if not readable(text):
            continue
        if not text.strip() or len(text) > settings.parser_max_text_codepoints:
            raise ParserError('invalid_markdown', '解析正文为空或超过处理上限')
        source = 'bom' if declared else ('default' if encoding == 'utf-8' else 'candidate')
        details = {'encoding': encoding, 'source': source}
        diagnostics = [ParseDiagnostic(code='encoding_selected', severity='info',
            message='采用文本编码：' + encoding, details=details)]
        if source == 'candidate':
            diagnostics.append(ParseDiagnostic(code='encoding_fallback', severity='warning',
                message='无编码声明，按候选编码解码；请核对正文编码。', details=details))
        return text, diagnostics
    raise ParserError('invalid_markdown', '无法按 BOM 或明确候选可靠解码原文')
