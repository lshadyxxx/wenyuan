"""Inert OOXML reading copies. Never save via openpyxl or evaluate formulas."""
from dataclasses import replace
import hashlib
from io import BytesIO
import posixpath
import re
from zipfile import ZIP_DEFLATED, ZipFile
from xml.etree.ElementTree import tostring

from app.core.parsing_errors import ParserError
from app.processing.formats.probes.extended_office import xml, package, target, REL
from .common import Builder, MEDIA, VERSION, checked, finding, finish, limits

MODERN = {'docm': 'docx', 'xlsm': 'xlsx', 'pptm': 'pptx'}
MAIN = {'docx': 'word/document.xml', 'xlsx': 'xl/workbook.xml', 'pptx': 'ppt/presentation.xml'}
TYPES = {'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml',
         'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml',
         'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml'}
DANGEROUS = ('vbaproject', 'vbadata', 'activex', 'oleobject', 'embeddedpackage', '/package',
             'externallink', 'connections', 'querytable', 'calcchain', 'attachedtemplate', 'afchunk', 'customui', 'control', 'webextension')
UNSAFE_NODES = {'OLEObject', 'oleObj', 'object', 'control', 'controls', 'altChunk',
                'attachedTemplate', 'externalReferences', 'externalReference', 'webExtensions',
                'fldSimple', 'instrText', 'hlinkClick', 'hlinkHover', 'DDE', 'ddeLink', 'ddeLinks'}


def sanitize(data, modern, settings):
    files = package(data, limits(settings))
    main = MAIN[modern]
    if main not in files:
        raise ParserError('invalid_layout', 'Office 主文档缺失')
    removed = set()
    for name in files:
        low = name.lower()
        ext = low.rsplit('.', 1)[-1]
        if (any(s in low for s in ('vbaproject', 'vbadata', '/activex/', '/embeddings/',
                                    '/externallinks/', '/querytables/', '/macrosheets/', '/dialogsheets/', 'customui/', '/webextensions/'))
                or low in {'xl/connections.xml', 'xl/calcchain.xml'}
                or ext in {'bin', 'exe', 'dll', 'com', 'js', 'vbs', 'svg', 'emf', 'wmf'}):
            removed.add(name)
    spreadsheet_ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    changed = len(removed)
    updates = {}
    removed_ids = {}
    for name, content in files.items():
        if name in removed or not name.endswith('.rels'):
            continue
        root = xml(content)
        if root.tag != REL + 'Relationships':
            raise ParserError('invalid_layout', 'Office 关系类型无效')
        base = '' if name == '_rels/.rels' else posixpath.join(posixpath.dirname(posixpath.dirname(name)), posixpath.basename(name)[:-5])
        ids = set()
        for rel in list(root):
            rid = rel.get('Id')
            if not rid or rid in ids:
                raise ParserError('invalid_layout', 'Office 关系标识无效')
            ids.add(rid)
            kind = rel.get('Type', '').lower()
            external = rel.get('TargetMode', 'Internal') != 'Internal'
            unsafe = external or any(s in kind for s in DANGEROUS)
            if not unsafe:
                try:
                    member = target(base, rel.get('Target', ''))
                    unsafe = member in removed
                except Exception:
                    unsafe = True
            # The structural root cannot be external or silently removed.
            if unsafe and (kind.endswith('/officedocument') or kind.endswith('/worksheet')
                           or kind.endswith('/slide') or kind.endswith('/notesslide')):
                if external:
                    raise ParserError('invalid_layout', '拒绝外部 Office 结构关系')
            if unsafe:
                root.remove(rel)
                removed_ids.setdefault(base, set()).add(rid)
                changed += 1
        updates[name] = tostring(root, encoding='utf-8', xml_declaration=True)
    for name, content in files.items():
        if name in removed or not name.endswith('.xml'):
            continue
        root = xml(content)
        dirty = False
        if modern == 'xlsx':
            # Preserve cached value/types and formula identity in the inert copy.
            # Empty f keeps missing-cache diagnostics without an executable action.
            for node in root.iter(spreadsheet_ns + 'f'):
                expression = node.text or ''
                if (any(c in expression for c in ('[', ']', '|'))
                        or re.search(r'(?i)(?:https?|ftp|file):|(?:WEBSERVICE|HYPERLINK|RTD|DDE|CALL|REGISTER(?:[.]ID)?)[ ]*[(]', expression)):
                    node.text = None
                    node.attrib.clear()
                    dirty = True
                    changed += 1
            for parent in list(root.iter()):
                for node in list(parent):
                    if node.tag in {spreadsheet_ns + 'definedNames', spreadsheet_ns + 'externalData'}:
                        parent.remove(node)
                        dirty = True
                        changed += 1
            if name == 'xl/workbook.xml':
                calc = root.find(spreadsheet_ns + 'calcPr')
                if calc is None:
                    from xml.etree.ElementTree import SubElement
                    calc = SubElement(root, spreadsheet_ns + 'calcPr')
                calc.set('calcMode', 'manual')
                calc.set('fullCalcOnLoad', '0')
                calc.set('forceFullCalc', '0')
                dirty = True
        if name == '[Content_Types].xml':
            for node in list(root):
                part = node.get('PartName', '').lstrip('/')
                if part in removed or any(s in node.get('ContentType', '').lower() for s in ('vbaproject', 'activex', 'oleobject')):
                    root.remove(node)
                    changed += 1
                    dirty = True
                elif node.get('PartName') == '/' + main:
                    node.set('ContentType', TYPES[modern])
                    dirty = True
        for parent in list(root.iter()):
            for attr, value in list(parent.attrib.items()):
                if (attr.startswith('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}')
                        and value in removed_ids.get(name, set())):
                    del parent.attrib[attr]
                    dirty = True
            for node in list(parent):
                if node.tag.rsplit('}', 1)[-1] in UNSAFE_NODES:
                    # Field instruction/automatic actions omitted; static sibling
                    # field-result text is retained and never recalculated.
                    parent.remove(node)
                    changed += 1
                    dirty = True
        if dirty:
            updates[name] = tostring(root, encoding='utf-8', xml_declaration=True)
    result = BytesIO()
    with ZipFile(result, 'w', ZIP_DEFLATED) as archive:
        for name in sorted(files):
            if name not in removed:
                archive.writestr(name, updates.get(name, files[name]))
    if len(result.getvalue()) > settings.parser_max_zip_bytes:
        raise ParserError('archive_budget_exceeded', 'Office 读取副本超过预算')
    return result.getvalue(), changed


