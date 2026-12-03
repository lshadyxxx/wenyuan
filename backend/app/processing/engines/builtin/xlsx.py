"""Immutable XLSX row extraction with cached formulas and sheet-local failures."""
from datetime import date, datetime, time
from html import escape
from io import BytesIO
import posixpath
import re
from urllib.parse import unquote, urlsplit

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.result import read_archive, safe_name

S = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _xml(data):
    from defusedxml.ElementTree import fromstring
    return fromstring(data, forbid_dtd=True)


def _sheets(files):
    workbook = _xml(files['xl/workbook.xml'])
    relations = _xml(files['xl/_rels/workbook.xml.rels'])
    targets = {}
    for rel in relations:
        if not rel.get('Type', '').endswith('/worksheet'):
            continue
        target = unquote(rel.get('Target', ''))
        if rel.get('TargetMode') == 'External' or urlsplit(target).scheme or urlsplit(target).netloc:
            raise ValueError('external worksheet')
        name = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
        safe_name(name)
        rid = rel.get('Id')
        if not rid or rid in targets:
            raise ValueError('duplicate worksheet relationship')
        targets[rid] = name
    result, names = [], set()
    for sheet in workbook.findall(f'{S}sheets/{S}sheet'):
        title = sheet.get('name')
        if not title or title in names:
            raise ValueError('invalid sheet name')
        names.add(title)
        rid = sheet.get(R + 'id')
        relationship = next((r for r in relations if r.get('Id') == rid), None)
        if relationship is not None and relationship.get('Type', '').endswith('/chartsheet'):
            continue
        result.append((title, targets.get(rid), sheet.get('state', 'visible') != 'visible'))
    if not result:
        raise ValueError('no worksheets')
    return result


def _metadata(data, settings):
    from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
    root = _xml(data)
    if root.tag != S + 'worksheet':
        raise ValueError('invalid worksheet')
    dimension = root.find(S + 'dimension')
    if dimension is not None:
        range_boundaries(dimension.attrib['ref'])
    max_row = max_col = 0
    for cell in root.findall(f'{S}sheetData/{S}row/{S}c'):
        row, col = coordinate_to_tuple(cell.attrib['r'])
        max_row, max_col = max(max_row, row), max(max_col, col)
    merges = []
    for node in root.findall(f'{S}mergeCells/{S}mergeCell'):
        bounds = range_boundaries(node.attrib['ref'])
        left, top, right, bottom = bounds
        if None in bounds or left > right or top > bottom:
            raise ValueError('invalid merged range')
        max_row, max_col = max(max_row, bottom), max(max_col, right)
        merges.append(bounds)
    if max_row * max_col > settings.parser_max_text_codepoints:
        raise ParserError('archive_budget_exceeded', '工作表区域超过本地解析限制')
    hidden_rows = {int(n.attrib['r']) for n in root.findall(f'{S}sheetData/{S}row') if n.get('hidden') in {'1', 'true'}}
    hidden_columns = set()
    for node in root.findall(f'{S}cols/{S}col'):
        if node.get('hidden') in {'1', 'true'}:
            hidden_columns.update(range(max(1, int(node.attrib['min'])), min(max_col, int(node.attrib['max'])) + 1))
    return max_row, max_col, merges, hidden_rows, hidden_columns


def _display(cell, cached):
    value = cached.value if cell.data_type == 'f' else cell.value
    if cell.data_type == 'f' and value is None:
        return '公式结果不可用', True
    if value is None:
        return '', False
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE', False
    if isinstance(value, (date, datetime, time)):
        return value.isoformat(), False
    if isinstance(value, (int, float)):
        fmt = cell.number_format.split(';')[0]
        if re.fullmatch(r'0+', fmt) and float(value).is_integer():
            return str(int(value)).zfill(len(fmt)), False
        if re.fullmatch(r'(?:#,##)?0\.0+', fmt):
            digits = len(fmt.rsplit('.', 1)[1])
            return f'{value:.{digits}f}', False
    return str(value), False


def _labels(values):
    from openpyxl.utils import get_column_letter
    labels, used = [], set()
    for col, value in enumerate(values, 1):
        base = ' '.join(value.split()) or get_column_letter(col)
        label, suffix = base, 2
        while label in used:
            label = f'{base}_{suffix}'
            suffix += 1
        used.add(label)
        labels.append(label)
    return labels


def _text(value):
    value = escape(' '.join(value.split()), quote=False)
    # Keep cell contents literal Markdown; never turn source data into images.
    for char in (chr(92), chr(96), '*', '_', '{', '}', '[', ']', '|'):
        value = value.replace(char, chr(92) + char)
    return value


