"""Source-grounded port of sourceloc.Align/RemapBlocks and MinerU layout readers.

Offsets are Python Unicode code points, equivalent to Go rune offsets.
"""
from collections import Counter
from html import unescape
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator


class LocatorModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class BoxLocator(LocatorModel):
    bbox: list[float] | None = None

    @field_validator('bbox')
    @classmethod
    def normalized_box(cls, value):
        if value is not None and box(value, 1) is None:
            raise ValueError('bbox must be a finite normalized rectangle')
        return value


class PageLocator(BoxLocator):
    kind: Literal['page']
    page: int = Field(ge=1)


class SheetRowLocator(LocatorModel):
    kind: Literal['sheet_row']
    sheet: str  # CSV uses the empty string.
    row: int = Field(ge=1)
    hidden: bool | None = None


class SlideLocator(LocatorModel):
    kind: Literal['slide']
    slide: int = Field(ge=1)
    part: Literal['visible', 'notes']


class BlockLocator(LocatorModel):
    kind: Literal['block']
    block_index: int = Field(ge=0)
    block_kind: Literal['paragraph', 'table']


class LineLocator(LocatorModel):
    kind: Literal['line']
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)

    @model_validator(mode='after')
    def ordered_lines(self):
        if self.line_end < self.line_start:
            raise ValueError('line_end must not precede line_start')
        return self


class JsonPathLocator(LocatorModel):
    kind: Literal['json_path']
    path: str = Field(min_length=1)

    @field_validator('path')
    @classmethod
    def nonblank_path(cls, value):
        if not value.strip():
            raise ValueError('path must not be blank')
        return value


class ImageLocator(BoxLocator):
    kind: Literal['image']
    resource: str = Field(min_length=1)

    @field_validator('resource')
    @classmethod
    def relative_resource(cls, value):
        from app.core.parsing_errors import ParserError
        from app.processing.normalization.result import safe_name
        try:
            return safe_name(value)
        except ParserError as error:
            raise ValueError('resource must be a safe relative reference') from error


# Literal kind tags keep OpenAPI compatible with the existing anyOf exporter.
SourceLocator = PageLocator | SheetRowLocator | SlideLocator | BlockLocator | LineLocator | JsonPathLocator | ImageLocator
LOCATOR_ADAPTER = TypeAdapter(Annotated[SourceLocator, Field(discriminator='kind')])


def source_locator(location):
    # Read tagged locations or legacy page-only records, rejecting conflicting aliases.
    raw = location.get('locator')
    if raw is None:
        raw = {'kind': 'page', 'page': location.get('page')}
        if location.get('bbox') is not None:
            raw['bbox'] = location['bbox']
    locator = LOCATOR_ADAPTER.validate_python(raw)
    page = location.get('page')
    if locator.kind == 'page':
        if page is not None and (type(page) is not int or page != locator.page):
            raise ValueError('page conflicts with locator')
    elif page is not None:
        raise ValueError('non-page locators cannot carry a PDF page')
    if location.get('bbox') is not None:
        if not isinstance(locator, BoxLocator) or location['bbox'] != locator.bbox:
            raise ValueError('bbox conflicts with locator')
    return locator


def valid_source_location(location, page_count):
    # PDF needs a verified page bound; other locators need their structural fields.
    if not isinstance(location, dict) or location.get('partial'):
        return False
    try:
        locator = source_locator(location)
    except (ValidationError, ValueError, TypeError):
        return False
    if locator.kind == 'page':
        return type(page_count) is int and 1 <= locator.page <= page_count
    return True



def match_rune(text, i):
    value = text[i]
    if 0xFF01 <= ord(value) <= 0xFF5E:
        value = chr(ord(value) - 0xFEE0)
    if value == '℃':
        return '°c'
    if value == '°':
        return value
    if value in '.,:/+−-%‰<>=≤≥≠':
        before, after = i - 1, i + 1
        while before >= 0 and text[before] in ' \t':
            before -= 1
        while after < len(text) and text[after] in ' \t':
            after += 1
        prev = before >= 0 and text[before].isdecimal()
        next_ = after < len(text) and text[after].isdecimal()
        if (value in '.,/:' and prev and next_) or (value in '-+−' and next_) or (value in '%‰' and prev) or value in '<>=≤≥≠':
            return '-' if value == '−' else value
    return value.lower()[0] if value.isalpha() or value.isdecimal() else ''


