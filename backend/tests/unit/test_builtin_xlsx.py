"""EN-3 real openpyxl regression samples, including caches and hidden regions."""
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin import xlsx
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result

FIXTURE = Path(__file__).resolve().parents[3] / 'test-data/xlsx/01-procurement-items.xlsx'


def workbook(rows, *, change=None):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    if change:
        change(book)
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def patch(data, name, transform):
    stream = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(stream, 'w', ZIP_DEFLATED) as target:
        for entry in source.infolist():
            value = source.read(entry.filename)
            target.writestr(entry, transform(value) if entry.filename == name else value)
    return stream.getvalue()


def parse(data=None, header=False, settings=None):
    return xlsx.parse(ParserInput(FIXTURE.read_bytes() if data is None else data,
        'sample.xlsx', 'xlsx', None, {'xlsx_first_row_as_header': header}), settings or Settings(_env_file=None))


def test_real_fixture_expected_values_locations_and_lossless_replay():
    output = parse()
    assert output.outcome == 'succeeded'
    for value in ('MAT-001', 'MAT-005', '2514.00', '51', '00123', 'FALSE', '2026-10-25', 'N/A'):
        assert value in output.markdown
    assert {u.locator.sheet for u in output.units} == {'物料明细', '字段类型'}
    amount = next(u for u in output.units if '合计' in u.text)
    assert amount.locator.kind == 'sheet_row' and amount.locator.row == 10
    assert output.raw_artifact.data == FIXTURE.read_bytes() and output.raw_artifact.name == '__raw_result.xlsx'
    assert deserialize_output(serialize_output(output)) == output
    result = process_result(output, None, Settings(_env_file=None), lambda name: '/resources/' + name)
    assert result['locations'] and all(l['locator']['kind'] == 'sheet_row' for l in result['locations'])


def test_formula_without_cache_is_explicit_and_never_displays_expression():
    data = workbook([['label', 'value'], ['uncached', '=SUM(1,2)'], ['zero', '=1-1']])
    data = patch(data, 'xl/worksheets/sheet1.xml', lambda b: b.replace(b'<f>1-1</f><v></v>', b'<f>1-1</f><v>0</v>'))
    output = parse(data)
    assert '=SUM' not in output.markdown and 'SUM(1,2)' not in output.markdown and '1-1' not in output.markdown
    missing = next(u for u in output.units if 'uncached' in u.text)
    assert 'B: 公式结果不可用' in missing.text
    assert 'B: 0' in next(u.text for u in output.units if 'zero' in u.text)
    assert len(output.diagnostics) == 1
    finding = output.diagnostics[0]
    assert finding.code == 'formula_cache_missing' and finding.details == {'cell': 'B2'}
    assert finding.locator.sheet == 'Sheet' and finding.locator.row == 2


def test_hidden_sheets_rows_grouped_columns_are_extracted_and_marked():
    def change(book):
        book.active.row_dimensions[2].hidden = True
        book.active.column_dimensions.group('B', 'C', hidden=True)
        secret = book.create_sheet('Secret')
        secret.append(['private', 'value'])
        secret.sheet_state = 'veryHidden'
    output = parse(workbook([['name', 'b', 'c'], ['row-hidden', 2, 3], ['visible-row', 4, 5]], change=change))
    row = next(u for u in output.units if u.locator.sheet == 'Sheet' and u.locator.row == 2)
    assert row.locator.hidden and '隐藏行' in row.text and 'B（隐藏列）: 2' in row.text and 'C（隐藏列）: 3' in row.text
    secret = next(u for u in output.units if u.locator.sheet == 'Secret')
    assert secret.locator.hidden and '隐藏工作表' in secret.text and 'private' in secret.text
    assert all(u.locator.hidden for u in output.units)
    assert any(d.code == 'hidden_region' and d.details['hidden_columns'] == 'B,C' for d in output.diagnostics)


def test_merged_cells_fill_master_across_rows_and_columns():
    def change(book):
        book.active.merge_cells('A1:B2')
    output = parse(workbook([['merged', None, 'first'], [None, None, 'second']], change=change))
    assert len(output.units) == 2
    for unit in output.units:
        assert 'A: merged, B: merged' in unit.text
    assert [u.locator.row for u in output.units] == [1, 2]


def test_header_default_keeps_first_row_and_enabled_normalizes_collisions():
    data = workbook([[' name ', 'name', 'name_2', None, '  two \n words '], ['a', 'b', 'c', 'd', 'e']])
    assert len(parse(data).units) == 2
    output = parse(data, header=True)
    assert len(output.units) == 1 and output.units[0].locator.row == 2
    text = output.units[0].text
    for value in ('name: a', 'name\\_2: b', 'name\\_2\\_2: c', 'D: d', 'two words: e'):
        assert value in text
    for header in (False, True):
        one = parse(workbook([['only-row', 7]]), header=header)
        assert len(one.units) == 1 and 'A: only-row' in one.markdown
        assert one.units[0].locator.row == 1


