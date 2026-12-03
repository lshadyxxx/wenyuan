"""AC-H1: authored HTML alt is evidence from its original structural block."""
import socket
from pathlib import Path

import pytest

from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.builtin import BuiltinEngine
from app.processing.normalization.pipeline import process_result

ROOT = Path(__file__).resolve().parents[5]
SETTINGS = Settings(_env_file=None)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('AC-H1 must not access a network or model')
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(socket, 'create_connection', forbidden)


def extract(data, *, filename='sample.html', settings=SETTINGS):
    source = ParserInput(data, filename, 'html', None)
    output = BuiltinEngine(settings).parse(source)
    normalized = process_result(output, None, settings, lambda name: '/offline/' + name)
    return output, normalized


def assert_mapped(normalized, text, block_index, block_kind='paragraph'):
    start = normalized['markdown'].index(text)
    expected = dict(kind='block', block_index=block_index, block_kind=block_kind)
    assert any(item['start'] <= start and item['end'] >= start + len(text)
               and item['locator'] == expected for item in normalized['locations'])


@pytest.mark.parametrize('extension', ['html', 'htm'])
def test_real_fixture_authored_alt_has_original_block_evidence(extension):
    data = (ROOT / 'test-data/html/01-equipment-record.html').read_bytes()
    output, normalized = extract(data, filename='record.' + extension)
    alt = '设备巡检记录与区域示意'
    assert [(unit.text, unit.locator.block_index) for unit in output.units if alt in unit.text] == [(alt, 11)]
    assert output.raw_artifact.data == data
    assert output.reported_pages is None
    assert output.outcome == 'succeeded'
    assert_mapped(normalized, alt, 11)
    assert len(normalized['resources']) == 1
    resource = normalized['resources'][0]
    assert resource['state'] == 'stored'
    assert any(item['locator']['block_index'] == 11 for item in resource['source_locations'])
    assert all(unit.locator.kind == 'block' for unit in output.units)
    assert all('WK-IMAGE-001' not in unit.text for unit in output.units)


def image(alt=None, *, src=None):
    import base64
    from html import escape
    if src is None:
        png = (ROOT / 'test-data/png/01-equipment-inspection.png').read_bytes()
        src = 'data:image/png;base64,' + base64.b64encode(png).decode()
    attribute = '' if alt is None else ' alt="' + escape(alt, quote=True) + '"'
    return '<img' + attribute + ' src="' + src + '">'


def test_inline_alt_surrounding_text_remains_one_original_block():
    data = ('<p>Before ' + image('Author label 0.50') + ' after</p><p>Next block</p>').encode()
    output, normalized = extract(data)
    assert [(unit.text, unit.locator.block_index) for unit in output.units] == [
        ('Before Author label 0.50 after', 1), ('Next block', 2)]
    for text in ['Before', 'Author label 0.50', 'after']:
        assert_mapped(normalized, text, 1)
    assert_mapped(normalized, 'Next block', 2)
    assert output.outcome == 'succeeded'


@pytest.mark.parametrize('spans', ['', ' rowspan="2" colspan="2"'])
def test_table_image_alt_is_evidence_in_original_table_block(spans):
    caption = '<caption>Equipment list</caption>'
    data = ('<p>Before table</p><table>' + caption + '<tr><td' + spans +
            '>Left ' + image('Original table label') + ' right</td><td>23.50</td></tr>' +
            '<tr><td>Second row</td><td>0</td></tr></table><p>After table</p>').encode()
    output, normalized = extract(data)
    assert [(unit.text, unit.locator.block_index) for unit in output.units] == [
        ('Before table', 1), ('Equipment list', 2), ('Left Original table label right 23.50', 2),
        ('Second row 0', 2), ('After table', 3)]
    assert_mapped(normalized, 'Equipment list', 2, 'table')
    assert_mapped(normalized, 'Original table label', 2, 'table')
    assert_mapped(normalized, 'Second row', 2, 'table')
    assert normalized['markdown'].index('Equipment list') < normalized['markdown'].index('Original table label')
    if spans:
        assert 'rowspan="2" colspan="2"' in normalized['markdown']
    assert len(output.resources) == 1
    assert output.outcome == 'succeeded'