def math_projection(text, start):
    """Match fully recognized bounded inline math, retaining raw offsets."""
    if text[start] != '$' or (start and text[start-1] in '$\\') or text[start:start+2] == '$$':
        return None
    end = text.find('$', start + 1, start + 258)
    if end < 0 or text[end:end+2] == '$$':
        return None
    body = text[start+1:end]
    if not body or '\n' in body or '\r' in body:
        return None
    chars, starts, ends = [], [], []
    at = 0
    while at < len(body):
        tail = body[at:]
        token = re.match(r'(?:\{\})?\^\{\s*\\circ\s*\}', tail)
        value = '°'
        if token is None:
            token = re.match(r'\\(leqslant|geqslant|leq|geq)(?![A-Za-z])', tail)
            if token is not None:
                value = '≤' if token.group(1).startswith('leq') else '≥'
        if token is None:
            token = re.match(r'\\mathrm\{\s*C\s*\}', tail)
            value = 'C'
        if token is not None:
            width = token.end()
        elif body[at] in '0123456789C°℃.,:/+−-%‰<>=≤≥≠ \t':
            value, width = body[at], 1
        else:
            return None
        chars.append(value)
        starts.append(start + 1 + at)
        ends.append(start + 1 + at + width)
        at += width
    projected = ''.join(chars)
    before, after = start - 1, end + 1
    while before >= 0 and text[before] in ' \t':
        before -= 1
    while after < len(text) and text[after] in ' \t':
        after += 1
    context = (text[before] if before >= 0 else ' ') + projected + (text[after] if after < len(text) else ' ')
    values, offsets = [], []
    for i in range(len(projected)):
        for value in match_rune(context, i + 1):
            values.append(value)
            offsets.append((starts[i], ends[i]))
    return end + 1, ''.join(values), offsets


def key(text):
    values, i = [], 0
    while i < len(text):
        projected = math_projection(text, i) if text[i] == '$' else None
        if projected is not None:
            i, value, _ = projected
            values.append(value)
        else:
            values.append(match_rune(text, i))
            i += 1
    return ''.join(values)


def visible(text):
    values, starts, ends = [], [], []
    i = 0
    def delimiter(char, begin, limit):
        end = min(len(text), begin + limit)
        for at in range(begin, end):
            if text[at] == char:
                return at
            if text[at:at+2] == '\n\n':
                break
        return -1
    while i < len(text):
        projected = math_projection(text, i) if text[i] == '$' else None
        if projected is not None:
            i, value, offsets = projected
            values.append(value)
            starts.extend(begin for begin, _ in offsets)
            ends.extend(end for _, end in offsets)
            continue
        if text[i] == '<' and i + 1 < len(text) and (text[i+1].isascii() and text[i+1].isalpha() or text[i+1] in '/!'):
            end = delimiter('>', i+1, 4096)
            if end >= 0:
                i = end+1
                continue
        if text[i:i+2] == '](':
            end = delimiter(')', i+2, 1 << 20)
            if end >= 0:
                i = end+1
                continue
        if text[i] == '&':
            end = delimiter(';', i+1, 32)
            if end >= 0 and (decoded := unescape(text[i:end+1])) != text[i:end+1]:
                context = (text[i-1] if i else ' ') + decoded + (text[end+1] if end+1 < len(text) else ' ')
                for j in range(1, len(context)-1):
                    v = match_rune(context, j)
                    if v:
                        values.append(v); starts.extend([i] * len(v)); ends.extend([end+1] * len(v))
                i = end+1
                continue
        v = match_rune(text, i)
        if v:
            values.append(v); starts.extend([i] * len(v)); ends.extend([i+1] * len(v))
        i += 1
    return ''.join(values), starts, ends


OFFICE_TABLE_SOURCE = 'mineru:office:table'


