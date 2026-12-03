"""MinerU non-PDF ZIP adapter. Original structures ground Office locations.

No provider page number is inferred from an array position. DOCX blocks and
PPTX slides refer to original OOXML, never to a provider's virtual PDF pages.
Unvalidated provider combinations remain closed in the capability registry.
"""
from collections import Counter
import json
import posixpath
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree as ET

from app.core.parsing_errors import ParserError
from app.processing.chunking.core import normalize_text
from app.processing.normalization.output import ParsedOutput, SourceUnit, ParseSegment
from app.processing.normalization.result import IMAGE_EXTENSIONS, image_is_readable, read_archive, safe_name
from app.processing.normalization.source import align, box, legacy_text


def _archive(data, settings):
    files = read_archive(data, settings)
    names = [name for name in files if PurePosixPath(name).name == 'full.md']
    if not names:
        names = [name for name in files if name.lower().endswith('.md')]
    if len(names) != 1:
        raise ParserError('ambiguous_markdown', '解析产物必须包含一份明确的正文 Markdown')
    name = names[0]
    try:
        markdown = files[name].decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ParserError('invalid_markdown', '解析正文不是有效 UTF-8') from None
    markdown = normalize_text(markdown.replace(chr(0), ''))
    if len(markdown) > settings.parser_max_text_codepoints:
        raise ParserError('invalid_markdown', '解析正文超过处理上限')
    layouts = [name for name in files if name.endswith('content_list.json')]
    if len(layouts) > 1:
        raise ParserError('ambiguous_layout', '解析产物包含多个无法确定归属的来源清单')
    layout = None
    if layouts:
        try:
            layout = json.loads(files[layouts[0]])
            if isinstance(layout, str):
                layout = json.loads(layout)
            if not isinstance(layout, list) or any(not isinstance(item, dict) for item in layout):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            raise ParserError('invalid_layout', '解析来源清单不是支持的内容块列表') from None
    return files, name, markdown, layout


def _text_only(markdown):
    # An image reference alone is not an OCR transcript. Keep actual provider
    # text/table output intact and never turn resource names into recognized text.
    return re.sub(r'!\[[^\]]*\]\([^)]*\)', '', markdown).strip()


