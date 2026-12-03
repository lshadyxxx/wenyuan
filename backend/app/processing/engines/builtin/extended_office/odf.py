"""Native ODF content extraction. Saved values only; no Office process or I/O."""
from html import escape
import re

from app.core.parsing_errors import ParserError
from app.processing.formats.probes.extended_office import xml
from .common import Builder, checked, finding, finish

NS = {name: 'urn:oasis:names:tc:opendocument:xmlns:' + suffix + ':1.0' for name, suffix in
      [('o', 'office'), ('t', 'text'), ('table', 'table'), ('draw', 'drawing'),
       ('p', 'presentation'), ('style', 'style'), ('number', 'datastyle'), ('svg', 'svg-compatible')]}
O, T, C, D, P, S, N = (('{' + NS[k] + '}') for k in ('o', 't', 'table', 'draw', 'p', 'style', 'number'))
XLINK = '{http://www.w3.org/1999/xlink}'


def repeat(node, attr, remaining):
    value = node.get(C + attr, '1')
    if not re.fullmatch(r'[1-9][0-9]{0,9}', value) or int(value) > remaining:
        raise ParserError('archive_budget_exceeded', 'ODF 重复行列超过读取预算')
    return int(value)


def text(node, budget):
    """ODF spans and explicit whitespace, with no field/URL execution."""
    used = 0
    pieces = []
    def add(value):
        nonlocal used
        used += len(value)
        if used > budget:
            raise ParserError('archive_budget_exceeded', 'ODF 文字超过读取预算')
        pieces.append(value)
    def walk(item):
        if item.tag in {O + 'scripts', O + 'binary-data', P + 'notes', T + 'tracked-changes'}:
            return
        if item.tag == T + 's':
            value = item.get(T + 'c', '1')
            if not value.isdecimal() or not 1 <= int(value) <= budget - used:
                raise ParserError('archive_budget_exceeded', 'ODF 空白展开超过预算')
            add(' ' * int(value))
            return
        if item.tag == T + 'tab':
            add('\t')
            return
        if item.tag == T + 'line-break':
            add('\n')
            return
        add(item.text or '')
        for child in item:
            walk(child)
            add(child.tail or '')
    walk(node)
    return ''.join(pieces)


def paragraphs(node, budget, *, notes=False):
    result = []
    def walk(item):
        if item.tag == P + 'notes' and not notes:
            return
        if item.tag in {T + 'p', T + 'h'}:
            result.append(text(item, budget))
        else:
            for child in item:
                walk(child)
    walk(node)
    result_text = '\n'.join(result).strip()
    if len(result_text) > budget:
        raise ParserError('archive_budget_exceeded', 'ODF 段落超过预算')
    return result_text


def omitted(node):
    return any(n.tag in {D + 'image', D + 'object', D + 'object-ole', D + 'plugin'} for n in node.iter())


def table_rows(table):
    for item in table:
        if item.tag == C + 'table-row':
            yield item
        elif item.tag in {C + 'table-row-group', C + 'table-header-rows', C + 'table-rows'}:
            yield from table_rows(item)


def columns(table):
    for item in table:
        if item.tag == C + 'table-column':
            yield item
        elif item.tag in {C + 'table-column-group', C + 'table-header-columns', C + 'table-columns'}:
            yield from columns(item)


def styles(files):
    result, numbers = {}, {}
    for name in ('styles.xml', 'content.xml'):
        if name not in files:
            continue
        root = xml(files[name])
        for node in root.iter():
            if node.tag == S + 'style':
                result[node.get(S + 'name')] = node
            elif node.tag.startswith(N) and node.get(S + 'name'):
                numbers[node.get(S + 'name')] = node
    return result, numbers