def office_tables(markdown):
    """Read bounded, rectangular HTML/GFM tables without losing cell borders."""
    from html.parser import HTMLParser

    class TableReader(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.rows, self.row, self.cell = [], None, None
            self.depth, self.invalid = 0, False

        def handle_starttag(self, tag, attrs):
            if tag == 'table':
                self.depth += 1
                self.invalid |= self.depth != 1
            elif tag == 'tr':
                self.invalid |= self.row is not None or self.cell is not None
                self.row = []
            elif tag in ('td', 'th'):
                self.invalid |= self.row is None or self.cell is not None
                self.invalid |= any(k in ('rowspan', 'colspan') and v != '1' for k, v in attrs)
                self.cell = []
            elif tag == 'br' and self.cell is not None:
                self.cell.append(' ')
            elif tag in ('script', 'style', 'iframe'):
                self.invalid = True

        def handle_endtag(self, tag):
            if tag in ('td', 'th'):
                if self.cell is None or self.row is None:
                    self.invalid = True
                else:
                    self.row.append(''.join(self.cell))
                self.cell = None
            elif tag == 'tr':
                if self.row is None or self.cell is not None:
                    self.invalid = True
                elif self.row:
                    self.rows.append(self.row)
                self.row = None
            elif tag == 'table':
                self.depth -= 1

        def handle_data(self, value):
            if self.cell is not None:
                self.cell.append(value)
            elif value.strip():
                self.invalid = True

    output, occupied = [], []
    for match in re.finditer(r'<table\b[^>]*>.*?</table\s*>', markdown, re.I | re.S):
        reader = TableReader()
        try:
            reader.feed(match.group())
            reader.close()
        except (ValueError, RecursionError):
            continue
        rows = reader.rows
        if reader.invalid or reader.depth or reader.row is not None or reader.cell is not None:
            continue
        if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
            continue
        output.append((match.start(), match.end(), rows))
        occupied.append((match.start(), match.end()))
    lines, at = [], 0
    for line in markdown.splitlines(keepends=True):
        lines.append((at, at + len(line), line.rstrip('\r\n')))
        at += len(line)

    def cells(line):
        value = line.strip()
        if '|' not in value or '\\' in value:
            return None
        if value.startswith('|'):
            value = value[1:]
        if value.endswith('|'):
            value = value[:-1]
        return [v.strip() for v in value.split('|')]

    i = 0
    while i + 1 < len(lines):
        begin, _, line = lines[i]
        header, divider = cells(line), cells(lines[i+1][2])
        if any(low <= begin < high for low, high in occupied) or not header or not divider:
            i += 1
            continue
        if len(header) != len(divider) or not all(re.fullmatch(r':?-{3,}:?', cell) for cell in divider):
            i += 1
            continue
        rows, end, j = [header], lines[i+1][1], i+2
        while j < len(lines) and (row := cells(lines[j][2])) is not None and len(row) == len(header):
            rows.append(row)
            end, j = lines[j][1], j+1
        output.append((begin, end, rows))
        i = j
    return sorted(output, key=lambda item: item[0])


def office_matrix(rows):
    return tuple(tuple(visible(cell)[0] for cell in row) for row in rows)


def align(markdown, units):
    from app.processing.normalization.output import ParsedOutput
    if isinstance(units, ParsedOutput):
        units = units.alignment_units()
    norm, starts, ends = visible(markdown)
    counts = Counter(key(u['text']) for u in units)
    office_keys = {}
    for unit in units:
        locator = unit['locator'].get('locator', unit['locator'])
        if locator.get('kind') in ('block', 'slide'):
            identity = tuple(sorted((name, str(value)) for name, value in locator.items()))
            office_keys.setdefault(key(unit['text']), set()).add(identity)
    tables = office_tables(markdown) if any(u['locator'].get('source_id') == OFFICE_TABLE_SOURCE for u in units) else []
    matches, output, cursor, floor = {}, [], 0, 0
    for unit in units:
        if unit['locator'].get('source_id') == OFFICE_TABLE_SOURCE + ':unverified':
            continue
        needle = key(unit['text'])
        if len(needle) < 2 or len(office_keys.get(needle, ())) > 1:
            continue
        if unit['locator'].get('source_id') == OFFICE_TABLE_SOURCE:
            matrix = office_matrix([row.split('\t') for row in unit['text'].splitlines()])
            candidates = [(begin, end) for begin, end, rows in tables if office_matrix(rows) == matrix]
            if len(candidates) == 1 and candidates[0][0] >= floor:
                begin, end = candidates[0]
                output.append({**unit['locator'], 'start': begin, 'end': end, 'mapping': 'exact'})
                cursor = next((i for i, start in enumerate(starts) if start >= end), len(starts))
                floor = end
            continue
        if needle not in matches:
            positions, at = [], 0
            while (at := norm.find(needle, at)) >= 0:
                end = at + len(needle)
                before = norm[at-1] if at else ''
                after = norm[end] if end < len(norm) else ''
                # Explicit table/line separators remain numeric-token boundaries
                # after visible() removes markup. Plain spaces remain ambiguous.
                def separated(fragment):
                    return bool(re.search(r'[|\n\t]|</?(?:td|th|tr)\b', fragment, re.I))
                left_gap = markdown[ends[at-1]:starts[at]] if at else ''
                right_gap = markdown[ends[end-1]:starts[end]] if end < len(norm) else ''
                left = needle[0].isdecimal() and (before.isdecimal() or bool(before) and before in '.,:/+−-') and not separated(left_gap)
                right = needle[-1].isdecimal() and (after.isdecimal() or bool(after) and after in '.,:/%‰') and not separated(right_gap)
                if not left and not right:
                    positions.append(at)
                at += 1
            matches[needle] = positions
        positions = matches[needle]
        if len(positions) != counts[needle]:
            continue
        at = next((p for p in positions if p >= cursor), None)
        if at is None:
            continue
        end_at = at + len(needle)
        start, end = starts[at], ends[end_at-1]
        lead = start
        while lead > floor and markdown[lead-1] != '\n':
            if start-lead >= 16 or markdown[lead-1].isalpha():
                lead = start
                break
            lead -= 1
        start = lead
        if end_at == len(norm):
            end = len(markdown)
        else:
            lead = markdown.rfind('\n', 0, starts[end_at]) + 1
            if lead >= end:
                end = lead
        output.append({**unit['locator'], 'start': start, 'end': end, 'mapping': 'exact'})
        cursor, floor = end_at, end
    return output


def remap(locations, old, new):
    if old == new:
        return locations
    units = []
    for value in locations:
        text = old[value['start']:value['end']]
        if value.get('source_id') == OFFICE_TABLE_SOURCE:
            tables = office_tables(text)
            if len(tables) != 1:
                continue
            text = '\n'.join('\t'.join(row) for row in tables[0][2])
        else:
            text = visible(text)[0]
        units.append({'text': text, 'locator': {k: v for k, v in value.items() if k not in {'start', 'end'}}})
    return align(new, units)


def box(value, scale):
    if not isinstance(value, list) or len(value) != 4 or not all(type(v) in (int,float) and math.isfinite(v) and 0 <= v <= scale for v in value):
        return None
    return [v / scale for v in value] if value[0] < value[2] and value[1] < value[3] else None


def strings(value):
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) and all(isinstance(v,str) for v in value) else []