def test_empty_sheet_and_sparse_rows_preserve_source_row_numbers():
    def change(book):
        book.create_sheet('Empty')
    output = parse(workbook([['first'], [None], ['third']], change=change))
    assert [u.locator.row for u in output.units] == [1, 3]
    assert [(s.locator.sheet, s.status) for s in output.segments] == [('Sheet', 'ok'), ('Empty', 'empty')]
    assert parse(workbook([])).outcome == 'failed'


@pytest.mark.parametrize('corruption', ['number', 'xml', 'dimension'])
def test_sheet_failure_retains_other_sheets_without_partial_sheet_output(corruption):
    def change(book):
        book.create_sheet('Good').append(['survivor'])
    data = workbook([['before-failure'], [99]], change=change)
    transform = {
        'number': lambda b: b.replace(b'<v>99</v>', b'<v>not-a-number</v>'),
        'xml': lambda b: b'<worksheet',
        'dimension': lambda b: b.replace(b'<dimension ref="A1:A2"', b'<dimension ref="invalid"'),
    }[corruption]
    data = patch(data, 'xl/worksheets/sheet1.xml', transform)
    output = parse(data)
    assert output.outcome == 'partially_succeeded'
    assert 'survivor' in output.markdown and 'before-failure' not in output.markdown
    assert [(s.locator.sheet, s.status) for s in output.segments] == [('Sheet', 'failed'), ('Good', 'ok')]


def test_declared_dimensions_cannot_bypass_bounded_cell_iteration():
    data = workbook([['value']])
    data = patch(data, 'xl/worksheets/sheet1.xml', lambda b: b.replace(b'r="A1"', b'r="XFD1048576"'))
    with pytest.raises(ParserError) as error:
        parse(data, settings=Settings(_env_file=None, parser_max_text_codepoints=1024))
    assert error.value.code == 'archive_budget_exceeded'


def test_formula_false_and_string_caches_are_values_and_merged_missing_is_marked():
    def change(book):
        book.active.merge_cells('C1:D2')
    data = workbook([['=FALSE()', '=TEXT(1,"0")', '=SUM(4,5)'], ['row2']], change=change)
    def caches(data):
        root = xlsx._xml(data)
        a = root.find(f'.//{xlsx.S}c[@r="A1"]')
        a.set('t', 'b')
        a.find(xlsx.S + 'v').text = '0'
        b = root.find(f'.//{xlsx.S}c[@r="B1"]')
        b.set('t', 'str')
        b.find(xlsx.S + 'v').text = '00123'
        from xml.etree.ElementTree import tostring
        return tostring(root)
    data = patch(data, 'xl/worksheets/sheet1.xml', caches)
    output = parse(data)
    assert 'A: FALSE' in output.markdown and 'B: 00123' in output.markdown
    assert 'FALSE()' not in output.markdown and 'SUM(4,5)' not in output.markdown
    assert all('C: 公式结果不可用, D: 公式结果不可用' in u.text for u in output.units)
    assert {d.details['cell'] for d in output.diagnostics} == {'C1', 'D1', 'C2', 'D2'}


def test_header_route_precedence_and_strict_knowledge_base_default():
    from uuid import uuid4
    from app.core.errors import ApiError
    from app.modules.documents.contracts import UploadManifest
    from app.modules.documents.validation import resolve_parsers
    settings = Settings(_env_file=None)
    manifest = UploadManifest(batch_id=uuid4())
    route = resolve_parsers(['xlsx'], manifest, {}, settings)['xlsx']
    assert route['options'] == {'xlsx_first_row_as_header': False}
    assert route['sources']['xlsx_first_row_as_header'] == 'system_default'
    defaults = {'xlsx_first_row_as_header': True}
    route = resolve_parsers(['xlsx'], manifest, defaults, settings)['xlsx']
    assert route['options'] == {'xlsx_first_row_as_header': True}
    assert route['sources']['xlsx_first_row_as_header'] == 'knowledge_base_default'
    manifest.xlsx_first_row_as_header = False
    route = resolve_parsers(['xlsx'], manifest, defaults, settings)['xlsx']
    assert route['options'] == {'xlsx_first_row_as_header': False}
    assert route['sources']['xlsx_first_row_as_header'] == 'upload_override'
    manifest.xlsx_first_row_as_header = None
    with pytest.raises(ApiError) as error:
        resolve_parsers(['xlsx'], manifest, {'xlsx_first_row_as_header': 'true'}, settings)
    assert error.value.code == 'invalid_parser_options'
