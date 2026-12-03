"""Read-only BIFF8 + xlrd 2.0.2. FORMULA cache metadata is never calculated."""
from io import StringIO
import struct

from app.core.parsing_errors import ParserError
from .common import Builder, checked, finding, finish


def records(data, start=0):
    pos = start
    count = 0
    while pos + 4 <= len(data):
        code, size = struct.unpack_from('<HH', data, pos)
        end = pos + 4 + size
        if end > len(data) or size > 8224:
            raise ValueError('truncated/oversized BIFF8 record')
        count += 1
        if count > len(data) // 4:
            raise ValueError('BIFF record budget')
        yield code, data[pos + 4:end]
        pos = end
        if code == 0xa:
            return
    raise ValueError('missing BIFF EOF')


def formula_metadata(data):
    """Use public BOUNDSHEET offsets, not xlrd private workbook internals."""
    sheets = []
    for code, body in records(data):
        if code == 0x85:
            if len(body) < 8:
                raise ValueError('short BOUNDSHEET')
            offset, visibility, kind = struct.unpack_from('<IBB', body)
            if kind == 0:
                sheets.append(offset)
    result = []
    for offset in sheets:
        try:
            if offset < 0 or offset + 8 > len(data):
                raise ValueError('invalid sheet offset')
            formulas = {}
            for index, (code, body) in enumerate(records(data, offset)):
                if index == 0 and (code != 0x809 or len(body) < 4 or struct.unpack_from('<H', body)[0] != 0x600):
                    raise ValueError('not BIFF8 sheet')
                if code == 6:
                    if len(body) < 22:
                        raise ValueError('short FORMULA')
                    row, column = struct.unpack_from('<HH', body)
                    if (row, column) in formulas:
                        raise ValueError('duplicate FORMULA')
                    length = struct.unpack_from('<H', body, 20)[0]
                    if length > len(body) - 22:
                        raise ValueError('truncated formula tokens')
                    cache = body[6:14]
                    special = cache[6:] == b'\xff\xff'
                    if special and cache[0] not in {0, 1, 2, 3}:
                        raise ValueError('unknown cache type')
                    formulas[(row, column)] = special and cache[0] == 3
            result.append(formulas)
        except (ValueError, struct.error):
            # One malformed BIFF sheet does not erase other readable sheets.
            result.append(None)
    return result


def display(book, cell):
    import xlrd
    from ..xlsx import _display
    if cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
        return ''
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return 'TRUE' if cell.value else 'FALSE'
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cell.value, '#ERROR')
    if cell.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).isoformat()
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        fmt = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
        from types import SimpleNamespace
        proxy = SimpleNamespace(value=cell.value, data_type='n', number_format=fmt)
        return _display(proxy, proxy)[0]
    return str(cell.value)


def parse(source, settings):
    import xlrd
    if xlrd.__version__ != '2.0.2':
        raise ParserError('parser_local_failed', 'XLS 需要固定 xlrd 2.0.2')
    stream = checked(source, settings)
    try:
        metadata = formula_metadata(stream)
        book = xlrd.open_workbook(file_contents=source.content, formatting_info=True, on_demand=True, logfile=StringIO())
    except Exception as error:
        raise ParserError('invalid_layout', 'XLS BIFF8 结构无效') from error
    result = Builder(source, settings)
    result.diagnostics.append(finding('coverage_limited', 'XLS 使用已保存缓存；未验证缓存新鲜度或原件版面精确位置', recalculated=False))
    try:
        if book.biff_version != 80 or book.nsheets != len(metadata):
            raise ParserError('invalid_layout', '仅支持已验证的 BIFF8 工作簿')
        expanded = 0
        for index, title in enumerate(book.sheet_names()):
            fallback = {'kind': 'sheet_row', 'sheet': title, 'row': 1}
            try:
                formulas = metadata[index]
                if formulas is None:
                    raise ValueError('invalid sheet FORMULA metadata')
                sheet = book.sheet_by_index(index)
                expanded += max(1, sheet.nrows) * max(1, sheet.ncols)
                if expanded > settings.parser_max_text_codepoints:
                    raise ParserError('archive_budget_exceeded', 'XLS 单元格超过预算')
                if any(r >= sheet.nrows or c >= sheet.ncols for r, c in formulas):
                    raise ValueError('formula outside dimensions')
                hidden_cols = {c + 1 for c, info in sheet.colinfo_map.items() if info.hidden and c < sheet.ncols}
                merged = {}
                for top, bottom, left, right in sheet.merged_cells:
                    if not (0 <= top < bottom <= sheet.nrows and 0 <= left < right <= sheet.ncols):
                        raise ValueError('invalid merged cells')
                    for r in range(top, bottom):
                        for c in range(left, right):
                            if (r, c) in merged:
                                raise ValueError('overlapping merge')
                            merged[r, c] = (top, left)
                for row in range(sheet.nrows):
                    row_hidden = bool(getattr(sheet.rowinfo_map.get(row), 'hidden', False))
                    hidden = bool(sheet.visibility or row_hidden or hidden_cols)
                    loc = {'kind': 'sheet_row', 'sheet': title, 'row': row + 1, **({'hidden': True} if hidden else {})}
                    values = []
                    for column in range(sheet.ncols):
                        origin = merged.get((row, column), (row, column))
                        if formulas.get(origin, False):
                            value = '公式结果不可用'
                            result.diagnostics.append(finding('formula_cache_missing',
                                '公式结果不可用，缓存可能缺失或为合法空字符串；未猜测或重算', loc, column=column + 1))
                        else:
                            value = display(book, sheet.cell(*origin))
                        if value:
                            from ..xlsx import _text
                            values.append(f'列{column + 1}: {_text(value)}')
                    from ..xlsx import _text
                    text = f'工作表「{_text(title)}」第 {row + 1} 行 · ' + ', '.join(values) if values else ''
                    result.add(text, loc)
                    if hidden:
                        result.diagnostics.append(finding('hidden_region', '照常提取隐藏区域', loc,
                            sheet_hidden=bool(sheet.visibility), row_hidden=row_hidden,
                            hidden_columns=','.join(map(str, sorted(hidden_cols)))))
                if not sheet.nrows:
                    result.add('', fallback)
                book.unload_sheet(index)
            except ParserError:
                raise
            except Exception:
                # Do not overwrite already completed row segments with a duplicate.
                occupied = {s['locator']['row'] for s in result.segments if s['locator'].get('sheet') == title}
                fallback['row'] = max(occupied, default=0) + 1
                result.add('', fallback, 'parser_local_failed')
    finally:
        book.release_resources()
    return finish(result.output(), source, settings, adapter='xlrd-2.0.2+' + 'biff8-v1')
