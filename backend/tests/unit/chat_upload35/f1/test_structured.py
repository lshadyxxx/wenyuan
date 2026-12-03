"""F1 real bytes -> handler/probe -> serialize -> normalize; no model stubs."""
import codecs
import hashlib
from html import unescape
from io import BytesIO
import json
from pathlib import Path
import subprocess

import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.lightweight.structured import FORMAT_HANDLERS, availability
from app.processing.engines.lightweight.structured.safety import (
    Bounds, InvalidStructure, StructureLimit, check_structure)
from app.processing.formats.probes import _validation
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.formats.probes.structured_text import (
    inspect, validate_xml, validate_yaml, validate_log)
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source import valid_source_location

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / 'test-data/chat-upload35/F1'
MANIFEST = json.loads((FIXTURES / 'manifest.json').read_text(encoding='utf-8'))
GOOD = [s for s in MANIFEST['samples'] if not s.get('reject')]
WRAPPERS = {'xml': validate_xml, 'yaml': validate_yaml, 'log': validate_log}


def parse(text, format='yaml', settings=None):
    data = text.encode() if isinstance(text, str) else text
    return FORMAT_HANDLERS[format](ParserInput(data, 'sample.' + format, format, None),
        settings or Settings(_env_file=None))


@pytest.mark.parametrize('sample', GOOD, ids=lambda s: s['file'])
def test_real_samples_probe_content_replay_and_full_normalization(sample):
    data = (FIXTURES / sample['file']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sample['sha256']
    stream = BytesIO(data)
    stream.seek(3)
    checked = WRAPPERS[sample['format']](stream, sample['file'].upper(), len(data), 10)
    assert stream.tell() == 0
    assert checked.format == sample['format'] and checked.pages is None
    assert checked.sha256 == sample['sha256']
    result = parse(data, sample['format'])
    assert result.raw_artifact.data == data
    assert result.raw_artifact.extension == sample['format']
    assert result.outcome == 'succeeded'
    replay = deserialize_output(serialize_output(result))
    assert replay == result
    settings = Settings(_env_file=None)
    normalized = process_result(replay, None, settings, lambda name: pytest.fail('No resource expected'))
    assert normalized['markdown'] == result.markdown
    assert normalized['resources'] == []
    assert normalized['page_states'] == []
    assert normalized['parse_outcome'] == 'succeeded'
    assert normalized['locations']
    assert all(valid_source_location(loc, None) for loc in normalized['locations'])
    assert all('page' not in loc and loc['locator']['kind'] == 'line' for loc in normalized['locations'])
    original = data.decode(sample['encoding']).replace('\r\n', '\n').replace('\r', '\n')
    assert unescape(result.markdown) == chr(10).join(f'L{i}: {line}' if line.strip() else line for i, line in enumerate(original.split(chr(10)), 1))
    for expected in sample['expected']:
        assert expected in unescape(normalized['markdown'])
    for unit in result.units:
        assert unit.text == f'L{unit.locator.line_start}: ' + original.split('\n')[unit.locator.line_start - 1]
        assert unit.locator.line_start == unit.locator.line_end
    encoding = result.diagnostics[0]
    assert encoding.details['encoding'] == sample['encoding']
    assert ('encoding_fallback' in normalized['warnings']) == (sample['encoding'] == 'gb18030')


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('reject')], ids=lambda s: s['file'])
def test_real_negative_samples_rejected_by_probe_and_handler(sample):
    data = (FIXTURES / sample['file']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sample['sha256']
    extension = Path(sample['file']).suffix[1:]
    format = 'yaml' if extension == 'yml' else extension
    with pytest.raises(ApiError):
        WRAPPERS[format](BytesIO(data), sample['file'], max(1, len(data)), 10)
    with pytest.raises(ParserError):
        parse(data, format)


@pytest.mark.parametrize('format', FORMAT_HANDLERS)
@pytest.mark.parametrize('bom,encoding', [(codecs.BOM_UTF8, 'utf-8'),
    (codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF32_BE, 'utf-32-be')])
def test_bom_encoding_and_physical_cr_lf_source_lines(format, bom, encoding):
    text = '<root>中文记录</root>' if format == 'xml' else '名称: 中文记录'
    data = bom + (text + '\r\n\r\n').encode(encoding)
    result = parse(data, format)
    assert result.diagnostics[0].details['source'] == 'bom'
    assert [s.status for s in result.segments] == ['ok', 'empty', 'empty']
    assert result.units[0].locator.line_start == 1
    assert result.raw_artifact.data == data


@pytest.mark.parametrize('text', ['root: &a [*a]', 'root: *unknown',
    'a: &a [value]\nb: &a [other]', '!!python/object/apply:os.system [echo]',
    'a: [unclosed', '# comment only\n', '---\n...\n'])
def test_yaml_invalid_or_unsafe_graphs(text):
    with pytest.raises(InvalidStructure):
        check_structure(text, 'yaml', Bounds())


@pytest.mark.parametrize('text,bounds', [
    ('a: &a [value]\nb: [*a, *a]', Bounds(aliases=1)),
    ('a: &a [x, x, x]\nb: &b [*a, *a, *a]\nc: [*b, *b, *b]', Bounds(nodes=40)),
    ('a: &a [abcdefghij]\nb: [*a, *a, *a]', Bounds(expanded_chars=30)),
    ('[' * 65 + 'x' + ']' * 65, Bounds()),
    ('a: &a [[x]]\nb: [[*a]]', Bounds(depth=4)),
    ('[a,b,c,d]', Bounds(nodes=4)),
    ('---\n[a,b]\n---\n[c,d]', Bounds(nodes=5)),
])
def test_yaml_alias_expansion_recursion_depth_and_node_budgets(text, bounds):
    with pytest.raises(StructureLimit):
        check_structure(text, 'yaml', bounds)


@pytest.mark.parametrize('text', ['[]', '{}', 'null', 'false', '0', '""',
    'a: &a {name: 中文}\nb: {<<: *a, count: 0}', '---\na: 1\n---\nb: 2'])
def test_safe_yaml_root_multidocument_and_bounded_aliases(text):
    assert parse(text).outcome == 'succeeded'


@pytest.mark.parametrize('text', ['<!DOCTYPE a SYSTEM "http://127.0.0.1:9/no"><a/>',
    '<!DOCTYPE a [<!ENTITY x "boom">]><a>&x;</a>',
    '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///no">]><a>&x;</a>',
    '<a>&undefined;</a>', '<a><b></a>'])
def test_xml_dtd_entities_and_corruption_fail_without_external_access(monkeypatch, text):
    import socket
    monkeypatch.setattr(socket, 'create_connection', lambda *a, **k: pytest.fail('No network'))
    with pytest.raises(InvalidStructure):
        check_structure(text, 'xml', Bounds())


@pytest.mark.parametrize('text,bounds', [('<a><b/></a>', Bounds(nodes=1)),
    ('<a x="1"/>', Bounds(nodes=1)), ('<a>' * 65 + '</a>' * 65, Bounds())])
def test_xml_structural_limits(text, bounds):
    with pytest.raises(StructureLimit):
        check_structure(text, 'xml', bounds)


def test_literal_markup_resources_tables_entities_and_fences_are_preserved():
    text = '\n'.join(['INFO literal ![img](../../secret.png)',
        '<img src="https://example.invalid/x">',
        '<table><tr><td>XML table remains literal</td></tr></table>',
        'literal &amp; &#91; **stars** _under_ | pipe',
        '```xml', '<script>do_not_execute()</script>', '```'])
    result = parse(text, 'log')
    normalized = process_result(result, None, Settings(_env_file=None), lambda n: pytest.fail('No resource'))
    assert normalized['resources'] == [] and normalized['markdown'] == result.markdown
    assert unescape(result.markdown) == chr(10).join(f'L{i}: {line}' for i,line in enumerate(text.split(chr(10)), 1))
    assert {loc['locator']['line_start'] for loc in normalized['locations']} >= {1,2,3,4,5,6}


def test_probe_byte_limits_and_subprocess_timeout(monkeypatch, tmp_path):
    path = tmp_path / 'large.yaml'
    path.write_bytes(b'key: value')
    with pytest.raises(ProbeRejected) as caught:
        inspect(str(path), {'max_expanded_bytes': 4}, 'yaml')
    assert caught.value.code == 'archive_limits_exceeded'
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired('probe', 0.01)
    monkeypatch.setattr(_validation.subprocess, 'run', timeout)
    stream = BytesIO(b'key: value')
    with pytest.raises(ApiError) as caught:
        validate_yaml(stream, 'a.yaml', 100, 0.01)
    assert caught.value.code == 'file_validation_timeout' and stream.tell() == 0


def test_handler_expansion_and_rendered_output_limits():
    settings = Settings(_env_file=None, parser_max_text_codepoints=1024)
    with pytest.raises(ParserError):
        parse('x' * 1025, 'log', settings)
    with pytest.raises(ParserError):
        parse('!' * 300, 'log', settings)
    with pytest.raises(ParserError) as caught:
        parse('a: &a [' + ','.join(['longvalue']*40) + ']\nb: [' + ','.join(['*a']*4) + ']', 'yaml', settings)
    assert caught.value.code == 'archive_budget_exceeded'


def test_exact_exports_and_reload_does_not_mutate_shared_registration():
    import importlib
    from app.processing.engines.lightweight import structured
    from app.processing.engines.lightweight import FORMAT_HANDLERS as shared
    from app.processing.formats.probes import PROBES
    from app.processing.formats import registry
    before = (dict(shared), dict(PROBES), dict(registry._verified))
    importlib.reload(structured)
    assert set(FORMAT_HANDLERS) == {'xml', 'yaml', 'log'}
    assert availability(Settings(_env_file=None)) is None
    assert (dict(shared), dict(PROBES), dict(registry._verified)) == before


@pytest.mark.parametrize('format', FORMAT_HANDLERS)
@pytest.mark.parametrize('data', [b'', b' \r\n\t', b'\x00broken', b'\xff'])
def test_empty_binary_and_unreadable_are_never_successful(format, data):
    with pytest.raises(ApiError):
        WRAPPERS[format](BytesIO(data), 'empty.' + format, 100, 10)
    with pytest.raises(ParserError):
        parse(data, format)


@pytest.mark.parametrize('format,text', [('yaml', '[' * 65 + 'x' + ']' * 65),
    ('yaml', 'a: &a [x]\nb: [' + ','.join(['*a'] * 101) + ']'),
    ('xml', '<a>' * 65 + '</a>' * 65)])
def test_real_probe_child_enforces_structural_limits(format, text):
    data = text.encode()
    with pytest.raises(ApiError) as caught:
        WRAPPERS[format](BytesIO(data), 'unsafe.' + format, len(data), 10)
    assert caught.value.code == 'archive_limits_exceeded'


def test_guard_precedes_safe_construction_and_bounds_exponential_aliases(monkeypatch):
    import yaml
    monkeypatch.setattr(yaml, 'safe_load_all', lambda text: pytest.fail('Must reject before construction'))
    text = 'a: &a [x,x,x,x,x,x,x,x,x,x]'
    previous = 'a'
    for name in 'bcdefgh':
        text += chr(10) + name + ': &' + name + ' [' + ','.join(['*' + previous] * 10) + ']'
        previous = name
    with pytest.raises(StructureLimit):
        check_structure(text, 'yaml', Bounds())


def test_every_repeated_numeric_or_short_line_maps_to_its_real_line():
    text = '0\n0\n[]\n[]\n```xml\n```\n2026-10-28 INFO n=0\n2026-10-28 INFO n=1'
    output = parse(text, 'log')
    normalized = process_result(output, None, Settings(_env_file=None), lambda n: pytest.fail('No resource'))
    assert [loc['locator']['line_start'] for loc in normalized['locations']] == list(range(1,9))