@pytest.mark.parametrize('alt', [None, '', '   '])
def test_blank_or_missing_alt_cannot_create_recognized_content(alt):
    from app.core.parsing_errors import ParserError
    with pytest.raises(ParserError) as caught:
        extract(image(alt).encode())
    assert caught.value.code == 'invalid_markdown'
    output, normalized = extract(('<p>Retained body</p><figure>' + image(alt) + '</figure><p>Final body</p>').encode())
    assert [unit.text for unit in output.units] == ['Retained body', 'Final body']
    assert [(segment.locator.block_index, segment.status) for segment in output.segments
            if segment.locator.kind == 'block'] == [(1, 'ok'), (2, 'empty'), (3, 'ok')]
    assert len(normalized['resources']) == 1


def test_authored_alt_only_is_text_evidence_without_ocr_or_generated_caption():
    output, normalized = extract(('<figure>' + image('Actual author label') + '</figure>').encode())
    assert [unit.text for unit in output.units] == ['Actual author label']
    assert all(unit.source_id is None and unit.locator.kind == 'block' for unit in output.units)
    assert_mapped(normalized, 'Actual author label', 1)
    assert not any(d.code == 'recognition_failed' for d in output.diagnostics)


@pytest.mark.parametrize('uri', ['https://example.invalid/track', 'file:///C:/private.png',
                                 '//example.invalid/image', 'javascript:alert(1)', '',
                                 'data:image/png;base64,!!!'])
def test_unavailable_image_keeps_authored_alt_and_reports_failure(uri):
    output, normalized = extract(('<p>Before ' + image('Original failed label', src=uri) + ' after</p>').encode())
    assert [unit.text for unit in output.units] == ['Before Original failed label after']
    assert output.outcome == 'partially_succeeded'
    assert not output.resources and not normalized['resources']
    assert_mapped(normalized, 'Original failed label', 1)
    failures = [segment for segment in output.segments if segment.status == 'failed']
    assert len(failures) == 1 and failures[0].locator.kind == 'image'
    assert failures[0].error_code == ('invalid_image_data' if uri.startswith('data:') else 'external_resource_not_imported')
    assert any(d.code == 'resource_missing' for d in output.diagnostics)


def test_active_content_and_its_alt_are_removed_before_evidence_collection():
    hidden = image('HIDDEN_SECRET', src='https://example.invalid/hidden')
    unsafe = ''.join('<' + tag + '>' + hidden + 'HIDDEN_SECRET</' + tag + '>'
                     for tag in ['head', 'script', 'style', 'template', 'iframe', 'object', 'noscript'])
    data = ('<html>' + unsafe + '<body><!--HIDDEN_SECRET--><p>Visible body</p>' +
            image('Authored visible label') + '</body></html>').encode()
    output, normalized = extract(data)
    assert 'HIDDEN_SECRET' not in output.markdown
    assert all('HIDDEN_SECRET' not in unit.text for unit in output.units)
    assert [unit.text for unit in output.units] == ['Visible body', 'Authored visible label']
    assert len(output.resources) == 1
    assert not any(d.code == 'resource_missing' for d in output.diagnostics)
    assert_mapped(normalized, 'Authored visible label', 2)


def test_alt_output_is_bounded_by_existing_text_and_resource_limits():
    from app.core.parsing_errors import ParserError
    data = ('<p>Body</p>' + image('x' * 1100)).encode()
    with pytest.raises(ParserError) as caught:
        extract(data, settings=Settings(_env_file=None, parser_max_text_codepoints=1024))
    assert caught.value.code == 'invalid_markdown'
    with pytest.raises(ParserError) as caught:
        extract(('<p>Body</p>' + image('Author label')).encode(),
                settings=Settings(_env_file=None, parser_max_expanded_bytes=1024))
    assert caught.value.code == 'archive_budget_exceeded'


