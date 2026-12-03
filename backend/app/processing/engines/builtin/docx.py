"""DOCX structure reader; body blocks match sourceloc/office.go.

Reads package members in memory. Empty paragraphs count, content controls are
transparent, and each table row has the containing table's zero-based block.
No pagination inference, image OCR, external relationships, or source imports.
"""
import posixpath
import re
from html import escape
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from xml.parsers import expat

from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput
from app.processing.normalization.result import read_archive, safe_name
from .markdown import Images

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
STRICT_W = 'http://purl.oclc.org/ooxml/wordprocessingml/main'


def local(node):
    return node.tag.rsplit('}', 1)[-1]


def attr(node, name, default=None):
    return next((v for k, v in node.attrib.items() if k.rsplit('}', 1)[-1] == name), default)


def child(node, name):
    return next((c for c in node if local(c) == name), None) if node is not None else None


def value(node, name, default=None):
    item = child(node, name)
    return attr(item, 'val', default) if item is not None else default


def xml(data):
    # OOXML has no need for DTDs. Reject entities before ElementTree expands any.
    parser = expat.ParserCreate()
    def reject(*args):
        raise ValueError('DTD forbidden')
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.Parse(data, True)
    return ET.fromstring(data)


def body_blocks(node):
    for item in node:
        kind = local(item)
        if kind in {'p', 'tbl'}:
            yield item
        elif kind in {'sdt', 'sdtContent'}:
            yield from body_blocks(item)


