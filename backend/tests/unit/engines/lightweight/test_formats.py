"""EN-1 actual handlers and repository fixtures, with no provider stubs."""
import base64
import codecs
import csv
from io import BytesIO, StringIO
import json
from pathlib import Path

from PIL import Image
import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.lightweight import FORMAT_HANDLERS, LightweightEngine
from app.processing.formats import combination
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.result import validate_result
from app.processing.normalization.source import key, visible

FIXTURES = Path(__file__).resolve().parents[5] / 'test-data'
SAMPLES = {
    'txt': FIXTURES / 'txt/01-equipment-record.txt',
    'markdown': FIXTURES / 'md/01-equipment-record.md',
    'csv': FIXTURES / 'csv/01-procurement-items.csv',
    'json': FIXTURES / 'json/01-equipment-record.json',
}


def parse(content, format='txt', settings=None):
    settings = settings or Settings(_env_file=None)
    if isinstance(content, str):
        content = content.encode('utf-8')
    return LightweightEngine(settings).parse(ParserInput(content, 'sample.' + format, format, None))


@pytest.mark.parametrize('format', SAMPLES)
def test_actual_fixtures_preserve_all_expected_fields_and_replay(format):
    data = SAMPLES[format].read_bytes()
    result = parse(data, format)
    assert result.outcome == 'succeeded'
    assert result.raw_artifact.data == data
    assert deserialize_output(serialize_output(result)) == result
    assert combination(format, 'lightweight', Settings(_env_file=None)).available
    assert set(FORMAT_HANDLERS) == {'txt', 'markdown', 'csv', 'json', 'png', 'jpg', 'xml', 'yaml', 'log'}
    expected = json.loads((FIXTURES / 'expected/01-basic-formats.json').read_text(encoding='utf-8'))
    for index, item in enumerate(expected['items']):
        for field in ('id', 'name', 'note'):
            value = json.dumps(item[field], ensure_ascii=False) if format == 'json' else item[field]
            assert value in result.markdown
        if format == 'json':
            values = {unit.locator.path: unit.text for unit in result.units}
            for field, value in item.items():
                path = f'$.items[{index}].{field}'
                assert values[path] == path + ': ' + json.dumps(value, ensure_ascii=False)
        else:
            rendered = next(unit.text for unit in result.units if key(item['id']) in key(unit.text))
            for field in ('quantity', 'unit_price', 'amount'):
                value = str(item[field]) if field == 'quantity' else f"{item[field]:.2f}"
                assert key(value) in key(rendered)

    if format == 'csv':
        rows = list(csv.reader(StringIO(data.decode('utf-8-sig'))))
        assert len(result.units) == len(rows) == 6
        for row, unit in zip(rows, result.units):
            for cell in row:
                assert key(cell) in unit.text
        assert all(u.locator.kind == 'sheet_row' and u.locator.sheet == '' for u in result.units)
        assert [u.locator.row for u in result.units] == list(range(1, 7))
        assert sum(int(row[2]) for row in rows[1:]) == expected['expected_quantity_total']
        assert sum(float(row[4]) for row in rows[1:]) == expected['expected_amount_total']
    else:
        assert expected['test_id'] in result.markdown and expected['title'] in result.markdown
        assert '2514' in result.markdown and '0.50' in result.markdown
    normalized = validate_result(result, None, Settings(_env_file=None))
    assert normalized['parse_outcome'] == 'succeeded'
    assert normalized['locations'] and not normalized['page_states']
    if format in {'txt', 'markdown'}:
        assert result.markdown == data.decode('utf-8')
        for unit in result.units:
            line = data.decode('utf-8').splitlines()[unit.locator.line_start - 1]
            assert unit.text == (visible(line)[0] if format == 'markdown' else line)
    if format == 'markdown':
        assert '../png/01-equipment-inspection.png' in result.markdown and not result.resources
    if format == 'json':
        values = {unit.locator.path: unit.text for unit in result.units}
        assert values['$.metadata.missing_value'].endswith('null')
        assert values['$.metadata.confirmed_zero'].endswith('0')
        assert values['$.synthetic'].endswith('true')
        assert '$.items[0].name' in values