@pytest.mark.parametrize('container', ['p', 'table', 'merged_table'])
def test_markup_in_authored_alt_stays_inert_but_keeps_literal_evidence(container):
    from html import unescape
    from app.processing.normalization.pipeline import image_targets
    alt = '<script>alert(1)</script> Plan [A] ' + chr(92) + ' route'
    content = 'Before ' + image(alt) + ' after'
    body = '<p>' + content + '</p>' if container == 'p' else '<table><tr><td>' + content + '</td></tr></table>'
    if container == 'merged_table':
        body = body.replace('<td>', '<td colspan="2">')
    output, normalized = extract(body.encode())
    assert [unit.text for unit in output.units] == ['Before ' + alt + ' after']
    assert_mapped(normalized, 'Plan', 1, 'paragraph' if container == 'p' else 'table')
    assert '<script>' not in output.markdown and '<script>' not in normalized['markdown']
    assert len(normalized['resources']) == 1 and normalized['resources'][0]['state'] == 'stored'
    targets = image_targets(normalized['markdown'])
    assert len(targets) == 1
    assert unescape(targets[0][2]) == alt

def test_caption_image_alt_is_original_table_evidence():
    body = '<table><caption>Caption ' + image('Author caption label') + '</caption><tr><td rowspan="2">Body cell</td></tr><tr><td>Next row</td></tr></table>'
    output, normalized = extract(body.encode())
    assert [unit.text for unit in output.units] == ['Caption Author caption label', 'Body cell', 'Next row']
    assert_mapped(normalized, 'Author caption label', 1, 'table')


def test_multiple_inline_images_and_nested_list_keep_original_block_order():
    data = ('<p>Start ' + image('First label') + ' middle ' + image('Second label') +
            ' end</p><ul><li>Outer ' + image('Outer label') +
            '<ul><li>Inner ' + image('Inner label') + '</li></ul></li></ul>').encode()
    output, normalized = extract(data)
    assert [(unit.text, unit.locator.block_index) for unit in output.units] == [
        ('Start First label middle Second label end', 1), ('Outer Outer label', 2), ('Inner Inner label', 3)]
    for label, block in [('First label', 1), ('Second label', 1), ('Outer label', 2), ('Inner label', 3)]:
        assert_mapped(normalized, label, block)
    assert len(output.resources) == 1 and len(normalized['resources']) == 4


def test_ordinary_html_text_behavior_does_not_promote_markdown_image_caption():
    output, normalized = extract(b'<p>Before <strong>bold</strong> <em>italic</em> ![generated caption](ghost.png) after</p>')
    assert [unit.text for unit in output.units] == ['Before bold italic  after']
    assert output.markdown == 'Before **bold** *italic* ![generated caption](ghost.png) after'
    assert all('generated caption' not in unit.text for unit in output.units)
    assert not output.resources


def test_caption_literal_markdown_keeps_existing_source_text_behavior():
    output, _ = extract(b'<table><caption>Original ![literal caption](ghost.png)</caption><tr><td>Body cell</td></tr></table>')
    assert output.units[0].text == 'Original ![literal caption](ghost.png)'


@pytest.mark.parametrize('alt', ['Plan [A]', 'Line 1' + chr(10) + 'Line 2', 'A & B > C', '![literal](not-recognition)'])
def test_actual_alt_stays_exact_source_text_and_binds_image(alt):
    from html import unescape
    from app.processing.normalization.pipeline import image_targets
    output, normalized = extract(('<p>Before ' + image(alt) + ' after</p>').encode())
    assert output.units[0].text == 'Before ' + alt + ' after'
    assert unescape(image_targets(normalized['markdown'])[0][2]) == alt
    assert normalized['resources'][0]['state'] == 'stored'
    assert normalized['resources'][0]['source_locations']


def test_long_unavailable_resource_reference_is_diagnostic_bounded():
    output, normalized = extract(('<p>Before ' + image('Authored fallback', src='https://example.invalid/' + 'x' * 1200) + ' after</p>').encode())
    diagnostic = next(d for d in output.diagnostics if d.code == 'resource_missing')
    assert len(diagnostic.details['reference']) == 500
    assert 'https://' not in normalized['markdown']
    assert_mapped(normalized, 'Authored fallback', 1)


def test_invalid_table_span_stays_failed_and_keeps_adjacent_source_blocks():
    body = '<p>Good before</p><table><tr><td rowspan=bad>' + image('Bad table label') + '</td></tr></table><p>Good after</p>'
    output, normalized = extract(body.encode())
    assert output.outcome == 'partially_succeeded'
    assert [unit.text for unit in output.units] == ['Good before', 'Good after']
    assert [(s.locator.block_index, s.error_code) for s in output.segments if s.status == 'failed'] == [(2, 'table_extraction_failed')]
    assert_mapped(normalized, 'Good after', 3)
