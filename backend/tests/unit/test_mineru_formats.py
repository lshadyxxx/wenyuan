"""EN-6 contracts; fake ZIPs are not real-provider verification."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.integrations.mineru import MinerUClient
from app.processing.engines import ParserInput
from app.processing.engines.mineru import MinerUEngine
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source import align

ROOT = Path(__file__).resolve().parents[3]


def archive(text, layout=None, extra=None):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as output:
        output.writestr('full.md', text)
        if layout is not None:
            output.writestr('fixture_content_list.json', json.dumps(layout, ensure_ascii=False))
        for name, content in (extra or {}).items():
            output.writestr(name, content)
    return buffer.getvalue()


def source(format, filename=None):
    path = next((ROOT / 'test-data' / format).glob('*.' + format))
    return ParserInput(path.read_bytes(), filename or path.name, format, None)


@pytest.mark.parametrize('extension', ['pdf', 'png', 'jpg', 'jpeg', 'docx', 'pptx', 'PDF', 'PNG'])
@pytest.mark.parametrize('mode', ['vlm', 'pipeline'])
def test_create_preserves_filename_mode_and_attempt_id(extension, mode, monkeypatch):
    client = MinerUClient(Settings(_env_file=None))
    calls = []
    def response(method, path, payload):
        calls.append((method, path, payload))
        return {'batch_id': 'stable-batch', 'file_urls': ['https://example.test/upload']}
    monkeypatch.setattr(client, '_json', response)
    filename = '设备 ' + chr(0x1f4c4) + '.' + extension
    assert client.create('attempt-id', filename, mode)[0] == 'stable-batch'
    assert calls == [('POST', '/file-urls/batch', {'files': [{'name': filename, 'data_id': 'attempt-id'}],
        'model_version': mode, 'is_ocr': True, 'enable_formula': True, 'enable_table': True, 'language': 'ch'})]


@pytest.mark.parametrize('filename,mode', [('a.xlsx', 'vlm'), ('a.doc', 'pipeline'), ('a.png.exe', 'vlm'), ('a.png', 'unknown')])
def test_create_rejects_undeclared_formats_without_submission(filename, mode, monkeypatch):
    client = MinerUClient(Settings(_env_file=None))
    monkeypatch.setattr(client, '_json', lambda *args: pytest.fail('must not submit'))
    with pytest.raises(ParserError) as caught:
        client.create('attempt', filename, mode)
    assert caught.value.code == 'unsupported_parser_format'


def test_optional_upload_mime_keeps_historical_pdf_request(monkeypatch):
    client = MinerUClient(Settings(_env_file=None))
    calls = []
    monkeypatch.setattr(client, '_request', lambda *args, **kwargs: calls.append((args, kwargs)))
    client.upload('https://example.test/pdf', b'PDF')
    client.upload('https://example.test/png', b'PNG', media_type='image/png')
    assert calls == [(('PUT', 'https://example.test/pdf'), {'body': b'PDF', 'limit': 1048576}),
                     (('PUT', 'https://example.test/png'), {'body': b'PNG', 'limit': 1048576, 'media_type': 'image/png'})]


@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_image_text_maps_to_original_resource_and_survives_replay(format):
    original = source(format)
    data = archive('设备点检编号：00123', [{'type': 'text', 'text': '设备点检编号：00123', 'page_idx': 0, 'bbox': [0, 0, 500, 500]}])
    output = MinerUEngine(Settings(_env_file=None)).to_output(data, original)
    assert output.outcome == 'succeeded'
    assert output.resources[original.filename] == original.content
    assert output.units[0].locator.model_dump(exclude_none=True) == {'kind': 'image', 'resource': original.filename, 'bbox': [0., 0., .5, .5]}
    assert output.segments[0].status == 'ok' and output.reported_pages is None
    assert deserialize_output(serialize_output(output)) == output
    parsed = process_result(output, None, Settings(_env_file=None), lambda name: '/private/' + name)
    assert parsed['locations'][0]['locator']['kind'] == 'image'
    assert parsed['page_states'] == []


@pytest.mark.parametrize('text', ['', '   ', '![image](images/photo.png)'])
def test_completed_image_without_text_is_valid_empty_segment(text):
    output = MinerUEngine(Settings(_env_file=None)).to_output(archive(text, []), source('png'))
    assert output.markdown == ''
    assert output.segments[0].status == 'empty' and output.segments[0].error_code is None
    assert output.outcome == 'failed'
    assert output.raw_artifact.data


@pytest.mark.parametrize('format,kind', [('docx', 'block'), ('pptx', 'slide')])
def test_office_source_units_come_from_original_ooxml(format, kind):
    from app.processing.engines.mineru.output import _office_units
    settings = Settings(_env_file=None)
    original = source(format)
    candidates, _ = _office_units(original, settings)
    assert candidates
    text = chr(10).join(unit.text for unit in candidates)
    data = archive(text, [{'type': 'text', 'text': unit.text, 'page_idx': 999} for unit in candidates])
    output = MinerUEngine(settings).to_output(data, original)
    assert output.units and all(unit.locator.kind == kind for unit in output.units)
    assert all(segment.locator.kind == kind for segment in output.segments)
    assert output.reported_pages is None
    assert align(output.markdown, output)


def test_unmatched_office_text_does_not_invent_source_locations():
    output = MinerUEngine(Settings(_env_file=None)).to_output(archive('供应商正文与原文完全不同', []), source('docx'))
    assert align(output.markdown, output) == [] and output.outcome == 'failed'
    assert all(segment.status in {'failed', 'empty'} for segment in output.segments)
    assert 'source_structure_not_reliably_mapped' in output.warnings


@pytest.mark.parametrize('extra,code', [({'../escape': b'bad'}, 'invalid_artifact_path'),
    ({'other_content_list.json': b'[]'}, 'ambiguous_layout')])
def test_archive_keeps_provider_security_checks(extra, code):
    with pytest.raises(ParserError) as caught:
        MinerUEngine(Settings(_env_file=None)).to_output(archive('正文', [], extra), source('png'))
    assert caught.value.code == code


def test_invalid_layout_is_not_treated_as_no_text():
    with pytest.raises(ParserError) as caught:
        MinerUEngine(Settings(_env_file=None)).to_output(archive('正文', {'unexpected': []}), source('png'))
    assert caught.value.code == 'invalid_layout'


def test_live_accepted_combinations_are_verified_but_still_require_credentials():
    from app.processing.formats import combination
    settings = Settings(_env_file=None, mineru_base_url='https://example.test', mineru_api_key='test-only')
    for format in ('png', 'jpg'):
        state = combination(format, 'mineru_cloud', settings)
        assert state.declared and state.verified and state.available and state.reason is None
        unavailable = combination(format, 'mineru_cloud', Settings(_env_file=None, mineru_api_key=''))
        assert unavailable.verified and not unavailable.available and 'mineru_api_key' in unavailable.reason


def test_provider_caption_is_not_image_ocr_body():
    data = archive('这是一张工厂图片', [{'type': 'image', 'image_caption': ['这是一张工厂图片']}])
    output = MinerUEngine(Settings(_env_file=None)).to_output(data, source('png'))
    assert output.markdown == '' and output.units == []
    assert output.segments[0].status == 'empty'


@pytest.mark.parametrize('media_type', [None, 'image/jpeg'])
def test_transport_sends_only_explicit_content_type(media_type, monkeypatch):
    import socket
    import urllib3
    calls = []
    class Response:
        status = 200
        def read(self, amount): return b''
        def close(self): pass
        def release_conn(self): pass
    class Pool:
        def __init__(self, *args, **kwargs): pass
        def urlopen(self, *args, **kwargs):
            calls.append(kwargs['headers'])
            return Response()
        def close(self): pass
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *args, **kwargs: [(None, None, None, None, ('8.8.8.8', 443))])
    monkeypatch.setattr(urllib3, 'HTTPSConnectionPool', Pool)
    client = MinerUClient(Settings(_env_file=None))
    client.upload('https://upload.example.test/signed', b'image', media_type=media_type)
    assert calls == [{'Host': 'upload.example.test', **({'Content-Type': media_type} if media_type else {})}]


def test_source_image_name_collision_preserves_both_resources():
    original = source('png')
    data = archive('正文', [{'type': 'text', 'text': '正文'}], {original.filename: b'provider crop'})
    output = MinerUEngine(Settings(_env_file=None)).to_output(data, original)
    assert output.resources[original.filename] == b'provider crop'
    assert output.resources['original/' + original.filename] == original.content
    assert output.segments[0].locator.resource == 'original/' + original.filename


def test_corrupt_source_image_cannot_become_valid_no_text():
    original = ParserInput(b'not an image', 'a.png', 'png', None)
    with pytest.raises(ParserError) as caught:
        MinerUEngine(Settings(_env_file=None)).to_output(archive('', []), original)
    assert caught.value.code == 'invalid_layout'


def small_pptx(*, notes=True):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as output:
        output.writestr('ppt/presentation.xml', '<p:presentation xmlns:p="urn:p" xmlns:r="urn:r"><p:sldIdLst><p:sldId r:id="rId1"/></p:sldIdLst></p:presentation>')
        output.writestr('ppt/_rels/presentation.xml.rels', '<Relationships><Relationship Id="rId1" Target="slides/slide1.xml"/></Relationships>')
        output.writestr('ppt/slides/slide1.xml', '<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><p:cSld><p:spTree><p:sp><a:p><a:r><a:t>可见标题</a:t></a:r></a:p><a:p><a:r><a:t>第二段正文</a:t></a:r></a:p></p:sp></p:spTree></p:cSld></p:sld>')
        if notes:
            output.writestr('ppt/slides/_rels/slide1.xml.rels', '<Relationships><Relationship Type="urn:office/notesSlide" Target="../notesSlides/notesSlide1.xml"/></Relationships>')
            output.writestr('ppt/notesSlides/notesSlide1.xml', '<p:notes xmlns:p="urn:p" xmlns:a="urn:a"><p:sp><p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr><a:p><a:r><a:t>演讲者的补充说明</a:t></a:r></a:p></p:sp><p:sp><p:nvSpPr><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr><a:p><a:r><a:t>99</a:t></a:r></a:p></p:sp></p:notes>')
    return ParserInput(buffer.getvalue(), 'notes.pptx', 'pptx', None)


def test_pptx_notes_keep_distinct_locator_and_exclude_slide_number():
    original = small_pptx()
    output = MinerUEngine(Settings(_env_file=None)).to_output(archive('可见标题 第二段正文 演讲者的补充说明', []), original)
    assert output.outcome == 'succeeded'
    assert [unit.locator.part for unit in output.units] == ['visible', 'visible', 'notes']
    assert all(unit.text != '99' for unit in output.units)
    assert [location['locator']['part'] for location in align(output.markdown, output)] == ['visible', 'visible', 'notes']


def test_pptx_omitted_notes_are_reported_as_failed_not_invented_body():
    original = small_pptx()
    output = MinerUEngine(Settings(_env_file=None)).to_output(archive('可见标题 第二段正文', []), original)
    assert output.outcome == 'partially_succeeded'
    assert output.segments[1].locator.part == 'notes'
    assert output.segments[1].status == 'failed'
    assert '演讲者的补充说明' not in output.markdown


def test_one_matching_heading_does_not_verify_an_entire_slide():
    output = MinerUEngine(Settings(_env_file=None)).to_output(archive('可见标题', []), small_pptx(notes=False))
    assert output.outcome == 'partially_succeeded'
    assert output.segments[0].provider_status == 'unverified'
    assert len(align(output.markdown, output)) == 1


def test_invalid_original_office_structure_is_rejected():
    original = ParserInput(archive('正文'), 'broken.docx', 'docx', None)
    with pytest.raises(ParserError) as caught:
        MinerUEngine(Settings(_env_file=None)).to_output(archive('正文', []), original)
    assert caught.value.code == 'invalid_layout'


def test_failed_provider_poll_is_not_converted_to_empty_recognition(monkeypatch):
    client = MinerUClient(Settings(_env_file=None))
    monkeypatch.setattr(client, '_json', lambda *args: {'extract_result': [{'data_id': 'attempt', 'file_name': 'image.png', 'state': 'failed'}]})
    item = client.poll('batch', 'attempt', 'image.png')
    assert item['state'] == 'failed' and 'full_zip_url' not in item


def test_engine_handles_pdf_through_unchanged_04a_adapter():
    from app.processing.normalization.result import mineru_zip_to_output
    settings = Settings(_env_file=None)
    data = (Path(__file__).resolve().parents[1] / 'fixtures/parser_alignment/rich-legacy/result.zip').read_bytes()
    original = ParserInput(b'PDF', 'original.pdf', 'pdf', 2)
    engine = MinerUEngine(settings)
    assert engine.to_output(data, original) == mineru_zip_to_output(data, 2, settings)


def test_mixed_provider_image_caption_does_not_leak_into_ocr_text():
    data = archive('设备编号EQ-003 图片内容是蓝色工厂', [
        {'type': 'text', 'text': '设备编号EQ-003'},
        {'type': 'image', 'image_caption': ['图片内容是蓝色工厂']}])
    output = MinerUEngine(Settings(_env_file=None)).to_output(data, source('png'))
    assert output.markdown == '设备编号EQ-003'
    assert output.segments[0].status == 'ok'


def test_duplicate_caption_cannot_erase_recognized_text():
    data = archive('设备编号EQ-003', [{'type': 'text', 'text': '设备编号EQ-003'},
        {'type': 'image', 'image_caption': ['设备编号EQ-003']}])
    output = MinerUEngine(Settings(_env_file=None)).to_output(data, source('png'))
    assert output.markdown == '设备编号EQ-003' and output.segments[0].status == 'ok'


def test_mode_capabilities_are_owned_by_engine_and_limited_to_real_formats(monkeypatch):
    from app.processing.formats import registry
    from app.processing.engines.mineru import format_options
    settings = Settings(_env_file=None, mineru_default_mode='pipeline')
    for format in ('pdf', 'png', 'jpg', 'docx', 'pptx'):
        assert format_options(format, settings) == {'mineru_mode': {
            'values': ['vlm', 'pipeline'], 'default': 'pipeline'}}
    assert format_options('xlsx', settings) == {}
    assert format_options('unknown', settings) == {}
    monkeypatch.setattr(registry, '_options', dict(registry._options))
    registry.register_options('mineru_cloud', lambda format, settings: {'only_png': True} if format == 'png' else {})
    capabilities = registry.format_capabilities(settings)
    for format in capabilities:
        for engine in format['engines']:
            assert engine['options'] == ({'only_png': True} if format['format'] == 'png' and engine['engine'] == 'mineru_cloud' else {})
    with pytest.raises(ValueError):
        registry.register_options('unknown', lambda format, settings: {})


def test_capabilities_load_engine_declarations_without_application_import():
    import json
    import os
    import subprocess
    import sys
    backend = Path(__file__).resolve().parents[2]
    code = """