@pytest.mark.parametrize('encoding', ['utf-8-sig', 'utf-16', 'utf-16-be', 'utf-32', 'utf-32-be'])
def test_bom_is_authoritative_and_provenance_is_retained(encoding):
    content = '中文正文\n0'.encode(encoding)
    if encoding == 'utf-16-be':
        content = codecs.BOM_UTF16_BE + content
    elif encoding == 'utf-32-be':
        content = codecs.BOM_UTF32_BE + content
    result = parse(content)
    assert result.markdown == '中文正文\n0'
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].details['source'] == 'bom'
    assert result.raw_artifact.data == content


def test_default_utf8_and_explicit_chinese_candidate_fallback():
    default = parse('中文正文')
    assert default.diagnostics[0].details == {'encoding': 'utf-8', 'source': 'default'}
    fallback = parse('中文采购记录'.encode('gb18030'))
    assert fallback.markdown == '中文采购记录'
    assert [d.code for d in fallback.diagnostics] == ['encoding_selected', 'encoding_fallback']
    assert fallback.diagnostics[1].severity == 'warning'
    assert fallback.diagnostics[0].details == {'encoding': 'gb18030', 'source': 'candidate'}


@pytest.mark.parametrize('content', [b'\xff', b'\x80', b'a\x00b', b'\xff\xfeA',
    codecs.BOM_UTF8 + b'\xff', b' ', b'', '\ufffd'.encode(), b'\x81\x30\x81'])
def test_unreliable_binary_truncated_bom_or_empty_text_fails(content):
    with pytest.raises(ParserError):
        parse(content)


def test_physical_lines_preserve_original_whitespace_and_crlf():
    text = '  第一行  \r\n\r\n0\r最后一行\n'
    result = parse(text)
    assert result.markdown == text
    assert [(u.text, u.locator.line_start, u.locator.line_end) for u in result.units] == [
        ('  第一行  ', 1, 1), ('0', 3, 3), ('最后一行', 4, 4)]
    assert [s.status for s in result.segments] == ['ok', 'empty', 'ok', 'ok', 'empty']


@pytest.mark.parametrize('delimiter', [',', ';', '\t', '|'])
def test_csv_delimiters_quotes_null_zero_and_multiline_physical_rows(delimiter):
    data = StringIO(newline='')
    rows = [['name', 'quantity', 'note'], ['00123', '0', ''],
            ['中文', '', '逗号,分号;竖线|引号"测试"'], ['多行', '1', '第一行\n第二行'], ['末行', '2', 'done']]
    csv.writer(data, delimiter=delimiter).writerows(rows)
    result = parse(data.getvalue(), 'csv')
    assert result.outcome == 'succeeded'
    assert [u.locator.row for u in result.units] == [1, 2, 3, 4, 6]
    assert '<td>00123</td><td>0</td><td></td>' in result.markdown
    assert '逗号,分号;竖线|引号"测试"' in result.markdown
    assert '第一行<br>第二行' in result.markdown


@pytest.mark.parametrize('bad,error_code', [('bad,too,many,columns', 'csv_column_count'),
    ('bad,"wrong"oops', 'invalid_csv_row')])
def test_bad_csv_record_reports_partial_result_and_recovers_next_record(bad, error_code):
    result = parse('id,value\nA,0\n' + bad + '\nB,2\n', 'csv')
    assert result.outcome == 'partially_succeeded'
    failed = [s for s in result.segments if s.status == 'failed']
    assert len(failed) == 1 and failed[0].locator.row == 3
    assert failed[0].error_code == error_code
    assert '<td>A</td><td>0</td>' in result.markdown
    assert '<td>B</td><td>2</td>' in result.markdown
    assert bad not in result.markdown
    assert [u.locator.row for u in result.units] == [1, 2, 4]


def test_csv_unterminated_quote_retains_only_verifiable_records():
    result = parse('id,value\nA,1\nB,"truncated\nC,2', 'csv')
    assert result.outcome == 'partially_succeeded'
    assert result.segments[-1].status == 'failed' and result.segments[-1].locator.row == 3
    assert 'truncated' not in result.markdown and '<td>C</td>' not in result.markdown


@pytest.mark.parametrize('data', ['{', '{"a": 1,}', '{"a": NaN}', 'Infinity',
    '{"a":1,"a":2}', '{}{}', r'{"a":"\ud800"}', r'{"\ud800":0}', '[1,]'])
def test_json_strict_validation_does_not_salvage_invalid_input(data):
    with pytest.raises(ParserError) as caught:
        parse(data, 'json')
    assert caught.value.code == 'invalid_layout'


