"""EN-7 page evidence tests use real rendering, with explicitly fake OCR."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
import pypdfium2 as pdfium

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin import BuiltinEngine
from app.processing.engines.builtin import pdf
from app.processing.formats import combination
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.result import validate_result
from support.builtin_pdf import add_page, pdf_bytes


class FakeVision:
    def __init__(self, results=('Scanned equipment 00123',)):
        self.results = iter(results)
        self.calls = []

    def transcribe(self, content, media_type):
        with Image.open(BytesIO(content)) as image:
            image.load()
            assert image.size[0] > 0 and image.size[1] > 0
        assert media_type == 'image/png'
        self.calls.append(content)
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def settings(**options):
    return Settings(_env_file=None, vision_model_base_url='https://fake.example/v1',
        vision_model_api_key='test-only', vision_model_name='fake-vision', **options)


def source(kinds=('native', 'scanned', 'blank'), force=False):
    return ParserInput(pdf_bytes(kinds), 'sample.pdf', 'pdf', len(kinds), {'pdf_force_scanned': force})


def test_native_scanned_and_blank_pages_have_original_page_locators_and_replay():
    model, config = FakeVision(), settings()
    output = BuiltinEngine(config, vision_client=model).parse(source())
    assert len(model.calls) == 1
    assert [s.status for s in output.segments] == ['ok', 'ok', 'empty']
    assert [s.locator.page for s in output.segments] == [1, 2, 3]
    assert [u.locator.page for u in output.units] == [1, 2]
    assert 'Native equipment EQ-2026-001' in output.markdown
    assert 'Scanned equipment 00123' in output.markdown
    assert output.resources == {'images/page-0002.png': model.calls[0]}
    assert deserialize_output(serialize_output(output)) == output
    result = validate_result(output, 3, config)
    assert result['parse_outcome'] == 'succeeded' and result['parsed_pages'] == 3
    assert {loc['page'] for loc in result['locations']} == {1, 2}
    assert [r['mode'] for r in json.loads(output.raw_artifact.data)['pages']] == ['native', 'scanned', 'native']


@pytest.mark.parametrize('kind,calls', [('scan_layer', 1), ('sparse', 1), ('logo', 0), ('native', 0), ('blank', 0)])
def test_page_classification_uses_image_coverage_even_with_text_layer(kind, calls):
    model = FakeVision()
    output = pdf.parse(source((kind,)), settings(), client=model)
    assert len(model.calls) == calls
    if kind == 'scan_layer':
        assert 'Native equipment' not in output.markdown
        assert output.units[0].text == 'Scanned equipment 00123'


def test_force_scanned_bypasses_native_extraction_and_optional_enrichment(monkeypatch):
    monkeypatch.setattr(pdf, '_native_text', lambda *args: pytest.fail('must not extract forced text'))
    model = FakeVision(('Recognized first', ''))
    item = source(('native', 'blank'), force=True)
    item.options.update(image_enrichment=False, description_language='en', custom_instructions='caption only')
    output = pdf.parse(item, settings(), client=model)
    assert len(model.calls) == 2
    assert [s.status for s in output.segments] == ['ok', 'empty']
    assert output.markdown == 'Recognized first'
    assert set(output.resources) == {'images/page-0001.png', 'images/page-0002.png'}


def test_tri_state_keeps_successful_text_and_failed_page_error():
    model = FakeVision(('OCR success', ParserError('vision_timeout', 'test-only', True), ''))
    output = pdf.parse(source(('scanned', 'scanned', 'scanned')), settings(), client=model)
    assert [s.status for s in output.segments] == ['ok', 'failed', 'empty']
    assert output.segments[1].error_code == 'vision_timeout'
    assert output.diagnostics[0].locator.page == 2
    assert output.diagnostics[0].details == {'error_code': 'vision_timeout'}
    assert len(output.resources) == 3 and len(output.units) == 1
    assert validate_result(output, 3, settings())['parse_outcome'] == 'partially_succeeded'


@pytest.mark.parametrize('result,code', [('', 'no_text_content'), (ParserError('vision_invalid_output', 'invalid'), 'vision_invalid_output')])
def test_no_body_retains_shared_empty_and_failed_error_codes(result, code):
    output = pdf.parse(source(('scanned',)), settings(), client=FakeVision((result,)))
    with pytest.raises(ParserError) as caught:
        validate_result(output, 1, settings())
    assert caught.value.code == code
    assert caught.value.retryable == (code != 'no_text_content')


def test_missing_vision_is_page_failure_but_native_text_survives():
    output = pdf.parse(source(('native', 'scanned')), Settings(_env_file=None))
    assert [s.status for s in output.segments] == ['ok', 'failed']
    assert output.segments[1].error_code == 'vision_not_configured'
    assert output.outcome == 'partially_succeeded' and len(output.resources) == 1


def test_selected_pages_only_open_render_and_recognize_original_numbers(monkeypatch):
    opened, rendered = [], []
    original_open, original_render = pdfium.PdfDocument.__getitem__, pdf._render_page
    def open_page(document, index):
        opened.append(index + 1)
        return original_open(document, index)
    def render(page, config):
        rendered.append(opened[-1])
        return original_render(page, config)
    monkeypatch.setattr(pdfium.PdfDocument, '__getitem__', open_page)
    monkeypatch.setattr(pdf, '_render_page', render)
    item = source(('scanned', 'scanned', 'native', 'scanned', 'blank'))
    model = FakeVision(('Retry page 2', 'Retry page 4'))
    output = pdf.parse_pages(item, settings(), pages={4, 2}, client=model)
    assert opened == rendered == [2, 4] and len(model.calls) == 2
    assert [s.locator.page for s in output.segments] == [2, 4]
    assert [u.locator.page for u in output.units] == [2, 4]
    assert set(output.resources) == {'images/page-0002.png', 'images/page-0004.png'}
    assert [r['page'] for r in json.loads(output.raw_artifact.data)['pages']] == [2, 4]


@pytest.mark.parametrize('pages', [set(), {0}, {-1}, {4}, {True}, {1.0}, {'2'}])
def test_invalid_selection_rejected_before_any_page_processing(monkeypatch, pages):
    monkeypatch.setattr(pdfium.PdfDocument, '__getitem__', lambda *args: pytest.fail('invalid selection touched page'))
    with pytest.raises(ParserError) as caught:
        pdf.parse_pages(source(), settings(), pages=pages, client=FakeVision())
    assert caught.value.code == 'invalid_source_page'


def test_real_corpus_native_and_rendered_scan_follow_same_page_contract():
    original = Path(__file__).resolve().parents[3] / 'test-data/pdf/01-table-parsing-text.pdf'
    writer = PdfWriter()
    writer.add_page(PdfReader(original).pages[0])
    with pdfium.PdfDocument(original.read_bytes()) as document:
        with closing(document[0]) as page:
            with closing(page.render(scale=1)) as bitmap:
                with bitmap.to_pil() as image:
                    add_page(writer, 'scanned', image=image)
    stream = BytesIO()
    writer.write(stream)
    model = FakeVision(('Synthetic OCR for rendered corpus page',))
    output = pdf.parse(ParserInput(stream.getvalue(), 'mixed-corpus.pdf', 'pdf', 2), settings(), client=model)
    result = validate_result(output, 2, settings())
    assert [s.status for s in output.segments] == ['ok', 'ok'] and len(model.calls) == 1
    assert {loc['page'] for loc in result['locations']} == {1, 2}


def test_live_verified_builtin_pdf_combination_is_open_when_configured():
    state = combination('pdf', 'builtin', settings())
    assert state.declared and state.verified and state.available
    assert state.reason is None


def test_rendering_scales_to_pixel_budget():
    model = FakeVision()
    pdf.parse(source(('scanned',)), settings(upload_probe_max_image_pixels=10000), client=model)
    with Image.open(BytesIO(model.calls[0])) as image:
        assert image.width * image.height <= 10000


@pytest.mark.parametrize('limit', ['parser_max_expanded_bytes', 'parser_max_archive_files', 'parser_max_text_codepoints', 'parser_max_zip_bytes'])
def test_budgets_fail_closed(limit):
    config = settings()
    setattr(config, limit, 1)
    with pytest.raises(ParserError) as caught:
        pdf.parse(source(('scanned', 'scanned')), config, client=FakeVision(('First page', 'Second page')))
    assert caught.value.code in {'archive_budget_exceeded', 'invalid_markdown'}


def test_selected_force_scan_only_renders_requested_native_page(monkeypatch):
    opened = []
    original = pdfium.PdfDocument.__getitem__
    def tracked(document, index):
        opened.append(index + 1)
        return original(document, index)
    monkeypatch.setattr(pdfium.PdfDocument, '__getitem__', tracked)
    model = FakeVision(('Selected native page transcription',))
    output = pdf.parse_pages(source(('native', 'native', 'native'), force=True), settings(), pages={3}, client=model)
    assert opened == [3] and len(model.calls) == 1
    assert output.units[0].locator.page == output.segments[0].locator.page == 3
    assert set(output.resources) == {'images/page-0003.png'}


def test_page_render_failure_keeps_native_and_later_success(monkeypatch):
    original, calls = pdf._render_page, []
    def fail_first(page, config):
        calls.append(1)
        if len(calls) == 1:
            raise OSError('private diagnostic must not leak')
        return original(page, config)
    monkeypatch.setattr(pdf, '_render_page', fail_first)
    output = pdf.parse(source(('native', 'scanned', 'scanned')), settings(), client=FakeVision())
    assert [s.status for s in output.segments] == ['ok', 'failed', 'ok']
    assert output.segments[1].error_code == 'recognition_failed'
    assert [u.locator.page for u in output.units] == [1, 3]
    assert b'private diagnostic' not in output.raw_artifact.data


@pytest.mark.parametrize('page_count', [None, True, 0, 1, 4])
def test_source_page_count_must_match_verified_original(page_count):
    item = source()
    item = ParserInput(item.content, item.filename, item.format, page_count, item.options)
    with pytest.raises(ParserError) as caught:
        pdf.parse(item, settings())
    assert caught.value.code == 'invalid_source_page'


def test_corrupt_and_encrypted_pdf_rejected_without_model_calls():
    model = FakeVision()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt('test-only-password')
    encrypted = BytesIO()
    writer.write(encrypted)
    for content in (b'not a PDF', encrypted.getvalue()):
        with pytest.raises(ParserError) as caught:
            pdf.parse(ParserInput(content, 'bad.pdf', 'pdf', 1), settings(), client=model)
        assert caught.value.code == 'invalid_archive'
    assert model.calls == []


def test_pdf_dependency_check_does_not_import_integrations(monkeypatch):
    monkeypatch.setattr(pdf, 'find_spec', lambda name: None)
    assert 'pypdfium2' in pdf.availability(settings())
    with pytest.raises(ParserError) as caught:
        pdf.parse(source(), settings())
    assert caught.value.code == 'parser_not_configured'


def test_failed_page_retry_reuses_successful_page_evidence_without_opening_it(monkeypatch):
    item, config = source(('scanned', 'scanned', 'scanned', 'blank')), settings()
    previous = pdf.parse(item, config, client=FakeVision(('Saved page 1', ParserError('vision_timeout', 'test-only'), 'Saved page 3')))
    opened = []
    original = pdfium.PdfDocument.__getitem__
    def tracked(document, index):
        opened.append(index + 1)
        return original(document, index)
    monkeypatch.setattr(pdfium.PdfDocument, '__getitem__', tracked)
    model = FakeVision(('Recovered page 2',))
    merged = pdf.FailedPageRetry(config, previous, [2], model).parse(item)
    assert opened == [2] and len(model.calls) == 1
    assert merged.markdown == (chr(10) * 2).join(['Saved page 1', 'Recovered page 2', 'Saved page 3'])
    assert [s.status for s in merged.segments] == ['ok', 'ok', 'ok', 'empty']
    assert merged.resources['images/page-0001.png'] == previous.resources['images/page-0001.png']
    assert merged.resources['images/page-0003.png'] == previous.resources['images/page-0003.png']
    assert merged.units[0] == previous.units[0] and merged.units[2] == previous.units[1]
    assert merged.diagnostics == [] and merged.reported_pages == 4
    raw = json.loads(merged.raw_artifact.data)
    assert [r['status'] for r in raw['pages']] == ['ok', 'ok', 'ok', 'empty']
    saved_records = json.loads(previous.raw_artifact.data)['pages']
    assert raw['pages'][0] == saved_records[0] and raw['pages'][2:] == saved_records[2:]
    assert deserialize_output(serialize_output(merged)) == merged