def legacy_text(item):
    parts = [item.get('text',''), *strings(item.get('table_caption')), *strings(item.get('image_caption'))]
    parts += [re.sub(r'<[^>]+>', ' ', item.get('table_body','')), item.get('code_body',''), *strings(item.get('list_items'))]
    return ' '.join(v for v in parts if isinstance(v,str)).strip()


def middle_text(value):
    if isinstance(value,str):
        return value
    return ''.join(middle_text(v.get('content')) for v in value if isinstance(v,dict)) if isinstance(value,list) else ''


def middle_units(block, page, ref, parent=None):
    geometry = block.get('bbox') or parent
    locator = {'page':page,'source_id':ref}
    if (bbox := box(geometry,1)) is not None:
        locator['bbox'] = bbox
    if block.get('type') in {'list','index','table','image','chart','code'}:
        children = block.get('content')
        return [u for i,c in enumerate(children) if isinstance(c,dict) for u in middle_units(c,page,f'{ref}/{i}',geometry)] if isinstance(children,list) else []
    text = middle_text(block.get('content'))
    if block.get('type') in {'table_body','chart_body'}:
        text = unescape(re.sub(r'<[^>]+>', ' ', text))
    return [{'text':text,'locator':locator}] if text.strip() else []


def layout_units(layout, page_count):
    from app.core.parsing_errors import ParserError
    units, pages = [], set()
    def check(page):
        if type(page) is not int or not 0 <= page < page_count:
            raise ParserError('invalid_source_page','解析来源页码超出原 PDF 范围')
        pages.add(page+1)
    if isinstance(layout,list):
        for i,item in enumerate(layout):
            if not isinstance(item,dict):
                raise ParserError('invalid_layout','解析来源清单结构无效')
            page = item.get('page_idx')
            if page is None:
                continue
            check(page)
            locator = {'page':page+1,'source_id':f'mineru:legacy:{page}:{i}'}
            if (bbox := box(item.get('bbox'),1000)) is not None:
                locator['bbox'] = bbox
            units.append({'text':legacy_text(item),'locator':locator})
    elif isinstance(layout,dict) and layout.get('schema') == 'docvortex.middle' and layout.get('schema_version') == '2.0':
        previous_page = -1
        for page in layout.get('pages',[]):
            index = page.get('page_idx')
            check(index)
            if index <= previous_page:
                return [], pages
            previous_page, previous_block = index, -1
            for block in page.get('blocks',[]):
                at = block.get('index')
                if type(at) is not int or at <= previous_block:
                    return [], pages
                previous_block = at
                units.extend(middle_units(block,index+1,f'mineru:2:{index}:{at}'))
    return units, pages