@pytest.mark.parametrize('data', ['null', 'false', '0', '{}', '[]', '""'])
def test_json_root_values_have_a_real_root_locator(data):
    result = parse(data, 'json')
    assert result.outcome == 'succeeded'
    assert result.units[0].locator.path == '$' and result.units[0].text == '$: ' + data


def test_json_precision_empty_objects_arrays_and_escaped_paths():
    result = parse('{"a.b":{"x[0]":[{},[],0.12345678901234567890,1e1000]},"中文":null}', 'json')
    units = {u.locator.path: u.text for u in result.units}
    assert units['$["a.b"]["x[0]"][0]'].endswith('{}')
    assert units['$["a.b"]["x[0]"][1]'].endswith('[]')
    assert units['$["a.b"]["x[0]"][2]'].endswith('0.12345678901234567890')
    assert units['$["a.b"]["x[0]"][3]'].endswith('1E+1000')
    assert '$["中文"]' in units


def image_uri():
    data = BytesIO()
    Image.new('RGB', (80, 80), '#123456').save(data, 'PNG')
    return data.getvalue(), 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode()


@pytest.mark.parametrize('markup', ['![alt]({uri} "title")', '<img alt="alt" src="{uri}" width="80">'])
def test_embedded_image_becomes_readable_resource_with_line_location(markup):
    image, uri = image_uri()
    text = '# Heading\r\n\r\n' + markup.format(uri=uri) + '\r\nEnd\r\n'
    result = parse(text, 'markdown')
    assert result.resources == {'images/embedded-1.png': image}
    assert result.markdown == text.replace(uri, 'images/embedded-1.png')
    assert result.raw_artifact.data == text.encode() and result.units[1].locator.line_start == 3
    normalized = process_result(result, None, Settings(_env_file=None), lambda name: '/images/' + name)
    assert normalized['resources'][0]['state'] == 'stored'
    assert result.units[1].locator.line_start == result.units[1].locator.line_end == 3


def test_markdown_does_not_fetch_relative_external_or_code_sample_images():
    _, uri = image_uri()
    text = '![local](../secret.png)\n![remote](https://example.test/image.png)\n```md\n![example](' + uri + ')\n```\n'
    result = parse(text, 'markdown')
    assert result.markdown == text and not result.resources


def test_invalid_embedded_image_is_partial_and_not_successful_resource():
    result = parse('Usable body\n![bad](data:image/png;base64,YQ==)\n', 'markdown')
    assert result.outcome == 'partially_succeeded' and not result.resources
    assert result.segments[1].status == 'failed' and result.segments[1].locator.line_start == 2


def test_output_and_resource_limits_are_enforced():
    settings = Settings(_env_file=None, parser_max_text_codepoints=1024)
    with pytest.raises(ParserError):
        parse('x' * 1025, settings=settings)
    _, uri = image_uri()
    settings = Settings(_env_file=None, parser_max_archive_files=1)
    with pytest.raises(ParserError) as caught:
        parse('body\n![a](' + uri + ')\n![b](' + uri + ')', 'markdown', settings)
    assert caught.value.code == 'archive_budget_exceeded'


def test_csv_detects_single_quote_dialect_and_escaped_quotes():
    data = StringIO(newline='')
    csv.writer(data, delimiter=';', quotechar="'", quoting=csv.QUOTE_ALL).writerows(
        [['名称', '备注'], ['设备', "含;分隔符和'引号'"]])
    result = parse(data.getvalue(), 'csv')
    assert result.outcome == 'succeeded'
    assert "<td>设备</td><td>含;分隔符和'引号'</td>" in result.markdown


def test_missing_vision_keeps_text_available_and_gates_verified_image_handlers():
    settings = Settings(_env_file=None, vision_model_base_url='',
        vision_model_name='', vision_model_api_key='')
    engine = LightweightEngine(settings)
    assert engine.check_available() is None
    for format in ('txt', 'markdown', 'csv', 'json'):
        state = combination(format, 'lightweight', settings)
        assert engine.supports(format)
        assert state.declared and state.verified and state.available
        assert state.reason is None
    for format in ('png', 'jpg'):
        state = combination(format, 'lightweight', settings)
        assert engine.supports(format)
        assert state.declared and state.verified and not state.available
        assert state.reason