def _office_units(source, settings):
    files = read_archive(source.content, settings)
    def xml(name):
        try:
            return ET.fromstring(files[name])
        except (KeyError, ET.ParseError):
            raise ParserError('invalid_layout', '原 Office 结构无法验证') from None
    def local(tag):
        return tag.rsplit('}', 1)[-1]
    def text(element):
        def paragraph_value(paragraph):
            return ''.join(node.text for node in paragraph.iter() if local(node.tag) == 't' and node.text)
        if local(element.tag) == 'p':
            return paragraph_value(element).strip()
        return ' '.join(paragraph_value(node) for node in element.iter() if local(node.tag) == 'p').strip()
    def table_unit(element, locator):
        # A rectangular matrix cannot truthfully describe native merges or
        # nested tables. Keep their literal evidence, explicitly unverifiable.
        complex_structure = any(
            node is not element and local(node.tag) == 'tbl'
            or local(node.tag) in {'gridSpan', 'vMerge', 'hMerge'}
            or any((local(name) in {'gridSpan', 'rowSpan'} and value != '1')
                or (local(name) in {'hMerge', 'vMerge'} and value not in {'0', 'false'})
                for name, value in node.attrib.items())
            for node in element.iter())
        if complex_structure:
            return SourceUnit(text=text(element), locator=locator, source_id='mineru:office:table:unverified')
        grid = next((child for child in element if local(child.tag) == 'tblGrid'), None)
        width = len(grid) if grid is not None else 0
        rows = [child for child in element if local(child.tag) == 'tr']
        if not rows:
            raise ParserError('invalid_layout', '原 Office 表格结构无法验证')
        if grid is None and all(any(local(cell.tag) == 'tc' for cell in row) for row in rows):
            return SourceUnit(text=text(element), locator=locator, source_id='mineru:office:table:unverified')
        if not width:
            raise ParserError('invalid_layout', '原 Office 表格结构无法验证')
        values = []
        for row in rows:
            cells = [cell for cell in row if local(cell.tag) == 'tc']
            if len(cells) != width:
                raise ParserError('invalid_layout', '原 Office 表格结构无法验证')
            values.append('\t'.join(text(cell).replace('\t', ' ').replace('\n', ' ') for cell in cells))
        return SourceUnit(text='\n'.join(values), locator=locator, source_id='mineru:office:table')
    units, segments = [], []
    if source.format == 'docx':
        body = next((node for node in xml('word/document.xml') if local(node.tag) == 'body'), None)
        if body is None:
            raise ParserError('invalid_layout', '原 DOCX 缺少正文结构')
        index = 0
        for node in body:
            if local(node.tag) not in {'p', 'tbl'}:
                continue
            locator = {'kind': 'block', 'block_index': index, 'block_kind': 'table' if local(node.tag) == 'tbl' else 'paragraph'}
            is_table = local(node.tag) == 'tbl'
            unit = table_unit(node, locator) if is_table else SourceUnit(text=text(node), locator=locator)
            value = unit.text.strip()
            segments.append(ParseSegment(locator=locator, status='ok' if value else 'empty'))
            if value:
                units.append(unit)
            index += 1
    else:
        presentation = xml('ppt/presentation.xml')
        relationships = xml('ppt/_rels/presentation.xml.rels')
        ids = {node.attrib.get('Id'): node for node in relationships}
        slides = [node for node in presentation.iter() if local(node.tag) == 'sldId']
        for index, node in enumerate(slides, 1):
            id = next((value for key, value in node.attrib.items() if key.endswith('}id')), None)
            relation = ids.get(id)
            if relation is None or relation.attrib.get('TargetMode') == 'External':
                raise ParserError('invalid_layout', '原 PPTX 幻灯片关系无效')
            target = relation.attrib.get('Target', '')
            path = safe_name(posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'ppt/' + target))
            slide = xml(path)
            if local(slide.tag) != 'sld':
                raise ParserError('invalid_layout', '原 PPTX 幻灯片结构无效')
            locator = {'kind': 'slide', 'slide': index, 'part': 'visible'}
            def visible_blocks(element):
                # Keep literal native cell/row boundaries; shared replay verifies
                # the entire provider matrix, never individual repeated values.
                if local(element.tag) == 'tbl':
                    yield table_unit(element, locator)
                    return
                if local(element.tag) == 'p':
                    yield SourceUnit(text=text(element), locator=locator)
                    return
                for child in element:
                    yield from visible_blocks(child)
            values = [unit for unit in visible_blocks(slide) if unit.text.strip()]
            segments.append(ParseSegment(locator=locator, status='ok' if values else 'empty'))
            units.extend(values)
            rels_path = str(PurePosixPath(path).parent / '_rels' / (PurePosixPath(path).name + '.rels'))
            if rels_path not in files:
                continue
            for note_rel in xml(rels_path):
                if not note_rel.attrib.get('Type', '').endswith('/notesSlide'):
                    continue
                if note_rel.attrib.get('TargetMode') == 'External':
                    raise ParserError('invalid_layout', '原 PPTX 备注关系无效')
                note_target = note_rel.attrib.get('Target', '')
                note_path = safe_name(posixpath.normpath(note_target.lstrip('/') if note_target.startswith('/')
                    else str(PurePosixPath(path).parent / note_target)))
                note_locator = {'kind': 'slide', 'slide': index, 'part': 'notes'}
                # Notes placeholders such as slide numbers are not speaker notes.
                note_values = []
                for shape in xml(note_path).iter():
                    if local(shape.tag) != 'sp':
                        continue
                    placeholders = [part for part in shape.iter() if local(part.tag) == 'ph']
                    if placeholders and not any(part.attrib.get('type') == 'body' for part in placeholders):
                        continue
                    note_values.extend(text(part) for part in shape.iter() if local(part.tag) == 'p' and text(part))
                if note_values:
                    units.extend(SourceUnit(text=value, locator=note_locator) for value in note_values)
                    segments.append(ParseSegment(locator=note_locator, status='ok'))
    if not segments:
        raise ParserError('invalid_layout', '原 Office 没有可定位结构')
    return units, segments