def _extract(title, formulas, cached, metadata, hidden_sheet, header, settings):
    from openpyxl.utils import get_column_letter
    max_row, max_col, merges, hidden_rows, hidden_cols = metadata
    values, missing = [], set()
    diagnostics, units = [], []
    if not max_row or not max_col:
        return units, diagnostics
    for row_number, (row, cache_row) in enumerate(zip(
            formulas.iter_rows(min_row=1, max_row=max_row, max_col=max_col),
            cached.iter_rows(min_row=1, max_row=max_row, max_col=max_col), strict=True), 1):
        rendered = []
        for col, (cell, cache) in enumerate(zip(row, cache_row, strict=True), 1):
            value, unavailable = _display(cell, cache)
            rendered.append(value)
            if unavailable:
                missing.add((row_number, col))
        values.append(rendered)
    occupied = set()
    for left, top, right, bottom in merges:
        master = values[top - 1][left - 1]
        for row in range(top, bottom + 1):
            for col in range(left, right + 1):
                if (row, col) in occupied:
                    raise ValueError('overlapping merged ranges')
                occupied.add((row, col))
                values[row - 1][col - 1] = master
                if (top, left) in missing:
                    missing.add((row, col))
    # Trailing styled-but-empty rows do not justify consuming a single data row.
    last = next((i + 1 for i in range(len(values) - 1, -1, -1) if any(values[i])), 0)
    use_header = header and last >= 2
    labels = _labels(values[0]) if use_header else [get_column_letter(i) for i in range(1, max_col + 1)]
    total = 0
    for row_number, row in enumerate(values[:last], 1):
        hidden = hidden_sheet or row_number in hidden_rows or bool(hidden_cols)
        locator = {'kind': 'sheet_row', 'sheet': title, 'row': row_number}
        if hidden:
            locator['hidden'] = True
        for col, value in enumerate(row, 1):
            if (row_number, col) in missing:
                diagnostics.append({'code': 'formula_cache_missing', 'message': '公式结果不可用',
                    'locator': locator, 'details': {'cell': f'{get_column_letter(col)}{row_number}'}})
        if hidden:
            diagnostics.append({'code': 'hidden_region', 'message': '照常提取隐藏区域', 'locator': locator,
                'details': {'sheet_hidden': hidden_sheet, 'row_hidden': row_number in hidden_rows,
                            'hidden_columns': ','.join(get_column_letter(c) for c in sorted(hidden_cols))}})
        if not any(row) or (use_header and row_number == 1):
            continue
        flags = []
        if hidden_sheet: flags.append('隐藏工作表')
        if row_number in hidden_rows: flags.append('隐藏行')
        prefix = f'工作表「{_text(title)}」第 {row_number} 行' + ('（' + '；'.join(flags) + '）' if flags else '')
        cells = []
        for col, value in enumerate(row, 1):
            if value:
                label = _text(labels[col - 1])
                if col in hidden_cols: label += '（隐藏列）'
                cells.append(f'{label}: {_text(value)}')
        text = prefix + ' · ' + ', '.join(cells)
        total += len(text)
        if total > settings.parser_max_text_codepoints:
            raise ParserError('archive_budget_exceeded', '工作表正文超过本地解析限制')
        units.append({'text': text, 'locator': locator})
    return units, diagnostics


def parse(source, settings):
    from openpyxl import load_workbook
    files = read_archive(source.content, settings)
    formulas = cached = None
    try:
        sheets = _sheets(files)
        metadata, failed_paths = {}, set()
        for title, path, hidden in sheets:
            try:
                metadata[title] = _metadata(files[path], settings)
            except ParserError:
                raise
            except Exception:
                failed_paths.add(path)
        readable = source.content
        if failed_paths:
            # openpyxl reads worksheet dimensions during workbook initialization.
            # Replace only invalid sheets in a private, in-memory reading copy;
            # the original is retained byte-for-byte as the raw artifact.
            from zipfile import ZIP_DEFLATED, ZipFile
            stream = BytesIO()
            with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
                for name, data in files.items():
                    archive.writestr(name, (f'<worksheet xmlns="{S[1:-1]}"><sheetData/></worksheet>'.encode()
                                           if name in failed_paths else data))
            readable = stream.getvalue()
        formulas = load_workbook(BytesIO(readable), data_only=False, read_only=True, keep_links=False)
        cached = load_workbook(BytesIO(readable), data_only=True, read_only=True, keep_links=False)
    except ParserError:
        raise
    except Exception as error:
        if formulas is not None: formulas.close()
        raise ParserError('invalid_layout', '无法验证 XLSX 工作簿结构') from error
    units, diagnostics, segments = [], [], []
    total = 0
    try:
        for title, path, hidden in sheets:
            locator = {'kind': 'sheet_row', 'sheet': title, 'row': 1}
            if hidden: locator['hidden'] = True
            try:
                rows, findings = _extract(title, formulas[title], cached[title], metadata[title], hidden,
                    source.options.get('xlsx_first_row_as_header', False) is True, settings)
            except ParserError:
                raise
            except Exception:
                segments.append({'locator': locator, 'status': 'failed', 'error_code': 'parser_local_failed'})
                continue
            total += sum(len(row['text']) + 2 for row in rows)
            if total > settings.parser_max_text_codepoints:
                raise ParserError('archive_budget_exceeded', 'XLSX 正文超过本地解析限制')
            units.extend(rows)
            diagnostics.extend(findings)
            segments.append({'locator': locator, 'status': 'ok' if rows else 'empty'})
    finally:
        formulas.close()
        cached.close()
    markdown = '\n\n'.join(unit['text'] for unit in units)
    if len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('archive_budget_exceeded', 'XLSX 正文超过本地解析限制')
    return ParsedOutput(markdown=markdown, resources={}, units=units, segments=segments, diagnostics=diagnostics,
        raw_artifact={'data': source.content, 'extension': 'xlsx', 'media_type': MEDIA_TYPE})
