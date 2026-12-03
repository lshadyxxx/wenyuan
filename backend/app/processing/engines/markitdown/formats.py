"""MarkItDown non-default routes with source-native structural locators."""
import codecs
import csv
from copy import deepcopy
from io import BytesIO, StringIO
import re

from app.core.parsing_errors import ParserError
from .common import OutputBuilder, archive_files, convert, package, xml, xml_bytes

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def parse_docx(source, settings):
    files = archive_files(source.content, settings)
    try:
        root = xml(files['word/document.xml'])
        body = root.find(W + 'body')
        blocks = [node for node in body if node.tag in {W + 'p', W + 'tbl'}]
        if not blocks:
            raise ValueError('no blocks')
    except Exception as exc:
        raise ParserError('invalid_layout', '无法验证 DOCX 结构') from exc
    result = OutputBuilder('docx', settings)
    for index, node in enumerate(blocks):
        locator = {'kind': 'block', 'block_index': index,
                   'block_kind': 'table' if node.tag == W + 'tbl' else 'paragraph'}
        try:
            selected = deepcopy(root)
            target = selected.find(W + 'body')
            for child in list(target):
                if child.tag != W + 'sectPr':
                    target.remove(child)
            target.insert(0, deepcopy(node))
            data = package(files, {'word/document.xml': xml_bytes(selected)})
            result.add(convert(data, 'docx'), locator)
        except ParserError:
            raise
        except Exception:
            result.failed(locator)
    return result.finish()


def parse_pdf(source, settings):
    from pypdf import PdfReader, PdfWriter
    try:
        reader = PdfReader(BytesIO(source.content), strict=True)
        if reader.is_encrypted or not reader.pages:
            raise ValueError('encrypted or empty PDF')
        if source.page_count is not None and len(reader.pages) != source.page_count:
            raise ValueError('page count changed')
    except Exception as exc:
        raise ParserError('invalid_layout', '无法验证 PDF 结构') from exc
    result = OutputBuilder('pdf', settings)
    for index, page in enumerate(reader.pages, 1):
        locator = {'kind': 'page', 'page': index}
        try:
            writer = PdfWriter()
            writer.add_page(page)
            stream = BytesIO()
            writer.write(stream)
            text = convert(stream.getvalue(), 'pdf')
            if not text and list(page.images):
                result.failed(locator)
            else:
                result.add(text, locator)
        except ParserError:
            raise
        except Exception:
            result.failed(locator)
    return result.finish(reported_pages=len(reader.pages))


