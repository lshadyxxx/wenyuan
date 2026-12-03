"""F5-R4: actual saved MinerU output against frozen approved synthetic OOXML."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.mineru import MinerUEngine
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / 'test-data/chat-upload35/F5/office'
SETTINGS = Settings(_env_file=None)


def frozen(extension):
    records = json.loads((FIXTURES / 'provenance.json').read_text(encoding='utf-8'))['cases'][extension]['files']
    values = {}
    for record in records:
        data = (FIXTURES / record['file']).read_bytes()
        assert len(data) == record['bytes']
        assert hashlib.sha256(data).hexdigest() == record['sha256']
        values[record['file']] = data
    return values[f'original.{extension}'], values[f'{extension}-mineru.zip']


def parse(extension, original, provider):
    source = ParserInput(original, f'original.{extension}', extension, None)
    output = MinerUEngine(SETTINGS).to_output(provider, source)
    assert output.raw_artifact.data == provider
    with ZipFile(BytesIO(provider)) as archive:
        name = next(name for name in archive.namelist() if name.endswith('/full.md') or name == 'full.md')
        assert output.artifacts[name] == archive.read(name)
    replay = deserialize_output(serialize_output(output))
    assert replay == output
    normalized = process_result(replay, None, SETTINGS, lambda name: '/fixtures/' + name)
    return output, normalized


def test_actual_pptx_table_keeps_repeated_amounts_in_original_table_context():
    output, normalized = parse('pptx', *frozen('pptx'))
    tables = [u for u in output.units if 'MAT-005' in u.text]
    assert len(tables) == 1
    assert 'MAT-005	校准服务	1	600.00	600.00' in tables[0].text
    assert tables[0].source_id == 'mineru:office:table'
    assert '合计' in tables[0].text and '51' in tables[0].text and '2514.00' in tables[0].text
    assert tables[0].locator.model_dump(exclude_none=True) == {'kind': 'slide', 'slide': 2, 'part': 'visible'}
    locations = [v for v in normalized['locations'] if v['locator'] == tables[0].locator.model_dump(exclude_none=True)]
    assert any('MAT-001' in normalized['markdown'][v['start']:v['end']]
        and '600.00' in normalized['markdown'][v['start']:v['end']]
        and '2514.00' in normalized['markdown'][v['start']:v['end']] for v in locations)
    assert normalized['parse_outcome'] == 'partially_succeeded'
    assert output.segments[1].provider_status == 'unverified'  # Provider omitted the slide footer.
    assert 'WK-BASIC-001' not in output.markdown

def rewrite_zip(data, updates):
    buffer = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(buffer, 'w') as target:
        for info in source.infolist():
            value = source.read(info.filename)
            change = updates.get(info.filename)
            target.writestr(info.filename, change(value) if callable(change) else change if change is not None else value)
    return buffer.getvalue()


def changed_markdown(data, before, after):
    with ZipFile(BytesIO(data)) as source:
        name = next(name for name in source.namelist() if name.endswith('/full.md') or name == 'full.md')
    def replace(value):
        assert before.encode() in value
        return value.replace(before.encode(), after.encode())
    return rewrite_zip(data, {name: replace})


@pytest.mark.parametrize('before,after', [('600.00', '600.01'), ('2.50', '25.0'), ('85.50', '-85.50'),
    ('<td>0</td>', '<td></td>')])
def test_actual_table_near_miss_or_omitted_cell_is_never_verified(before, after):
    original, provider = frozen('pptx')
    output, normalized = parse('pptx', original, changed_markdown(provider, before, after))
    assert output.outcome == 'partially_succeeded'
    assert not any('MAT-001' in normalized['markdown'][v['start']:v['end']] for v in normalized['locations'])
    assert output.segments[1].provider_status == 'unverified'


def test_original_malformed_table_is_rejected_instead_of_flattened_as_verified():
    original, provider = frozen('pptx')
    from xml.etree import ElementTree as ET
    def malformed(value):
        root = ET.fromstring(value)
        table = next(n for n in root.iter() if n.tag.endswith('}tbl'))
        row = next(n for n in table if n.tag.endswith('}tr'))
        row.remove(next(n for n in row if n.tag.endswith('}tc')))
        return ET.tostring(root)
    original = rewrite_zip(original, {'ppt/slides/slide2.xml': malformed})
    with pytest.raises(ParserError) as caught:
        MinerUEngine(SETTINGS).to_output(provider, ParserInput(original, 'malformed.pptx', 'pptx', None))
    assert caught.value.code == 'invalid_layout'


def test_original_slide_relationship_cannot_point_at_wrong_xml_structure():
    original, provider = frozen('pptx')
    original = rewrite_zip(original, {'ppt/slides/slide2.xml': '<not-a-slide><p><t>采购明细</t></p></not-a-slide>'.encode()})
    with pytest.raises(ParserError) as caught:
        MinerUEngine(SETTINGS).to_output(provider, ParserInput(original, 'malformed.pptx', 'pptx', None))
    assert caught.value.code == 'invalid_layout'


@pytest.mark.parametrize('extension,locator,literal', [
    ('docx', {'kind': 'block', 'block_index': 7, 'block_kind': 'paragraph'},
        '验收标准：温度误差 ≤ 0.50 °C，连续运行时间不少于24小时。'),
    ('docx', {'kind': 'block', 'block_index': 12, 'block_kind': 'paragraph'},
        '设备编号 EQ-003，实测温度23.6 °C，当前状态为待校准。'),
    ('pptx', {'kind': 'slide', 'slide': 1, 'part': 'visible'},
        '验收误差 ≤ 0.50 °C，连续运行不少于24小时。'),
])
def test_actual_provider_math_binds_original_literal_without_rewriting_markdown(extension, locator, literal):
    original, provider = frozen(extension)
    output, normalized = parse(extension, original, provider)
    assert any(u.text == literal and u.locator.model_dump(exclude_none=True) == locator for u in output.units)
    locations = [v for v in normalized['locations'] if v['locator'] == locator]
    assert any(('0.50' if '0.50' in literal else '23.6') in normalized['markdown'][v['start']:v['end']]
        for v in locations)
    assert '$' in output.markdown  # Keep the saved provider representation unchanged.
    assert normalized['parse_outcome'] == 'partially_succeeded'
    if extension == 'docx':
        for block in (3, 11):
            assert next(s for s in output.segments if s.locator.block_index == block).status == 'failed'
    else:
        assert all(s.provider_status == 'unverified' for s in output.segments)


@pytest.mark.parametrize('replacement', [r'$\geq 0.50^{\circ}C$', r'$\leq 0.51^{\circ}C$',
    r'$\leq 050^{\circ}C$', r'$\leq -0.50^{\circ}C$', r'$\leq 0.50C$', r'$\unknown{0.50}C$'])
def test_actual_docx_math_near_misses_do_not_verify_original_comparison(replacement):
    original, provider = frozen('docx')
    provider = changed_markdown(provider, r'$\leq 0.50^{\circ}C$', replacement)
    output, normalized = parse('docx', original, provider)
    assert next(s for s in output.segments if s.locator.block_index == 7).status == 'failed'
    assert not any(v['locator'].get('block_index') == 7 for v in normalized['locations'])


def test_identical_original_blocks_are_not_assigned_by_occurrence_order():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    def duplicate(value):
        root = ET.fromstring(value)
        body = next(n for n in root if n.tag.endswith('}body'))
        body.clear()
        namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        for text in ('唯一锚点正文', '重复金额 600.00', '重复金额 600.00'):
            paragraph = ET.SubElement(body, '{' + namespace + '}p')
            run = ET.SubElement(paragraph, '{' + namespace + '}r')
            ET.SubElement(run, '{' + namespace + '}t').text = text
        return ET.tostring(root)
    original = rewrite_zip(original, {'word/document.xml': duplicate})
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as z:
        z.writestr('full.md', '唯一锚点正文\n\n重复金额 600.00\n\n重复金额 600.00')
    output, normalized = parse('docx', original, buffer.getvalue())
    assert normalized['parse_outcome'] == 'partially_succeeded'
    assert [v['locator']['block_index'] for v in normalized['locations']] == [0]
    assert all(s.status == 'failed' for s in output.segments[1:])


def test_table_cell_boundary_changes_are_not_equivalent_to_original_values():
    original, provider = frozen('pptx')
    provider = changed_markdown(provider, '<td>12</td><td>85.50</td>', '<td>1</td><td>285.50</td>')
    output, normalized = parse('pptx', original, provider)
    assert output.outcome == 'partially_succeeded'
    assert not any('MAT-001' in normalized['markdown'][v['start']:v['end']] for v in normalized['locations'])

def test_original_docx_run_boundaries_do_not_change_literal_decimal_or_sign():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    literal = '误差上限 ≤ -0.50 °C'
    def split_runs(value):
        root = ET.fromstring(value)
        body = next(n for n in root if n.tag.endswith('}body'))
        body.clear()
        namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        paragraph = ET.SubElement(body, '{' + namespace + '}p')
        for text in ('误差上限 ≤ -0', '.', '50 °C'):
            run = ET.SubElement(paragraph, '{' + namespace + '}r')
            ET.SubElement(run, '{' + namespace + '}t').text = text
        return ET.tostring(root)
    original = rewrite_zip(original, {'word/document.xml': split_runs})
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as z:
        z.writestr('full.md', literal)
    output, normalized = parse('docx', original, buffer.getvalue())
    assert output.units[0].text == literal
    assert normalized['parse_outcome'] == 'succeeded'
    assert normalized['locations'][0]['locator']['block_index'] == 0


def test_actual_pptx_temperature_repeated_in_ocr_is_not_assigned_to_visible_text():
    output, normalized = parse('pptx', *frozen('pptx'))
    assert any(u.text == '实测温度 23.6 °C' for u in output.units)
    slide3 = [v for v in normalized['locations'] if v['locator'].get('slide') == 3]
    assert not any('23.6' in normalized['markdown'][v['start']:v['end']] for v in slide3)
    assert output.segments[2].provider_status == 'unverified'

@pytest.mark.parametrize('before,after', [
    ('</tr><tr><td>MAT-002', '</tr><tr><td></td><td>MAT-002'),
    ('<td>12</td><td>85.50</td>', '<td>1285.50</td><td></td>'),
    ('<td>600.00</td><td>600.00</td>', '<td>600.00</td>'),
])
def test_provider_table_shape_changes_do_not_verify_original_matrix(before, after):
    original, provider = frozen('pptx')
    output, normalized = parse('pptx', original, changed_markdown(provider, before, after))
    assert output.outcome == 'partially_succeeded'
    assert not any('MAT-001' in normalized['markdown'][v['start']:v['end']] for v in normalized['locations'])


def test_actual_docx_table_preserves_original_empty_cells_and_literal_units():
    output, normalized = parse('docx', *frozen('docx'))
    table = next(u for u in output.units if u.locator.block_kind == 'table')
    assert table.source_id == 'mineru:office:table'
    assert 'MAT-004	备用标签	0	2.50	0.00	' in table.text
    assert 'MAT-005	校准服务	1	600.00	600.00	' in table.text
    location = next(v for v in normalized['locations'] if v['locator'].get('block_index') == 4)
    assert 'MAT-005' in normalized['markdown'][location['start']:location['end']]
    assert output.reported_pages is None and normalized['page_states'] == []

def test_omitted_original_speaker_notes_remain_failed_without_markdown_insertion():
    original, provider = frozen('pptx')
    from xml.etree import ElementTree as ET
    def add_notes(value):
        root = ET.fromstring(value)
        ET.SubElement(root, '{http://schemas.openxmlformats.org/package/2006/relationships}Relationship', {
            'Id': 'f5SyntheticNotes',
            'Type': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide',
            'Target': '../notesSlides/f5notes.xml'})
        return ET.tostring(root)
    buffer = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(buffer, 'w') as target:
        for name in source.namelist():
            value = source.read(name)
            if name == 'ppt/slides/_rels/slide1.xml.rels':
                value = add_notes(value)
            target.writestr(name, value)
        target.writestr('ppt/notesSlides/f5notes.xml',
            '<p:notes xmlns:p="urn:p" xmlns:a="urn:a"><p:sp><p:ph type="body"/>'
            '<a:p><a:r><a:t>备注原文：仅负责人确认后复测。</a:t></a:r></a:p></p:sp></p:notes>')
    output, normalized = parse('pptx', buffer.getvalue(), provider)
    notes = next(s for s in output.segments if s.locator.part == 'notes')
    assert notes.locator.slide == 1 and notes.status == 'failed'
    assert '备注原文：仅负责人确认后复测。' not in output.markdown
    assert any(u.text == '备注原文：仅负责人确认后复测。' for u in output.units)
    assert not any(v['locator'].get('part') == 'notes' for v in normalized['locations'])
    assert normalized['parse_outcome'] == 'partially_succeeded'

@pytest.mark.parametrize('extension', ['docx', 'pptx'])
def test_original_native_merge_stays_partial_even_if_flat_text_matches(extension):
    original, provider = frozen(extension)
    from xml.etree import ElementTree as ET
    def merge(value):
        root = ET.fromstring(value)
        table = next(n for n in root.iter() if n.tag.endswith('}tbl'))
        cell = next(n for n in table.iter() if n.tag.endswith('}tc'))
        if extension == 'docx':
            properties = next(n for n in cell if n.tag.endswith('}tcPr'))
            ET.SubElement(properties, '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}gridSpan',
                {'{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val': '2'})
        else:
            cell.set('gridSpan', '2')
        return ET.tostring(root)
    name = 'word/document.xml' if extension == 'docx' else 'ppt/slides/slide2.xml'
    original = rewrite_zip(original, {name: merge})
    output, normalized = parse(extension, original, provider)
    table = next(u for u in output.units if 'MAT-005' in u.text)
    assert table.source_id == 'mineru:office:table:unverified'
    assert '600.00' in table.text
    assert not any('MAT-001' in normalized['markdown'][v['start']:v['end']] for v in normalized['locations'])
    assert normalized['parse_outcome'] == 'partially_succeeded'

@pytest.mark.parametrize('attribute,value', [('hMerge', '1'), ('vMerge', '1'), ('rowSpan', '2')])
def test_original_pptx_merge_flags_never_claim_rectangular_table(attribute, value):
    original, provider = frozen('pptx')
    from xml.etree import ElementTree as ET
    def merge(content):
        root = ET.fromstring(content)
        next(n for n in root.iter() if n.tag.endswith('}tc')).set(attribute, value)
        return ET.tostring(root)
    output, normalized = parse('pptx', rewrite_zip(original, {'ppt/slides/slide2.xml': merge}), provider)
    table = next(u for u in output.units if 'MAT-005' in u.text)
    assert table.source_id == 'mineru:office:table:unverified'
    assert not any('MAT-001' in normalized['markdown'][v['start']:v['end']] for v in normalized['locations'])


def test_empty_original_docx_table_is_empty_instead_of_unverified_body():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    def empty(content):
        root = ET.fromstring(content)
        table = next(n for n in root.iter() if n.tag.endswith('}tbl'))
        for node in table.iter():
            if node.tag.endswith('}t'):
                node.text = ''
        return ET.tostring(root)
    output, normalized = parse('docx', rewrite_zip(original, {'word/document.xml': empty}), provider)
    table_segment = next(s for s in output.segments if s.locator.block_kind == 'table')
    assert table_segment.status == 'empty'
    assert not any(u.locator.block_kind == 'table' for u in output.units)

def test_original_nested_table_retains_literal_evidence_but_never_flat_maps():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    def nest(value):
        root = ET.fromstring(value)
        table = next(n for n in root.iter() if n.tag.endswith('}tbl'))
        cell = next(n for n in table.iter() if n.tag.endswith('}tc'))
        ET.SubElement(cell, '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tbl')
        return ET.tostring(root)
    output, normalized = parse('docx', rewrite_zip(original, {'word/document.xml': nest}), provider)
    table = next(u for u in output.units if u.locator.block_kind == 'table')
    assert table.source_id == 'mineru:office:table:unverified'
    assert 'MAT-005' in table.text and '600.00' in table.text
    segment = next(s for s in output.segments if s.locator.block_kind == 'table')
    assert segment.status == 'ok' and segment.provider_status == 'unverified'
    assert not any(v['locator'].get('block_index') == 4 for v in normalized['locations'])
    assert normalized['parse_outcome'] == 'partially_succeeded'

def test_missing_native_grid_keeps_literal_table_only_as_partial_unverified_segment():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    def remove_grid(value):
        root = ET.fromstring(value)
        table = next(n for n in root.iter() if n.tag.endswith('}tbl'))
        table.remove(next(n for n in table if n.tag.endswith('}tblGrid')))
        return ET.tostring(root)
    output, normalized = parse('docx', rewrite_zip(original, {'word/document.xml': remove_grid}), provider)
    table = next(u for u in output.units if u.locator.block_kind == 'table')
    segment = next(s for s in output.segments if s.locator.block_kind == 'table')
    assert 'MAT-005' in table.text and table.source_id == 'mineru:office:table:unverified'
    assert segment.status == 'ok' and segment.provider_status == 'unverified'
    assert not any(v['locator'].get('block_index') == 4 for v in normalized['locations'])
    assert normalized['parse_outcome'] == 'partially_succeeded'

def test_only_unverified_table_never_makes_document_successful():
    original, provider = frozen('docx')
    from xml.etree import ElementTree as ET
    def table_only(value):
        root = ET.fromstring(value)
        body = next(n for n in root if n.tag.endswith('}body'))
        table = next(n for n in body if n.tag.endswith('}tbl'))
        table.remove(next(n for n in table if n.tag.endswith('}tblGrid')))
        body.clear()
        body.append(table)
        return ET.tostring(root)
    original = rewrite_zip(original, {'word/document.xml': table_only})
    output = MinerUEngine(SETTINGS).to_output(provider, ParserInput(original, 'only-table.docx', 'docx', None))
    assert output.units[0].source_id == 'mineru:office:table:unverified'
    assert output.outcome == 'failed' and output.segments[0].status == 'failed'
    with pytest.raises(ParserError) as caught:
        process_result(output, None, SETTINGS, lambda name: '/fixtures/' + name)
    assert caught.value.code == 'invalid_layout'
