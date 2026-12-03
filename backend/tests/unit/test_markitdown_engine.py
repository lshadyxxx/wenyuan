"""Real MarkItDown regression evidence, without network/model services."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.markitdown import MarkItDownEngine, common, pptx
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.formats import combination

ROOT = Path(__file__).resolve().parents[3] / 'test-data'
SAMPLES = {
    'pptx': 'pptx/02-speaker-notes.pptx', 'pdf': 'pdf/01-table-parsing-text.pdf',
    'docx': 'docx/01-equipment-record.docx', 'xlsx': 'xlsx/01-procurement-items.xlsx',
    'csv': 'csv/01-procurement-items.csv', 'markdown': 'md/01-equipment-record.md',
}


def parse(format='pptx', *, name=None, data=None, options=None, settings=None):
    path = ROOT / (name or SAMPLES[format])
    settings = settings or Settings(_env_file=None)
    source = ParserInput(path.read_bytes() if data is None else data, path.name, format,
                         5 if format == 'pdf' else None, options or {})
    return MarkItDownEngine(settings).parse(source)


def test_actual_upstream_notes_output_and_fixture_integrity():
    from markitdown import MarkItDown, StreamInfo
    engine = MarkItDown(enable_plugins=False)
    original = ROOT / 'pptx/01-equipment-briefing.pptx'
    new = ROOT / SAMPLES['pptx']
    with ZipFile(original) as archive:
        notes = [n for n in archive.namelist() if n.startswith('ppt/notesSlides/notesSlide') and n.endswith('.xml')]
        assert len(notes) == 3
        for name in notes:
            assert not any(node.text and node.text.strip() for node in pptx.xml(archive.read(name)).iter(pptx.A + 't'))
    text = engine.convert_stream(BytesIO(original.read_bytes()), stream_info=StreamInfo(extension='.pptx')).markdown
    assert '### Notes:' not in text
    text = engine.convert_stream(BytesIO(new.read_bytes()), stream_info=StreamInfo(extension='.pptx')).markdown
    assert text.count('### Notes:') == 2
    assert 'EN4-NOTES-001' in text and 'EN4-NOTES-003' in text
    record = next(f for f in json.loads((ROOT / 'expected/fixtures-manifest.json').read_text(encoding='utf-8'))['files'] if f['path'] == SAMPLES['pptx'])
    assert record['bytes'] == new.stat().st_size
    assert record['sha256'] == hashlib.sha256(new.read_bytes()).hexdigest()


def test_notes_are_distinct_labeled_and_images_are_stored():
    out = parse()
    notes = [u for u in out.units if u.locator.part == 'notes']
    assert {u.locator.slide for u in notes} == {1, 3}
    assert all('演讲者备注' in u.text or 'EN4-NOTES-' in u.text for u in notes)
    assert not any('EN4-NOTES-' in u.text for u in out.units if u.locator.part == 'visible')
    assert out.markdown.count('EN4-NOTES-001') == out.markdown.count('EN4-NOTES-003') == 1
    assert 'data:image' not in out.markdown and len(out.resources) == 1
    assert next(iter(out.resources.values())) == (ROOT / 'png/01-equipment-inspection.png').read_bytes()
    assert out.outcome == 'succeeded'
    parsed = process_result(out, None, Settings(_env_file=None), lambda name: '/private/' + name)
    mapped = {(v['locator']['slide'], v['locator']['part']) for v in parsed['locations']}
    assert mapped == {(1, 'visible'), (2, 'visible'), (3, 'visible'), (1, 'notes'), (3, 'notes')}
    assert all(r['state'] == 'stored' for r in parsed['resources'])
    assert any(v['locator']['slide'] == 3 for v in parsed['resources'][0]['source_locations'])
    assert deserialize_output(serialize_output(out)) == out


def test_empty_notes_do_not_generate_content():
    out = parse(name='pptx/01-equipment-briefing.pptx')
    assert not any(u.locator.part == 'notes' for u in out.units)
    assert '演讲者备注' not in out.markdown
    assert [s.status for s in out.segments if s.locator.part == 'notes'] == ['empty'] * 3


def test_missing_upstream_notes_are_supplemented_without_duplication(monkeypatch):
    real = pptx.convert
    def omit_notes(data, format):
        text = real(data, format)
        return text.split('### Notes:', 1)[0].strip()
    monkeypatch.setattr(pptx, 'convert', omit_notes)
    out = parse()
    assert out.markdown.count('EN4-NOTES-001') == out.markdown.count('EN4-NOTES-003') == 1
    assert {u.locator.slide for u in out.units if u.locator.part == 'notes'} == {1, 3}


def test_single_slide_conversion_failure_keeps_success_and_notes(monkeypatch):
    real = pptx.convert
    def fail_second(data, format):
        with ZipFile(BytesIO(data)) as archive:
            root = pptx.xml(archive.read('ppt/presentation.xml'))
            if root.find(pptx.P + 'sldIdLst')[0].get('id') == '257':
                raise RuntimeError('secret failed slide')
        return real(data, format)
    monkeypatch.setattr(pptx, 'convert', fail_second)
    out = parse()
    assert out.outcome == 'partially_succeeded'
    failed = [s for s in out.segments if s.status == 'failed']
    assert [(s.locator.slide, s.locator.part, s.error_code) for s in failed] == [(2, 'visible', 'parser_local_failed')]
    assert 'EN4-NOTES-001' in out.markdown and 'secret' not in out.model_dump_json(exclude={'resources'})


def test_missing_notes_part_is_reported_without_losing_visible_slide():
    settings = Settings(_env_file=None)
    files = common.archive_files((ROOT / SAMPLES['pptx']).read_bytes(), settings)
    del files['ppt/notesSlides/notesSlide1.xml']
    out = parse(data=common.package(files, {}))
    assert out.outcome == 'partially_succeeded'
    assert any(s.locator.slide == 1 and s.locator.part == 'visible' and s.status == 'ok' for s in out.segments)
    assert any(s.locator.slide == 1 and s.locator.part == 'notes' and s.status == 'failed' for s in out.segments)
    assert 'EN4-NOTES-001' not in out.markdown


@pytest.mark.parametrize('format,kind', [('pdf', 'page'), ('docx', 'block'), ('xlsx', 'sheet_row'), ('csv', 'sheet_row'), ('markdown', 'line')])
def test_real_non_default_handlers_are_replayable_and_mapped(format, kind):
    out = parse(format)
    assert out.outcome == 'succeeded'
    assert out.units and all(u.locator.kind == kind for u in out.units)
    parsed = process_result(out, 5 if format == 'pdf' else None, Settings(_env_file=None), lambda name: '/private/' + name)
    assert parsed['locations'] and all((v.get('locator') or {'kind': 'page'})['kind'] == kind for v in parsed['locations'])
    assert deserialize_output(serialize_output(out)) == out
    if format == 'xlsx':
        assert '00123' in out.markdown and '2514.00' in out.markdown
        assert {u.locator.sheet for u in out.units} == {'物料明细', '字段类型'}
    elif format == 'pdf':
        assert {s.locator.page for s in out.segments} == set(range(1, 6))
        assert '15366.00' in out.markdown.replace(',', '') and 'A001' in out.markdown
    elif format == 'docx':
        assert '2514.00' in out.markdown and out.resources


def test_xlsx_cached_formulas_hidden_regions_and_no_formula_leak():
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '公开'
    sheet.append(['名称', '结果'])
    sheet.append(['公式', '=1+2'])
    sheet.append(['编号', 123])
    sheet['B3'].number_format = '00000'
    sheet.row_dimensions[3].hidden = True
    sheet.column_dimensions['B'].hidden = True
    hidden = workbook.create_sheet('隐藏')
    hidden.sheet_state = 'hidden'
    hidden.append(['名称', '内容'])
    hidden.append(['保留', '隐藏文字'])
    stream = BytesIO(); workbook.save(stream); workbook.close()
    out = parse('xlsx', data=stream.getvalue())
    assert '=1+2' not in out.markdown and '00123' in out.markdown and '隐藏文字' in out.markdown
    assert any(d.code == 'formula_cache_missing' and d.details['cell'] == 'B2' for d in out.diagnostics)
    assert any(d.code == 'hidden_region' for d in out.diagnostics)
    assert any(u.locator.sheet == '隐藏' and u.locator.hidden for u in out.units)


def test_csv_multiline_fields_keep_logical_row_and_utf8_bom():
    out = parse('csv', data='\ufeff编号,说明\r\n00123,"第一行\n第二行"\r\n'.encode('utf-8'))
    assert '00123' in out.markdown and '第二行' in out.markdown and '\ufeff' not in out.markdown
    assert [u.locator.row for u in out.units] == [1, 2]
    assert out.diagnostics[0].details == {'encoding': 'utf-8-sig', 'source': 'bom'}


def test_encoding_fallback_is_explicit_and_invalid_text_is_rejected():
    out = parse('markdown', data='# 中文标题\n这是正文。'.encode('gb18030'))
    assert '这是正文' in out.markdown
    assert out.diagnostics[0].code == 'encoding_fallback'
    with pytest.raises(ParserError):
        parse('markdown', data=b'\x00\x01')


def test_missing_dependency_disables_capability_without_switch(monkeypatch):
    real = common.importlib.import_module
    def unavailable(name):
        if name == 'pptx': raise ImportError('not installed')
        return real(name)
    monkeypatch.setattr(common.importlib, 'import_module', unavailable)
    engine = MarkItDownEngine(Settings(_env_file=None))
    assert engine.check_available() and not combination('pptx', 'markitdown', engine.settings).available
    assert combination('pptx', 'markitdown', engine.settings).verified


def test_archive_budget_and_invalid_structure_fail_closed():
    with pytest.raises(ParserError) as caught:
        parse(settings=Settings(_env_file=None, parser_max_expanded_bytes=1024))
    assert caught.value.code == 'archive_budget_exceeded'
    with pytest.raises((ParserError, ValueError)):
        parse(data=b'not a presentation')

def test_presentation_order_controls_slide_locators_not_part_filenames():
    settings = Settings(_env_file=None)
    files = common.archive_files((ROOT / SAMPLES['pptx']).read_bytes(), settings)
    root = pptx.xml(files['ppt/presentation.xml'])
    ids = root.find(pptx.P + 'sldIdLst')
    first, second, third = list(ids)
    ids.remove(first); ids.append(first)
    out = parse(data=common.package(files, {'ppt/presentation.xml': pptx.xml_bytes(root)}))
    notes = [(u.locator.slide, u.text) for u in out.units if u.locator.part == 'notes']
    assert any(index == 2 and 'EN4-NOTES-003' in text for index, text in notes)
    assert any(index == 3 and 'EN4-NOTES-001' in text for index, text in notes)
    assert not any(index == 1 for index, _ in notes)


def test_blank_slide_with_no_notes_is_empty_and_all_empty_output_is_failed():
    from pptx import Presentation
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[6])
    stream = BytesIO(); presentation.save(stream)
    out = parse(data=stream.getvalue())
    assert out.outcome == 'failed' and not out.markdown and not out.units
    assert [(s.locator.part, s.status) for s in out.segments] == [('visible', 'empty'), ('notes', 'empty')]
    with pytest.raises(ParserError):
        process_result(out, None, Settings(_env_file=None), lambda name: '/private/' + name)
