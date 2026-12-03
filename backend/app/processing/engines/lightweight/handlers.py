"""Local TXT/Markdown/CSV/JSON extraction, independent of storage and the DB."""
import base64
import binascii
import csv
from decimal import Decimal
from html import escape
from io import StringIO
import json
import re

from app.core.parsing_errors import ParserError
from app.processing.formats.registry import BY_FORMAT
from app.processing.normalization.output import ParsedOutput, ParseSegment, SourceUnit
from app.processing.normalization.pipeline import image_targets
from app.processing.normalization.result import image_is_readable
from app.processing.normalization.source import visible
from .decoding import decode


def output(source, settings, text, units, segments, diagnostics, resources=None):
    resources = resources or {}
    if not text.strip() or not any(s.status == 'ok' for s in segments):
        raise ParserError('invalid_markdown', '解析结果没有可用正文')
    if len(text) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '解析正文超过处理上限')
    if (len(resources) > settings.parser_max_archive_files
            or sum(map(len, resources.values())) > settings.parser_max_expanded_bytes):
        raise ParserError('archive_budget_exceeded', '嵌入资源超过文件数或大小限制')
    definition = BY_FORMAT[source.format]
    return ParsedOutput(markdown=text, units=units, segments=segments, resources=resources,
        diagnostics=diagnostics, raw_artifact={'data': source.content,
        'extension': definition.extensions[0][1:], 'media_type': definition.media_type})


LINE_BREAK = re.compile(r'\r\n|\r|\n')


def lines(text):
    # Only physical CR/LF boundaries count as source lines.
    return LINE_BREAK.split(text)


def parse_text(source, settings):
    text, diagnostics = decode(source.content, settings)
    units, segments = [], []
    for number, line in enumerate(lines(text), 1):
        locator = {'kind': 'line', 'line_start': number, 'line_end': number}
        if line.strip():
            units.append(SourceUnit(text=line, locator=locator))
        segments.append(ParseSegment(locator=locator, status='ok' if line.strip() else 'empty'))
    return output(source, settings, text, units, segments, diagnostics)


DATA_IMAGE = re.compile(r'data:image/(png|jpe?g|webp|gif|bmp|tiff);base64,([A-Za-z0-9+/=]+)', re.I)


def parse_markdown(source, settings):
    text, diagnostics = decode(source.content, settings)
    resources, replacements, failures = {}, [], set()
    resource_bytes = 0
    for start, end, _, target in image_targets(text):
        if not target.lower().startswith('data:'):
            continue
        first = len(LINE_BREAK.findall(text[:start])) + 1
        last = first + len(LINE_BREAK.findall(text[start:end]))
        image = DATA_IMAGE.fullmatch(target)
        try:
            if image is None:
                raise ValueError('unsupported embedded image')
            data = base64.b64decode(image[2], validate=True)
            if not image_is_readable(data):
                raise ValueError('invalid embedded image')
        except (ValueError, binascii.Error):
            failures.update(range(first, last + 1))
            continue
        extension = image[1].lower().replace('jpeg', 'jpg')
        name = f'images/embedded-{len(resources) + 1}.{extension}'
        resources[name] = data
        resource_bytes += len(data)
        if (len(resources) > settings.parser_max_archive_files
                or resource_bytes > settings.parser_max_expanded_bytes):
            raise ParserError('archive_budget_exceeded', '嵌入图片超过文件数或大小限制')
        # Replace only the URI, retaining alt/title, HTML attributes and line breaks.
        span = text[start:end]
        replacements.append((start, end, span.replace(target, name, 1)))
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    units, segments = [], []
    for number, line in enumerate(lines(text), 1):
        locator = {'kind': 'line', 'line_start': number, 'line_end': number}
        if line.strip():
            units.append(SourceUnit(text=visible(line)[0], locator=locator))
        if number in failures:
            segments.append(ParseSegment(locator=locator, status='failed', error_code='invalid_embedded_image'))
        else:
            segments.append(ParseSegment(locator=locator, status='ok' if line.strip() else 'empty'))
    return output(source, settings, text, units, segments, diagnostics, resources)


def csv_dialect(text):
    # Sniffer can reject an otherwise recoverable file with one damaged row.
    # Probe the whole sample, then the first nonblank record, respecting quotes.
    sample = text[:65536]
    first = next((line for line in sample.splitlines() if line.strip()), '')
    for candidate in (sample, first):
        try:
            return csv.Sniffer().sniff(candidate, delimiters=',;\t|')
        except csv.Error:
            pass
    return csv.excel  # A valid single-column CSV needs no delimiter.


def parse_csv(source, settings):
    text, diagnostics = decode(source.content, settings)
    dialect = csv_dialect(text)
    reader = csv.reader(StringIO(text, newline=''), delimiter=dialect.delimiter,
        quotechar=dialect.quotechar, skipinitialspace=dialect.skipinitialspace,
        doublequote=True, strict=True)
    rows, units, segments = [], [], []
    width = None
    while True:
        row_number = reader.line_num + 1
        locator = {'kind': 'sheet_row', 'sheet': '', 'row': row_number}
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error:
            segments.append(ParseSegment(locator=locator, status='failed', error_code='invalid_csv_row'))
            if reader.line_num < row_number:
                break  # No forward progress: never loop forever on a bad reader.
            continue
        if not row or not any(cell.strip() for cell in row):
            segments.append(ParseSegment(locator=locator, status='empty'))
            continue
        if width is None:
            width = len(row)
        if len(row) != width:
            segments.append(ParseSegment(locator=locator, status='failed', error_code='csv_column_count'))
            continue
        # HTML escapes literal data (including pipes/markup) without coercing 0/empty.
        cells = [escape(cell, quote=False).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>')
                 for cell in row]
        rendered = '<tr>' + ''.join('<td>' + cell + '</td>' for cell in cells) + '</tr>'
        rows.append(rendered)
        units.append(SourceUnit(text=visible(rendered)[0], locator=locator))
        segments.append(ParseSegment(locator=locator, status='ok'))
    markdown = '<table>\n' + '\n'.join(rows) + '\n</table>' if rows else ''
    return output(source, settings, markdown, units, segments, diagnostics)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key has an ambiguous source path')
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError('Non-finite JSON number')


def parse_json(source, settings):
    text, diagnostics = decode(source.content, settings)
    try:
        value = json.loads(text, parse_float=Decimal, parse_constant=reject_constant,
            object_pairs_hook=unique_object)
        rendered, units, segments = [], [], []
        def visit(item, path):
            if isinstance(item, dict) and item:
                for key, child in item.items():
                    key.encode('utf-8', errors='strict')
                    suffix = '.' + key if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) else '[' + json.dumps(key, ensure_ascii=False) + ']'
                    visit(child, path + suffix)
            elif isinstance(item, list) and item:
                for index, child in enumerate(item):
                    visit(child, f'{path}[{index}]')
            else:
                body = str(item) if isinstance(item, Decimal) else json.dumps(item, ensure_ascii=False, allow_nan=False)
                body.encode('utf-8', errors='strict')
                line = path + ': ' + body
                locator = {'kind': 'json_path', 'path': path}
                rendered.append(line)
                units.append(SourceUnit(text=line, locator=locator))
                segments.append(ParseSegment(locator=locator, status='ok'))
        visit(value, '$')
    except (ValueError, UnicodeError, RecursionError):
        raise ParserError('invalid_layout', 'JSON 结构无效，无法生成可靠的 JSON 路径') from None
    return output(source, settings, '\n\n'.join(rendered), units, segments, diagnostics)