def parse(source, settings):
    if source.content.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        raise ParserError('invalid_archive', '不支持加密 DOCX，请解密后重试')
    files = read_archive(source.content, settings)
    try:
        roots = {name: xml(data) for name, data in files.items() if name.endswith(('.xml', '.rels'))}
        document = roots['word/document.xml']
        if document.tag not in {f'{{{W}}}document', f'{{{STRICT_W}}}document'}:
            raise ValueError('not a Word document')
        body = child(document, 'body')
        if body is None:
            raise ValueError('missing document body')
        types = roots['[Content_Types].xml']
        if not any(attr(e, 'PartName') == '/word/document.xml' and attr(e, 'ContentType') ==
                   'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml' for e in types):
            raise ValueError('wrong main content type')
        package = roots['_rels/.rels']
        mains = [e for e in package if attr(e, 'Type', '').endswith('/officeDocument')]
        if len(mains) != 1 or attr(mains[0], 'Target', '').lstrip('/') != 'word/document.xml' or attr(mains[0], 'TargetMode') == 'External':
            raise ValueError('invalid package root')
        relroot = roots.get('word/_rels/document.xml.rels')
        relations = {}
        for rel in list(relroot) if relroot is not None else []:
            rid = attr(rel, 'Id')
            if not rid or rid in relations:
                raise ValueError('duplicate relationship')
            relations[rid] = rel
    except (KeyError, ValueError, ET.ParseError, expat.ExpatError):
        raise ParserError('invalid_layout', 'DOCX 文件结构异常，无法可靠解析') from None

    images, parts, units, segments = Images(settings), [], [], []
    styles, nums, abstracts, counters = {}, {}, {}, {}
    style_root, num_root = roots.get('word/styles.xml'), roots.get('word/numbering.xml')
    for style in list(style_root) if style_root is not None else []:
        styles[attr(style, 'styleId')] = style
    for item in list(num_root) if num_root is not None else []:
        if local(item) == 'abstractNum':
            abstracts[attr(item, 'abstractNumId')] = item
        elif local(item) == 'num':
            nums[attr(item, 'numId')] = item

    def image(node):
        rid = attr(node, 'embed') or attr(node, 'id') or attr(node, 'link')
        relation = relations.get(rid)
        reference = rid or 'unknown-image'
        if relation is None or attr(relation, 'TargetMode') == 'External' or not attr(relation, 'Type', '').endswith('/image'):
            return images.fail(reference)
        target = attr(relation, 'Target', '')
        try:
            if urlsplit(target).scheme or urlsplit(target).netloc or chr(92) in target:
                raise ValueError
            name = posixpath.normpath(unquote(target).lstrip('/') if target.startswith('/') else posixpath.join('word', unquote(target)))
            safe_name(name)
            data = files[name]
            return images.add(data, name.rsplit('.', 1)[-1], reference)
        except ParserError as error:
            if error.code == 'archive_budget_exceeded':
                raise
            return images.fail(reference)
        except (KeyError, ValueError):
            return images.fail(reference)

    def text(node, *, render=False):
        tag = local(node)
        if tag in {'del', 'delText', 'instrText', 'sdtPr', 'sdtEndPr'}:
            return ''
        if tag == 't':
            return node.text or ''
        if tag in {'tab', 'br', 'cr'}:
            return ' '
        if tag in {'blip', 'imagedata'}:
            if not render:
                return ''
            name = image(node)
            return f'![]({name})' if name else ''
        return ''.join(text(n, render=render) for n in node)

    def paragraph(node):
        raw, rendered = text(node).strip(), text(node, render=True).strip()
        properties = child(node, 'pPr')
        style_id = value(properties, 'pStyle', '')
        style_chain, seen = [], set()
        while style_id in styles and style_id not in seen:
            seen.add(style_id)
            style_chain.append(styles[style_id])
            style_id = value(styles[style_id], 'basedOn', '')
        pprops = [properties, *(child(s, 'pPr') for s in style_chain)]
        outline = next((value(p, 'outlineLvl') for p in pprops if value(p, 'outlineLvl') is not None), None)
        heading = next((re.fullmatch(r'(?:heading|标题)\s*([1-6])', value(s, 'name', ''), re.I) for s in style_chain
                        if re.fullmatch(r'(?:heading|标题)\s*([1-6])', value(s, 'name', ''), re.I)), None)
        if rendered and outline is not None and outline.isdigit() and int(outline) <= 5:
            return raw, '#' * (int(outline) + 1) + ' ' + rendered
        if rendered and heading:
            return raw, '#' * int(heading.group(1)) + ' ' + rendered
        numbering = next((child(p, 'numPr') for p in pprops if child(p, 'numPr') is not None), None)
        num_id = value(numbering, 'numId', '0')
        if rendered and num_id != '0':
            level = value(numbering, 'ilvl', '0')
            number = nums.get(num_id)
            abstract = abstracts.get(value(number, 'abstractNumId'))
            definition = next((n for n in list(abstract) if local(n) == 'lvl' and attr(n, 'ilvl') == level), None) if abstract is not None else None
            override = next((n for n in list(number) if local(n) == 'lvlOverride' and attr(n, 'ilvl') == level), None) if number is not None else None
            if child(override, 'lvl') is not None:
                definition = child(override, 'lvl')
            if definition is None or not level.isdigit() or int(level) > 8:
                raise ValueError('unresolved numbering')
            start = value(override, 'startOverride', value(definition, 'start', '1'))
            if not start.lstrip('-').isdigit():
                raise ValueError('invalid numbering')
            key = (num_id, int(level))
            for old in list(counters):
                if old[0] == num_id and old[1] > key[1]:
                    del counters[old]
            counters[key] = counters.get(key, int(start) - 1) + 1
            prefix = '- ' if value(definition, 'numFmt') == 'bullet' else f'{counters[key]}. '
            rendered = '  ' * int(level) + prefix + rendered
        return raw, rendered

    def table(node):
        grid, row_units = [], []
        for row in (n for n in node if local(n) == 'tr'):
            cells, row_text, column = [], [], 0
            for cell in (n for n in row if local(n) == 'tc'):
                props = child(cell, 'tcPr')
                span = value(props, 'gridSpan', '1')
                if not span.isdigit() or not 1 <= int(span) <= 10000:
                    raise ValueError('invalid grid span')
                paragraphs = [paragraph(p) for p in body_blocks(cell) if local(p) == 'p']
                nested = [table(t) for t in body_blocks(cell) if local(t) == 'tbl']
                raw = ' '.join(p[0] for p in paragraphs) + ' '.join(' '.join(t[1]) for t in nested)
                rendered = '<br>'.join(escape(p[1]) for p in paragraphs) + ''.join(t[0] for t in nested)
                merge = child(props, 'vMerge')
                cells.append({'column': column, 'span': int(span), 'html': rendered, 'raw': raw,
                    'merge': attr(merge, 'val', 'continue') if merge is not None else None, 'rows': 1})
                column += int(span)
                row_text.append(raw)
            if not cells:
                raise ValueError('table row without cells')
            grid.append(cells)
            row_units.append(' '.join(row_text).strip())
        if not grid:
            raise ValueError('table without rows')
        active = {}
        output = []
        for row in grid:
            rendered, next_active = [], {}
            for cell in row:
                key = (cell['column'], cell['span'])
                if cell['merge'] == 'continue':
                    if key not in active:
                        raise ValueError('orphan vertical merge')
                    origin = active[key]
                    origin['rows'] += 1
                    next_active[key] = origin
                else:
                    rendered.append(cell)
                    if cell['merge'] == 'restart':
                        next_active[key] = cell
            output.append(rendered)
            active = next_active
        lines = []
        for row in output:
            cells = []
            for c in row:
                attrs = (f' colspan="{c["span"]}"' if c['span'] > 1 else '') + (f' rowspan="{c["rows"]}"' if c['rows'] > 1 else '')
                cells.append('<td' + attrs + '>' + c['html'] + '</td>')
            lines.append('<tr>' + ''.join(cells) + '</tr>')
        return '<table>\n' + '\n'.join(lines) + '\n</table>', row_units

    # A resumed pre-fix attempt keeps the coordinate system in its snapshot;
    # read projections translate it exactly once. New attempts use builtin-v2.
    base = int(source.config_snapshot.get('parser_runtime', {}).get('adapter_version') == 'builtin-v1')
    for index, node in enumerate(body_blocks(body), base):
        locator = {'kind': 'block', 'block_index': index, 'block_kind': 'table' if local(node) == 'tbl' else 'paragraph'}
        try:
            if local(node) == 'tbl':
                rendered, evidence = table(node)
            else:
                raw, rendered = paragraph(node)
                evidence = [raw]
        except (ValueError, TypeError, IndexError):
            segments.append({'locator': locator, 'status': 'failed', 'error_code': 'table_extraction_failed' if local(node) == 'tbl' else 'paragraph_extraction_failed'})
            continue
        if rendered:
            parts.append(rendered)
        units.extend({'text': s, 'locator': locator} for s in evidence if s.strip())
        segments.append({'locator': locator, 'status': 'ok' if any(s.strip() for s in evidence) else 'empty'})
    markdown = '\n\n'.join(parts)
    if not markdown.strip() or not units:
        raise ParserError('invalid_markdown', 'DOCX 没有可用正文')
    if len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '正文超过处理上限')
    return ParsedOutput(markdown=markdown, resources=images.resources, units=units,
        segments=segments + list(images.states.values()), diagnostics=images.diagnostics,
        raw_artifact={'data': source.content, 'extension': 'docx',
            'media_type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'})