def non_pdf_zip_to_output(data, page_count, settings, *, source, vision_client=None):
    if source.format not in {'png', 'jpg', 'docx', 'pptx'}:
        raise ParserError('unsupported_parser_format', '所选引擎不支持该格式')
    files, markdown_name, markdown, layout = _archive(data, settings)
    resources = {name: value for name, value in files.items() if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS}
    artifacts = {name: value for name, value in files.items() if name not in resources}
    warnings = []
    if any(not image_is_readable(value) for value in resources.values()):
        warnings.append('unreadable_images')
    if source.format in {'png', 'jpg'}:
        if not image_is_readable(source.content):
            raise ParserError('invalid_layout', '原图无法解码')
        resource = safe_name(PurePosixPath(source.filename).name)
        if resource in files and files[resource] != source.content:
            # Keep the original distinguishable from supplier-generated crops.
            resource = safe_name('original/' + resource)
        if resource in files and files[resource] != source.content:
            raise ParserError('artifact_identity_conflict', '解析资源与原图名称冲突')
        resources[resource] = source.content
        artifacts.pop(resource, None)
        locator = {'kind': 'image', 'resource': resource}
        markdown = _text_only(markdown)
        if layout is not None:
            for item in layout:
                if item.get('type') in {'image', 'figure'}:
                    captions = item.get('image_caption', [])
                    if isinstance(captions, str):
                        captions = [captions]
                    if isinstance(captions, list):
                        for caption in captions:
                            recognized = [legacy_text(block) for block in layout if block.get('type') not in {'image', 'figure'}]
                            if isinstance(caption, str) and caption.strip() and not any(caption in value for value in recognized):
                                markdown = markdown.replace(caption, '')
            markdown = markdown.strip()
        units = []
        for index, item in enumerate(layout or []):
            value = legacy_text(item) if item.get('type') not in {'image', 'figure'} else ''
            if value:
                geometry = box(item.get('bbox'), 1000)
                units.append(SourceUnit(text=value, locator={**locator, **({'bbox': geometry} if geometry else {})}, source_id='mineru:image:' + str(index)))
            # Footnotes are provider text independent of an image caption/OCR.
            # Its figure bbox does not locate the note, so bind only the original
            # image. Never add text absent from the actual adopted Markdown.
            for field in ('image_footnote', 'table_footnote'):
                notes = item.get(field, [])
                if isinstance(notes, str):
                    notes = [notes]
                if isinstance(notes, list):
                    for at, note in enumerate(notes):
                        if isinstance(note, str) and note.strip() and note in markdown:
                            units.append(SourceUnit(text=note, locator=locator,
                                source_id=f'mineru:image:{index}:{field}:{at}'))
        if layout is not None and not units:
            # Provider image captions cannot stand in for recognized text.
            markdown = ''
        elif markdown and not units:
            units = [SourceUnit(text=markdown, locator=locator)]
        segments = [ParseSegment(locator=locator, status='ok' if markdown else 'empty')]
    elif source.format in {'docx', 'pptx'}:
        candidates, segments = _office_units(source, settings)
        # Align only unambiguous source text; provider block order and page_idx
        # are not evidence of original Word blocks or PowerPoint slide numbers.
        locations = align(markdown, [unit.alignment_unit() for unit in candidates])
        def locator_key(locator):
            return json.dumps(locator, sort_keys=True)
        # Keep all source candidates for the shared aligner, including repeated
        # text. Removing unmatched candidates can hide an ambiguity on replay.
        # A matched slide heading does not verify the entire slide.
        mapped = {}
        for location in locations:
            key = locator_key(location['locator'])
            mapped[key] = mapped.get(key, 0) + 1
        units = candidates
        expected_counts = Counter(locator_key(unit.locator.model_dump(exclude_none=True)) for unit in candidates)
        unverified_tables = {locator_key(unit.locator.model_dump(exclude_none=True)) for unit in candidates
            if unit.source_id == 'mineru:office:table:unverified'}
        checked = []
        for segment in segments:
            key = locator_key(segment.locator.model_dump(exclude_none=True))
            expected = expected_counts[key]
            if segment.status == 'empty':
                checked.append(segment)
            elif key in unverified_tables and locations:
                checked.append(ParseSegment(locator=segment.locator, status='ok', provider_status='unverified'))
            elif mapped.get(key, 0):
                checked.append(ParseSegment(locator=segment.locator, status='ok',
                    provider_status='unverified' if mapped[key] < expected else 'reported'))
            else:
                checked.append(ParseSegment(locator=segment.locator, status='failed', error_code='invalid_layout'))
        segments = checked
        if len(locations) != len(candidates):
            warnings.append('source_structure_not_reliably_mapped')
    else:
        raise ParserError('unsupported_parser_format', '所选引擎不支持该格式')
    output = ParsedOutput(markdown=markdown, markdown_name=markdown_name, resources=resources, artifacts=artifacts,
        units=units, segments=segments, diagnostics=[], warnings=warnings,
        raw_artifact={'data': data, 'extension': 'zip', 'media_type': 'application/zip'})

    if source.format in {'png', 'jpg'} and source.config_snapshot.get('parser_runtime', {}).get(
            'adapter_version', 'mineru-cloud-v2') == 'mineru-cloud-v2':
        from .figure_ocr import supplement
        return supplement(output, source, layout, settings, client=vision_client)
    return output