def cached(cell, sty, numbers, budget):
    formula = cell.get(C + 'formula') is not None
    kind = cell.get(O + 'value-type')
    attr = {'float': 'value', 'currency': 'value', 'percentage': 'value', 'date': 'date-value',
            'time': 'time-value', 'boolean': 'boolean-value', 'string': 'string-value'}.get(kind)
    value = cell.get(O + attr) if attr else None
    displayed = paragraphs(cell, budget)
    if formula and (kind is None or (value is None and not (kind == 'string' and displayed))):
        return '公式结果不可用', True
    if kind == 'string':
        return (value if value is not None else displayed), False
    if value is not None:
        if kind in {'float', 'currency', 'percentage'}:
            from decimal import Decimal, InvalidOperation
            try:
                if not Decimal(value).is_finite():
                    raise ValueError('nonfinite cache')
            except InvalidOperation as error:
                raise ValueError('invalid numeric cache') from error
        if kind == 'boolean':
            return ('TRUE' if value in {'true', '1'} else 'FALSE'), False
        # Preserve stored numeric cache, including intentionally stale values.
        # Simple authored formatting is honored without opening Calc.
        definition = sty.get(cell.get(C + 'style-name'))
        number = numbers.get(definition.get(S + 'data-style-name')) if definition is not None else None
        if kind in {'float', 'currency', 'percentage'} and number is not None:
            spec = next(iter(number.iter(N + 'number')), None)
            if spec is not None:
                digits = int(spec.get(N + 'decimal-places', '0'))
                minimum = int(spec.get(N + 'min-integer-digits', '1'))
                if digits > 20 or minimum > 100:
                    raise ValueError('unsupported numeric format')
                from decimal import Decimal, InvalidOperation
                try:
                    numeric = Decimal(value)
                    if not numeric.is_finite():
                        raise ValueError('nonfinite cache')
                    if kind == 'percentage':
                        numeric *= 100
                    rendered = format(numeric, '.' + str(digits) + 'f')
                    whole, dot, fraction = rendered.partition('.')
                    sign = '-' if whole.startswith('-') else ''
                    rendered = sign + whole.lstrip('-').zfill(minimum) + (dot + fraction if dot else '')
                    return rendered + ('%' if kind == 'percentage' else ''), False
                except InvalidOperation as error:
                    raise ValueError('invalid numeric cache') from error
        return value, False
    return displayed, False