def decode_text(source, result):
    boms = ((codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
            (codecs.BOM_UTF8, 'utf-8-sig'), (codecs.BOM_UTF16_LE, 'utf-16'),
            (codecs.BOM_UTF16_BE, 'utf-16'))
    bom = next((name for prefix, name in boms if source.content.startswith(prefix)), None)
    explicit = source.options.get('encoding')
    candidates = (bom or explicit,) if bom or explicit else ('utf-8', 'gb18030', 'big5')
    for encoding in candidates:
        try:
            text = source.content.decode(encoding, errors='strict')
            if any(ord(char) < 32 and char not in '\n\r\t' for char in text):
                continue
        except (UnicodeError, LookupError):
            continue
        fallback = not (bom or explicit) and encoding != 'utf-8'
        result.diagnostics.append({'code': 'encoding_fallback' if fallback else 'encoding_selected',
            'message': f'采用编码 {encoding}' + ('，请核对或改选编码' if fallback else ''),
            'severity': 'warning' if fallback else 'info',
            'details': {'encoding': encoding, 'source': 'bom' if bom else 'override' if explicit else 'fallback' if fallback else 'default'}})
        return text
    raise ParserError('invalid_markdown', '文件无法使用声明或支持的候选编码可靠解码')


def table_units(result, markdown, rows, locators, *, heading=''):
    lines = markdown.splitlines()
    if len(lines) != len(rows) + 1:
        raise ValueError('converter table does not match source rows')
    result.parts.append((heading + '\n\n' + markdown).strip() if heading else markdown)
    for index, (row, locator) in enumerate(zip(rows, locators, strict=True)):
        text = '\n'.join(lines[:2]) if index == 0 else lines[index + 1]
        if index == 0 and heading:
            text = heading + '\n\n' + text
        present = any(str(value).strip() for value in row)
        result.segments.append({'locator': locator, 'status': 'ok' if present else 'empty'})
        if present:
            result.units.append({'text': text, 'locator': locator})


def parse_csv(source, settings):
    result = OutputBuilder('csv', settings)
    text = decode_text(source, result)
    try:
        rows = list(csv.reader(StringIO(text, newline=''), strict=True))
        start, end = 0, len(rows)
        while start < end and not any(value.strip() for value in rows[start]): start += 1
        while end > start and not any(value.strip() for value in rows[end - 1]): end -= 1
        if start == end:
            raise ValueError('empty CSV')
        selected = rows[start:end]
        markdown = convert(text.encode('utf-8'), 'csv', charset='utf-8')
        locators = [{'kind': 'sheet_row', 'sheet': '', 'row': index + 1} for index in range(start, end)]
        table_units(result, markdown, selected, locators)
        result.raw.append({'markdown': markdown})
    except Exception as exc:
        raise ParserError('invalid_markdown', 'CSV 结构或正文不可读取') from exc
    return result.finish()


def parse_markdown(source, settings):
    result = OutputBuilder('markdown', settings)
    text = decode_text(source, result)
    raw = convert(text.encode('utf-8'), 'markdown', charset='utf-8')
    result.parts.append(result.images(raw))
    result.raw.append({'markdown': raw})
    for index, line in enumerate(raw.splitlines(), 1):
        locator = {'kind': 'line', 'line_start': index, 'line_end': index}
        result.segments.append({'locator': locator, 'status': 'ok' if line.strip() else 'empty'})
        if line.strip():
            result.units.append({'text': result.images(line), 'locator': locator})
    if not result.segments:
        result.segments.append({'locator': {'kind': 'line', 'line_start': 1, 'line_end': 1}, 'status': 'empty'})
    return result.finish()


def display_value(cell, cached, result, locator):
    from datetime import date, datetime, time
    value = cell.value
    if cell.data_type == 'f':
        value = cached.value
        if value is None:
            result.diagnostics.append({'code': 'formula_cache_missing', 'message': '公式结果不可用',
                'locator': locator, 'details': {'cell': cell.coordinate}})
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        fmt = cell.number_format.split(';')[0]
        if re.fullmatch(r'0+', fmt) and float(value).is_integer():
            return str(int(value)).zfill(len(fmt))
        if re.fullmatch(r'(?:#,##)?0\.0+', fmt):
            return f'{value:.{len(fmt.rsplit(".", 1)[1])}f}'
    return str(value)


def parse_xlsx(source, settings):
    from openpyxl import Workbook, load_workbook
    archive_files(source.content, settings)
    try:
        formulas = load_workbook(BytesIO(source.content), data_only=False, keep_links=False)
        cached = load_workbook(BytesIO(source.content), data_only=True, keep_links=False)
    except Exception as exc:
        raise ParserError('invalid_layout', '无法验证工作簿结构') from exc
    result = OutputBuilder('xlsx', settings)
    try:
        for sheet in formulas:
            first = {'kind': 'sheet_row', 'sheet': sheet.title, 'row': 1}
            if sheet.max_row * sheet.max_column > settings.parser_max_text_codepoints:
                raise ParserError('archive_budget_exceeded', '工作表区域超过本地解析限制')
            try:
                values, locators = [], []
                hidden_columns = [dim.min for dim in sheet.column_dimensions.values() if dim.hidden]
                for row in sheet.iter_rows():
                    hidden = sheet.sheet_state != 'visible' or bool(sheet.row_dimensions[row[0].row].hidden)
                    locator = {'kind': 'sheet_row', 'sheet': sheet.title, 'row': row[0].row}
                    if hidden: locator['hidden'] = True
                    if hidden or hidden_columns:
                        result.diagnostics.append({'code': 'hidden_region', 'message': '包含隐藏区域',
                            'locator': locator, 'details': {'sheet_hidden': sheet.sheet_state != 'visible',
                                'row_hidden': bool(sheet.row_dimensions[row[0].row].hidden),
                                'hidden_columns': ','.join(map(str, hidden_columns))}})
                    values.append([display_value(cell, cached[sheet.title][cell.coordinate], result, locator) for cell in row])
                    locators.append(locator)
                if not any(any(row) for row in values):
                    result.segments.append({'locator': first, 'status': 'empty'})
                    continue
                # Preserve display values through MarkItDown's pandas inference.
                marker = '\u2060EN4VALUE\u2060'
                while any(marker in value for row in values for value in row): marker += '\u2060'
                normalized = Workbook()
                target = normalized.active
                target.title = sheet.title
                for row in values: target.append([marker + value for value in row])
                stream = BytesIO()
                normalized.save(stream)
                normalized.close()
                raw = convert(stream.getvalue(), 'xlsx')
                markdown = raw.replace(marker, '')
                heading, table = markdown.split('\n', 1)
                if any(locator.get('hidden') for locator in locators) or hidden_columns:
                    heading += '（包含隐藏区域）'
                table_units(result, table.strip(), values, locators, heading=heading)
                result.raw.append({'sheet': sheet.title, 'markdown': raw})
            except ParserError:
                raise
            except Exception:
                result.failed(first)
    finally:
        formulas.close()
        cached.close()
    return result.finish()