import json
from app.core.config import Settings
from app.processing.formats import format_capabilities
settings = Settings(_env_file=None, mineru_base_url='https://example.test', mineru_api_key='test-only')
print(json.dumps([(item['format'], engine['available'], engine['options']) for item in format_capabilities(settings)
    for engine in item['engines'] if engine['engine'] == 'mineru_cloud']))
"""
    result = subprocess.run([sys.executable, '-c', code], cwd=backend, capture_output=True, text=True,
        env={**os.environ, 'PYTHONPATH': str(backend)}, timeout=60, check=True)
    capabilities = json.loads(result.stdout)
    assert {format for format, _, _ in capabilities} == {'pdf', 'png', 'jpg', 'docx', 'pptx'}
    assert {format for format, available, _ in capabilities if available} == {'pdf', 'png', 'jpg'}
    assert all(options['mineru_mode']['values'] == ['vlm', 'pipeline']
        for _, _, options in capabilities)


def test_unaccepted_office_mineru_routes_stay_closed_with_precise_reason():
    from app.processing.formats import combination
    settings = Settings(_env_file=None, mineru_base_url='https://example.test', mineru_api_key='test-only')
    for format in ('docx', 'pptx'):
        state = combination(format, 'mineru_cloud', settings)
        assert state.declared and not state.verified and not state.available
        assert '来源覆盖验收未通过' in state.reason
        assert MinerUEngine(settings).supports(format)  # frozen historical replay
