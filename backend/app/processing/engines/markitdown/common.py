"""Bounded, stream-only MarkItDown conversion; no plugins or remote inputs."""
import base64
import hashlib
import importlib
import json
import re
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput

CONVERTERS = {
    'pptx': 'PptxConverter', 'docx': 'DocxConverter', 'xlsx': 'XlsxConverter',
    'pdf': 'PdfConverter', 'csv': 'CsvConverter', 'markdown': 'PlainTextConverter',
}


def availability(settings):
    try:
        for name in ('markitdown', 'pptx', 'mammoth', 'lxml', 'openpyxl', 'pandas',
                     'pdfminer', 'pdfplumber', 'defusedxml'):
            importlib.import_module(name)
    except (ImportError, OSError):
        return 'MarkItDown 依赖不可用，请安装项目固定的 markitdown[pptx,docx,xlsx,pdf] 依赖'
    return None


def convert(data, format, *, charset=None):
    # Pin the converter: generic ZIP/text fallback must not turn a broken Office
    # document into a successful extraction. These are MarkItDown's public converters.
    from markitdown import StreamInfo
    from markitdown import converters
    converter = getattr(converters, CONVERTERS[format])()
    extension = '.md' if format == 'markdown' else '.' + format
    text = converter.convert(BytesIO(data), StreamInfo(extension=extension, charset=charset),
                             keep_data_uris=True).markdown
    return text if format == 'markdown' else text.strip()


def archive_files(data, settings):
    from app.processing.normalization.result import safe_name
    if len(data) > settings.parser_max_zip_bytes:
        raise ParserError('archive_budget_exceeded', '原始文件超过本地解析大小限制')
    try:
        archive = ZipFile(BytesIO(data))
    except BadZipFile as exc:
        raise ParserError('invalid_layout', 'Office 压缩包结构无效') from exc
    with archive:
        entries = archive.infolist()
        if (len(entries) > settings.parser_max_archive_files or
                sum(item.file_size for item in entries) > settings.parser_max_expanded_bytes):
            raise ParserError('archive_budget_exceeded', 'Office 文件超出解压限制')
        files = {}
        for item in entries:
            if item.is_dir():
                continue
            name = safe_name(item.filename)
            if name != item.filename or name in files or item.flag_bits & 1:
                raise ParserError('invalid_layout', 'Office 文件结构无效')
            with archive.open(item) as member:
                content = member.read(item.file_size + 1)
            if len(content) != item.file_size:
                raise ParserError('invalid_layout', 'Office 文件不完整')
            files[name] = content
    return files


def package(files, replacements):
    from zipfile import ZIP_DEFLATED
    result = BytesIO()
    with ZipFile(result, 'w', ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, replacements.get(name, data))
    return result.getvalue()


def xml(data):
    from defusedxml.ElementTree import fromstring
    return fromstring(data, forbid_dtd=True)


def xml_bytes(element):
    from xml.etree.ElementTree import tostring
    return tostring(element, encoding='utf-8', xml_declaration=True)


class OutputBuilder:
    def __init__(self, format, settings):
        self.format, self.settings = format, settings
        self.parts, self.units, self.segments = [], [], []
        self.resources, self.diagnostics, self.raw = {}, [], []

    def images(self, text):
        from app.processing.normalization.pipeline import image_targets
        replacements = []
        for start, end, alt, target in image_targets(text):
            if not target.startswith('data:'):
                continue
            match = re.fullmatch(r'data:image/(png|jpeg|jpg|gif|webp|bmp|tiff|svg\+xml);base64,([A-Za-z0-9+/=\s]+)', target)
            if not match:
                raise ValueError('invalid embedded image')
            data = base64.b64decode(match[2], validate=True)
            ext = {'jpeg': 'jpg', 'svg+xml': 'svg'}.get(match[1], match[1])
            name = 'images/' + hashlib.sha256(data).hexdigest() + '.' + ext
            self.resources[name] = data
            if (len(self.resources) > self.settings.parser_max_archive_files or
                    sum(map(len, self.resources.values())) > self.settings.parser_max_expanded_bytes):
                raise ParserError('archive_budget_exceeded', '图片资源超出本地解析限制')
            escaped = alt.replace('[', r'\[').replace(']', r'\]')
            replacements.append((start, end, f'![{escaped}]({name})'))
        for start, end, value in reversed(replacements):
            text = text[:start] + value + text[end:]
        return text

    def add(self, text, locator, *, title='', raw=None):
        self.raw.append({'locator': locator, 'markdown': text if raw is None else raw})
        text = self.images(text).strip()
        if text:
            text = (title + '\n\n' + text).strip() if title else text
            self.parts.append(text)
            self.units.extend({'text': part, 'locator': locator} for part in text.split('\n\n') if part.strip())
        self.segments.append({'locator': locator, 'status': 'ok' if text else 'empty'})

    def failed(self, locator):
        self.segments.append({'locator': locator, 'status': 'failed', 'error_code': 'parser_local_failed'})
        self.raw.append({'locator': locator, 'error_code': 'parser_local_failed'})

    def finish(self, *, reported_pages=None):
        text = '\n\n'.join(self.parts)
        if len(text) > self.settings.parser_max_text_codepoints:
            raise ParserError('invalid_markdown', '解析正文超过处理上限')
        raw = json.dumps({'engine': 'markitdown', 'format': self.format, 'parts': self.raw},
                         ensure_ascii=False).encode('utf-8')
        if len(raw) > self.settings.parser_max_zip_bytes:
            raise ParserError('archive_budget_exceeded', 'MarkItDown 原始产物超过大小限制')
        return ParsedOutput(markdown=text, resources=self.resources, units=self.units,
            segments=self.segments, diagnostics=self.diagnostics, reported_pages=reported_pages,
            raw_artifact={'data': raw, 'extension': 'json', 'media_type': 'application/json'})
