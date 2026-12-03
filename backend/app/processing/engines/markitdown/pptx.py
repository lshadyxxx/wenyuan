"""PPTX slide isolation and notes locators, preserving the presentation order."""
import posixpath
from urllib.parse import unquote, urlsplit

from app.core.parsing_errors import ParserError
from .common import OutputBuilder, archive_files, convert, package, xml, xml_bytes

P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def rels_path(name):
    folder, base = posixpath.split(name)
    return posixpath.join(folder, '_rels', base + '.rels')


def target_path(base, target):
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or '\\' in target:
        raise ValueError('external or unsafe OOXML target')
    decoded = unquote(parsed.path)
    name = posixpath.normpath(decoded.lstrip('/') if decoded.startswith('/') else
                             posixpath.join(posixpath.dirname(base), decoded))
    if name in {'', '.', '..'} or name.startswith('../') or '\\' in name:
        raise ValueError('unsafe OOXML target')
    return name


def notes_text(files, slide_path):
    rels = xml(files.get(rels_path(slide_path), b'<Relationships/>'))
    relation = next((r for r in rels if r.get('Type', '').endswith('/notesSlide')), None)
    if relation is None:
        return ''
    if relation.get('TargetMode', 'Internal') != 'Internal':
        raise ValueError('external notes')
    root = xml(files[target_path(slide_path, relation.attrib['Target'])])
    paragraphs = []
    # Exclude slide-number, header/footer and slide-image placeholders.
    for shape in root.iter(P + 'sp'):
        placeholder = shape.find('.//' + P + 'ph')
        if placeholder is None or placeholder.get('type') != 'body':
            continue
        for para in shape.iter(A + 'p'):
            pieces = []
            for node in para.iter():
                if node.tag == A + 't': pieces.append(node.text or '')
                elif node.tag == A + 'br': pieces.append('\v')
                elif node.tag == A + 'tab': pieces.append('\t')
            paragraphs.append(''.join(pieces))
    return '\n'.join(paragraphs).strip()


def one_slide(files, slide_id, slide_path, *, without_notes=False):
    main = 'ppt/presentation.xml'
    presentation = xml(files[main])
    ids = presentation.find(P + 'sldIdLst')
    for node in list(ids):
        if node.get(R + 'id') != slide_id:
            ids.remove(node)
    rel_name = rels_path(main)
    rels = xml(files[rel_name])
    for relation in list(rels):
        if relation.get('Type', '').endswith('/slide') and relation.get('Id') != slide_id:
            rels.remove(relation)
    replacements = {main: xml_bytes(presentation), rel_name: xml_bytes(rels)}
    if without_notes and rels_path(slide_path) in files:
        slide_rels = xml(files[rels_path(slide_path)])
        for relation in list(slide_rels):
            if relation.get('Type', '').endswith('/notesSlide'):
                slide_rels.remove(relation)
        replacements[rels_path(slide_path)] = xml_bytes(slide_rels)
    return package(files, replacements)


def parse_pptx(source, settings):
    files = archive_files(source.content, settings)
    try:
        main = 'ppt/presentation.xml'
        presentation = xml(files[main])
        ids = presentation.find(P + 'sldIdLst')
        relationships = {r.attrib['Id']: r for r in xml(files[rels_path(main)])}
        slides = list(ids)
        if not slides:
            raise ValueError('no slides')
    except Exception as exc:
        raise ParserError('invalid_layout', '无法验证演示文稿结构') from exc
    result = OutputBuilder('pptx', settings)
    for index, node in enumerate(slides, 1):
        visible = {'kind': 'slide', 'slide': index, 'part': 'visible'}
        notes_loc = {'kind': 'slide', 'slide': index, 'part': 'notes'}
        try:
            slide_id = node.attrib[R + 'id']
            relation = relationships[slide_id]
            if relation.get('TargetMode', 'Internal') != 'Internal' or not relation.get('Type', '').endswith('/slide'):
                raise ValueError('invalid slide relationship')
            path = target_path(main, relation.attrib['Target'])
            xml(files[path])
        except Exception:
            result.failed(visible)
            result.failed(notes_loc)
            continue
        try:
            notes = notes_text(files, path)
        except Exception:
            notes = None
        try:
            raw = convert(one_slide(files, slide_id, path, without_notes=notes is None), 'pptx')
            text = raw
            # Use the native notes when the suffix is unambiguous. The OOXML
            # body also provides a fallback for upstream versions omitting notes.
            suffix = '### Notes:\n' + notes if notes else None
            if suffix and text.endswith(suffix):
                text = text[:-len(suffix)].rstrip()
            elif notes:
                text = convert(one_slide(files, slide_id, path, without_notes=True), 'pptx')
            # The one-slide package is numbered 1 by upstream; locators retain
            # the original presentation index, never a guessed filename number.
            text = text.removeprefix('<!-- Slide number: 1 -->').strip()
            result.add(text, visible, title=f'# 幻灯片 {index}', raw=raw)
        except ParserError:
            raise
        except Exception:
            result.failed(visible)
        if notes is None:
            result.failed(notes_loc)
        else:
            result.add(notes, notes_loc, title=f'## 幻灯片 {index} · 演讲者备注')
    return result.finish()