def slides(source, settings):
    files = package(source.content, limits(settings))
    from app.processing.engines.markitdown.pptx import target_path, rels_path, notes_text, P, A, R
    main = 'ppt/presentation.xml'
    root = xml(files[main])
    ids = root.find(P + 'sldIdLst')
    relations = {n.get('Id'): n for n in xml(files[rels_path(main)])}
    result = Builder(source, settings)
    if ids is None:
        raise ParserError('invalid_layout', '幻灯片索引缺失')
    for index, node in enumerate(ids, 1):
        loc = {'kind': 'slide', 'slide': index, 'part': 'visible'}
        notes_loc = {'kind': 'slide', 'slide': index, 'part': 'notes'}
        try:
            rel = relations[node.attrib[R + 'id']]
            if rel.get('TargetMode', 'Internal') != 'Internal' or not rel.get('Type', '').endswith('/slide'):
                raise ValueError('external slide')
            path = target_path(main, rel.attrib['Target'])
            page = xml(files[path])
            if page.tag != P + 'sld':
                raise ValueError('wrong slide root')
            paras = []
            for para in page.iter(A + 'p'):
                pieces = []
                for part in para.iter():
                    if part.tag == A + 't':
                        pieces.append(part.text or '')
                    elif part.tag in {A + 'br', A + 'tab'}:
                        pieces.append(' ')
                if ''.join(pieces).strip():
                    paras.append(''.join(pieces))
            value = '\n'.join(paras)
            unsupported = any(n.tag.rsplit('}', 1)[-1] in {'pic', 'graphicFrame', 'oleObj'}
                              for n in page.iter())
            result.add(value, loc, 'resource_missing' if unsupported else None)
            if page.get('show', '1') in {'0', 'false'}:
                result.diagnostics.append(finding('hidden_region', '照常提取隐藏幻灯片', loc, slide_hidden=True))
            try:
                notes = notes_text(files, path)
                result.add(notes, notes_loc)
                if notes:
                    result.diagnostics.append(finding('coverage_limited', '演讲者备注独立提取；派生结构不保证原件备注版面精度', notes_loc, notes_separate=True))
            except Exception:
                result.add('', notes_loc, 'parser_local_failed')
        except ParserError:
            raise
        except Exception:
            result.add('', loc, 'parser_local_failed')
            result.add('', notes_loc, 'parser_local_failed')
    return result.output()


def read_modern(source, settings):
    if source.format == 'docx':
        from ..docx import parse
        try:
            return parse(source, settings)
        except ParserError as error:
            if error.code != 'invalid_markdown' or '没有可用正文' not in error.message:
                raise
            result = Builder(source, settings)
            result.add('', {'kind': 'block', 'block_index': 0, 'block_kind': 'paragraph'})
            return result.output()
    if source.format == 'xlsx':
        from ..xlsx import parse
        return parse(source, settings)
    return slides(source, settings)


def parse(source, settings):
    checked(source, settings)
    modern = MODERN[source.format]
    data, removed = sanitize(source.content, modern, settings)
    output = read_modern(replace(source, content=data, filename='reading.' + modern, format=modern), settings)
    output.diagnostics.append(finding('conversion_applied', '已生成无执行内容的 Office 读取副本；原件字节已保留',
                                      derived_structure_only=True, recalculated=False))
    output.diagnostics.append(finding('coverage_limited', '读取副本仅提供派生结构定位；宏、字段动作及复杂对象不执行', original_layout_verified=False))
    if removed:
        output.diagnostics.append(finding('safety_content_omitted', '已移除宏、嵌入执行内容与外部关系', removed_items=removed, external_fetch=False))
    name = 'derived/' + hashlib.sha256(data).hexdigest() + '.' + modern
    return finish(output, source, settings, derived={name: (MEDIA[modern], data)},
                  metadata={'adapter': VERSION, 'removed_items': removed, 'recalculated': False})