def parse(source, settings):
    files = checked(source, settings)
    root = xml(files['content.xml'])
    body = root.find(O + 'body/' + O + {'odt': 'text', 'ods': 'spreadsheet', 'odp': 'presentation'}[source.format])
    result = Builder(source, settings)
    budget = settings.parser_max_text_codepoints
    result.diagnostics.append(finding('coverage_limited',
        'Native ODF 提取段落、单元格缓存与备注；不保证排版、复杂图形或原件精确高亮', native_structure=True))
    if any(n.tag.startswith('{urn:oasis:names:tc:opendocument:xmlns:script:') or n.tag == O + 'scripts'
           or n.get(XLINK + 'href', '').startswith(('http:', 'https:', 'file:', 'ftp:')) for n in root.iter()):
        result.diagnostics.append(finding('safety_content_omitted', '已忽略脚本、事件及外部资源引用', external_fetch=False))
    if source.format == 'odt':
        def blocks(node):
            for n in node:
                if n.tag in {T + 'p', T + 'h', C + 'table'}:
                    yield n
                elif n.tag in {T + 'section', T + 'list', T + 'list-item', T + 'list-header'}:
                    yield from blocks(n)
        for index, node in enumerate(blocks(body)):
            is_table = node.tag == C + 'table'
            loc = {'kind': 'block', 'block_index': index, 'block_kind': 'table' if is_table else 'paragraph'}
            try:
                if is_table:
                    rows, count, evidence = [], 0, []
                    for row in table_rows(node):
                        cells, raw_cells = [], []
                        for cell in row:
                            if cell.tag not in {C + 'table-cell', C + 'covered-table-cell'}:
                                continue
                            count += 1
                            if count > budget:
                                raise ParserError('archive_budget_exceeded', 'ODT 表格超过预算')
                            cols = repeat(cell, 'number-columns-repeated', min(16384, budget - count + 1))
                            span = repeat(cell, 'number-columns-spanned', 16384)
                            down = repeat(cell, 'number-rows-spanned', budget)
                            if cell.tag == C + 'covered-table-cell':
                                continue
                            raw_value = paragraphs(cell, budget)
                            raw_cells.extend([raw_value] * cols)
                            val = escape(raw_value)
                            attrs = (f' colspan="{span}"' if span > 1 else '') + (f' rowspan="{down}"' if down > 1 else '')
                            cells.extend([f'<td{attrs}>{val}</td>'] * cols)
                        times = repeat(row, 'number-rows-repeated', budget - count + 1)
                        count += len(cells) * times
                        if count > budget:
                            raise ParserError('archive_budget_exceeded', 'ODT 表格展开超过预算')
                        rows.extend(['<tr>' + ''.join(cells) + '</tr>'] * times)
                        evidence.extend([' '.join(raw_cells).strip()] * times)
                    value = '<table>\n' + '\n'.join(rows) + '\n</table>' if rows else ''
                else:
                    value = text(node, budget).strip()
                missing = omitted(node)
                prior = len(result.units)
                result.add(value, loc, 'resource_missing' if missing else None)
                if is_table:
                    del result.units[prior:]
                    result.units.extend({'text': v, 'locator': loc} for v in evidence if v)
                if missing:
                    result.diagnostics.append(finding('coverage_limited', '该结构的图片或嵌入对象未识别，文字已保留', loc))
            except ParserError:
                raise
            except (ValueError, TypeError):
                result.add('', loc, 'parser_local_failed')
    elif source.format == 'ods':
        sty, numbers = styles(files)
        titles, expanded = set(), 0
        for sheet_index, sheet in enumerate(body.findall(C + 'table'), 1):
            title = sheet.get(C + 'name')
            if not title or title in titles:
                raise ParserError('invalid_layout', 'ODF 工作表名称无效或重复')
            titles.add(title)
            style = sty.get(sheet.get(C + 'style-name'))
            props = style.find(S + 'table-properties') if style is not None else None
            hidden_sheet = sheet.get(C + 'display') == 'false' or (props is not None and props.get(C + 'display') == 'false')
            hidden_cols, col = set(), 0
            for column in columns(sheet):
                times = repeat(column, 'number-columns-repeated', 16384 - col)
                if column.get(C + 'visibility', 'visible') != 'visible':
                    hidden_cols.update(range(col + 1, col + times + 1))
                col += times
            row_num = 1
            for row in table_rows(sheet):
                times = repeat(row, 'number-rows-repeated', min(1048576 - row_num + 1, budget - expanded + 1))
                row_hidden = row.get(C + 'visibility', 'visible') != 'visible'
                hidden = hidden_sheet or row_hidden or bool(hidden_cols)
                cells, missing, failure = [], [], None
                try:
                    for cell in row:
                        if cell.tag not in {C + 'table-cell', C + 'covered-table-cell'}:
                            continue
                        amount = repeat(cell, 'number-columns-repeated', min(16384 - len(cells), budget - expanded + 1))
                        val, unavailable = ('', False) if cell.tag == C + 'covered-table-cell' else cached(cell, sty, numbers, budget)
                        if len(cells) + amount > 16384:
                            raise ParserError('archive_budget_exceeded', 'ODF 列超出限制')
                        if unavailable:
                            missing.extend(range(len(cells) + 1, len(cells) + amount + 1))
                        cells.extend([val] * amount)
                except ParserError:
                    raise
                except (ValueError, TypeError):
                    failure = 'parser_local_failed'
                expanded += max(1, len(cells)) * times
                if expanded > budget:
                    raise ParserError('archive_budget_exceeded', 'ODF 展开单元格超过预算')
                for number in range(row_num, row_num + times):
                    loc = {'kind': 'sheet_row', 'sheet': title, 'row': number, **({'hidden': True} if hidden else {})}
                    from ..xlsx import _text
                    value = f'工作表「{_text(title)}」第 {number} 行 · ' + ', '.join(
                        f'列{c}: {_text(v)}' for c, v in enumerate(cells, 1) if v) if any(cells) else ''
                    row_failure = failure or ('resource_missing' if omitted(row) else None)
                    result.add(value, loc, row_failure)
                    if omitted(row):
                        result.diagnostics.append(finding('coverage_limited', '该行图片或嵌入对象未识别，单元格文字已保留', loc))
                    if hidden:
                        result.diagnostics.append(finding('hidden_region', '照常提取隐藏区域', loc,
                            sheet_hidden=hidden_sheet, row_hidden=row_hidden, hidden_columns=','.join(map(str, sorted(hidden_cols)))))
                    for column in missing:
                        result.diagnostics.append(finding('formula_cache_missing', '公式结果不可用', loc, column=column))
                row_num += times
    else:
        sty, _ = styles(files)
        for index, page in enumerate(body.findall(D + 'page'), 1):
            loc = {'kind': 'slide', 'slide': index, 'part': 'visible'}
            definition = sty.get(page.get(D + 'style-name'))
            props = definition.find(S + 'drawing-page-properties') if definition is not None else None
            hidden = page.get(P + 'visibility') == 'hidden' or (props is not None and props.get(P + 'visibility') == 'hidden')
            value = paragraphs(page, budget)
            result.add(value, loc, 'resource_missing' if omitted(page) else None)
            if hidden:
                result.diagnostics.append(finding('hidden_region', '照常提取隐藏幻灯片', loc, slide_hidden=True))
            notes = page.find(P + 'notes')
            notes_loc = {'kind': 'slide', 'slide': index, 'part': 'notes'}
            notes_value = paragraphs(notes, budget, notes=True) if notes is not None else ''
            result.add(notes_value, notes_loc, 'resource_missing' if notes is not None and omitted(notes) else None)
            if notes_value:
                result.diagnostics.append(finding('coverage_limited', '演讲者备注按独立结构提取；未验证备注版面或图形精度', notes_loc, notes_separate=True))
    return finish(result.output(), source, settings)