def mineru_page_layout_units(layout, page_count):
    """Read the retained 3.4.4 pre-merge layout using explicit page identities.

    content_list may merge cross-page tables under their first page. Only the
    versioned preproc blocks retain each original page's independent table rows.
    Unknown schemas are left to the legacy reader, never guessed by array order.
    """
    from html.parser import HTMLParser
    from app.core.parsing_errors import ParserError
    if not isinstance(layout, dict) or layout.get('_version_name') != '3.4.4' or layout.get('_backend') not in {'hybrid', 'vlm', 'pipeline'}:
        return None

    def invalid():
        raise ParserError('invalid_layout', '解析原始页布局结构或顺序无效')

    class Rows(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.rows, self.row, self.cell, self.depth = [], None, None, 0
            self.bad = False
        def handle_starttag(self, tag, attrs):
            if tag == 'table':
                self.depth += 1
                self.bad |= self.depth != 1
            elif tag == 'tr':
                self.bad |= self.row is not None
                self.row = []
            elif tag in {'td', 'th'}:
                self.bad |= self.row is None or self.cell is not None
                self.cell = []
            elif tag in {'script', 'style', 'iframe'}:
                self.bad = True
            elif self.cell is not None and tag in {'br', 'p', 'div'}:
                self.cell.append(' ')
        def handle_endtag(self, tag):
            if tag in {'td', 'th'}:
                if self.cell is None or self.row is None:
                    self.bad = True
                else:
                    self.row.append(''.join(self.cell).strip())
                self.cell = None
            elif tag == 'tr':
                if self.row is None or self.cell is not None:
                    self.bad = True
                else:
                    self.rows.append(' '.join(self.row))
                self.row = None
            elif tag == 'table':
                self.depth -= 1
                self.bad |= self.depth < 0
        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)

    pages = layout.get('pdf_info')
    if not isinstance(pages, list):
        invalid()
    output, reported, previous_page = [], set(), -1
    for page in pages:
        if not isinstance(page, dict):
            invalid()
        index = page.get('page_idx')
        if type(index) is not int or not 0 <= index < page_count:
            raise ParserError('invalid_source_page', '解析来源页码超出原 PDF 范围')
        if index <= previous_page:
            invalid()
        previous_page = index
        reported.add(index + 1)
        size, blocks = page.get('page_size'), page.get('preproc_blocks')
        if not isinstance(size, list) or len(size) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in size) or not isinstance(blocks, list):
            invalid()

        def collect(block, ref, depth=0, parent=None):
            if depth > 8 or not isinstance(block, dict):
                invalid()
            geometry = block.get('bbox', parent)
            if geometry is not None:
                if not isinstance(geometry, list) or len(geometry) != 4 or any(type(v) not in (int, float) or not math.isfinite(v) for v in geometry):
                    invalid()
                geometry = [geometry[0]/size[0], geometry[1]/size[1], geometry[2]/size[0], geometry[3]/size[1]]
                if box(geometry, 1) is None:
                    invalid()
            locator = {'page': index + 1, **({'bbox': geometry} if geometry else {})}
            children = block.get('blocks')
            if children is not None:
                if not isinstance(children, list):
                    invalid()
                return [u for i, child in enumerate(children) for u in collect(child, ref + '/' + str(i), depth + 1, block.get('bbox', parent))]
            lines = block.get('lines', [])
            if not isinstance(lines, list):
                invalid()
            values = []
            for line in lines:
                if not isinstance(line, dict) or not isinstance(line.get('spans'), list):
                    invalid()
                for span in line['spans']:
                    if not isinstance(span, dict):
                        invalid()
                    if span.get('type') == 'table':
                        html = span.get('html')
                        if not isinstance(html, str):
                            invalid()
                        reader = Rows()
                        reader.feed(html)
                        reader.close()
                        if reader.bad or reader.depth or reader.row is not None or reader.cell is not None:
                            invalid()
                        values.extend(reader.rows)
                    elif isinstance(span.get('content'), str):
                        values.append(span['content'])
            if block.get('type') != 'table_body':
                values = [' '.join(values)]
            return [{'text': text, 'locator': {**locator, 'source_id': ref + '/' + str(i)}} for i, text in enumerate(values) if text.strip()]

        previous_block = -1
        for block in blocks:
            if not isinstance(block, dict):
                invalid()
            at = block.get('index')
            if type(at) is not int or at <= previous_block:
                invalid()
            previous_block = at
            output.extend(collect(block, f'mineru:3.4.4:{index}:{at}'))
    return output, reported
