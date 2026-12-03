from io import BytesIO
import base64
import json

from PIL import Image

from app.core.config import Settings
from app.integrations.models.vision import VisionClient
from app.processing.engines.registry import get_engine
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.result import validate_result
from support.vision import vision_server
from pathlib import Path
from zipfile import ZipFile
from app.processing.engines import ParserInput


def archive(text, layout=None, extra=None):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as output:
        output.writestr('full.md', text)
        if layout is not None:
            output.writestr('fixture_content_list.json', json.dumps(layout, ensure_ascii=False))
        for name, content in (extra or {}).items():
            output.writestr(name, content)
    return buffer.getvalue()


def source(format):
    path = Path(__file__).resolve().parents[3] / 'test-data' / format / ('01-equipment-inspection.' + format)
    return ParserInput(path.read_bytes(), path.name, format, None)



def test_figure_text_is_supplemented_with_original_bbox_and_audit():
    original = source('png')
    data = archive('设备 EQ-003', [
        {'type': 'text', 'text': '设备 EQ-003', 'bbox': [0, 0, 900, 300]},
        {'type': 'image', 'bbox': [45, 378, 946, 730], 'image_caption': ['机房示意图']},
    ])
    with vision_server('网关 GW-01') as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        parser_settings = settings.model_copy(update={'vision_model_base_url': 'http://127.0.0.1:1/v1'})
        parser = get_engine('mineru_cloud', parser_settings, vision_client=VisionClient(settings))
        output = parser.to_output(data, original)
        assert 'GW-01' in output.markdown
        assert len(remote.requests) == 1
        crop = base64.b64decode(remote.requests[0]['payload']['messages'][1]['content'][0]['image_url']['url'].split(',')[1])
        with Image.open(BytesIO(crop)) as image:
            assert image.size == (1442, 371)
    assert output.outcome == 'succeeded'
    assert output.raw_artifact.data == data
    assert output.resources[original.filename] == original.content
    unit = next(unit for unit in output.units if 'GW-01' in unit.text)
    assert unit.source_id.startswith('mineru:vision:')
    assert unit.locator.model_dump(exclude_none=True) == {
        'kind': 'image', 'resource': original.filename, 'bbox': [.045, .378, .946, .730]}
    result = validate_result(output, None, settings)
    assert any('GW-01' in output.markdown[hit['start']:hit['end']] and hit['locator']['bbox'] == [.045, .378, .946, .730]
               for hit in result['locations'])
    audit = next(json.loads(value) for name, value in output.artifacts.items() if 'figure-ocr' in name)
    assert audit['regions'][0]['text'] == '网关 GW-01'
    assert audit['regions'][0]['method'] == 'vision_ocr'
    assert audit['model'] == 'test-vision'
    assert 'test-only' not in json.dumps(audit)
    assert deserialize_output(serialize_output(output)) == output
import pytest


@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_supplement_does_not_duplicate_existing_provider_body(format):
    original = source(format)
    data = archive('设备 EQ-003', [
        {'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'figure', 'bbox': [0, 400, 900, 800]},
    ])
    with vision_server(chr(10).join(['设备 EQ-003', '网关 GW-01'])) as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, original)
    assert output.markdown.count('设备 EQ-003') == 1
    assert '网关 GW-01' in output.markdown
    assert next(unit for unit in output.units if unit.source_id.startswith('mineru:vision:')).text == '网关 GW-01'


@pytest.mark.parametrize('bbox', [None, [1, 2, 0, 4], [0, 0, 1001, 500]])
def test_invalid_figure_geometry_keeps_provider_text_and_blocks_complete_result(bbox):
    original = source('png')
    data = archive('设备 EQ-003', [
        {'type': 'text', 'text': '设备 EQ-003'}, {'type': 'image', 'bbox': bbox},
    ])
    output = get_engine('mineru_cloud', Settings(_env_file=None)).to_output(data, original)
    assert output.markdown == '设备 EQ-003'
    assert output.outcome == 'partially_succeeded'
    failed = [segment for segment in output.segments if segment.status == 'failed']
    assert len(failed) == 1 and failed[0].error_code == 'invalid_layout'
    assert any(item.code == 'recognition_failed' for item in output.diagnostics)
    assert validate_result(output, None, Settings(_env_file=None))['parse_outcome'] == 'partially_succeeded'


@pytest.mark.parametrize('text,status,expected', [
    ('No text content.', 200, 'empty'), ('', 200, 'vision_invalid_output'),
    ('unused', 401, 'vision_authentication_failed'), ('unused', 429, 'vision_rate_limited')])
def test_figure_empty_and_model_failure_preserve_successful_provider_text(text, status, expected):
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    with vision_server(text, status) as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, source('jpg'))
    assert output.markdown == '设备 EQ-003'
    region = output.segments[-1]
    assert region.status == ('empty' if expected == 'empty' else 'failed')
    assert region.error_code == (None if expected == 'empty' else expected)
    assert output.outcome == ('succeeded' if expected == 'empty' else 'partially_succeeded')


def test_missing_vision_configuration_is_a_missing_region_not_full_success():
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    output = get_engine('mineru_cloud', Settings(_env_file=None)).to_output(data, source('png'))
    assert output.outcome == 'partially_succeeded'
    assert output.segments[-1].error_code == 'vision_not_configured'
    assert any(item.details.get('error_code') == 'vision_not_configured' for item in output.diagnostics)

def test_duplicate_regions_are_recognized_once_and_region_limit_is_explicit():
    figures = [{'type': 'image', 'bbox': [i * 100, 400, i * 100 + 90, 500]} for i in range(9)]
    figures.insert(1, dict(figures[0]))
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'}, *figures])
    with vision_server('No text content.') as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, source('png'))
        assert len(remote.requests) == 8
    assert output.outcome == 'partially_succeeded'
    assert output.segments[-1].error_code == 'archive_budget_exceeded'
    assert len(output.segments) == 10


def test_original_pixel_limit_and_timed_out_supplement_do_not_hide_missing_region():
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    with vision_server('网关 GW-01') as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only', upload_probe_max_image_pixels=100)
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, source('png'))
        assert output.segments[-1].error_code == 'archive_budget_exceeded'
        assert not remote.requests
        settings.upload_probe_max_image_pixels = 40_000_000
        settings.parser_local_timeout_seconds = .01
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, source('png'))
    assert output.outcome == 'partially_succeeded'
    assert output.segments[-1].error_code == 'vision_timeout'


def test_historical_mineru_v1_raw_replay_never_acquires_new_visual_text():
    from dataclasses import replace
    original = replace(source('png'), config_snapshot={'parser_runtime': {'adapter_version': 'mineru-cloud-v1'}})
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    with vision_server('网关 GW-01') as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, original)
        assert not remote.requests
    assert output.markdown == '设备 EQ-003' and len(output.segments) == 1
    assert not any('figure-ocr' in name for name in output.artifacts)

def test_figure_only_image_recovers_text_without_provider_caption():
    original = source('jpg')
    data = archive('![figure](images/crop.jpg) 图片说明', [
        {'type': 'image', 'image_caption': ['图片说明'], 'bbox': [0, 0, 1000, 1000]}])
    with vision_server('网关 GW-01') as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only')
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, original)
    assert output.markdown == '网关 GW-01'
    assert output.outcome == 'succeeded'
    assert len(output.units) == 1 and output.units[0].locator.bbox == [0., 0., 1., 1.]


def test_saved_raw_legacy_without_version_is_offline_but_v2_requires_envelope():
    from dataclasses import replace
    from app.core.parsing_errors import ParserError
    from app.modules.ingestion.generations import saved_output
    original = source('png')
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    settings = Settings(_env_file=None)
    output = saved_output(data, '__raw_result.zip', original, settings)
    assert output.outcome == 'succeeded' and len(output.segments) == 1
    original = replace(original, config_snapshot={'parser_runtime': {'adapter_version': 'mineru-cloud-v2'}})
    with pytest.raises(ParserError) as caught:
        saved_output(data, '__raw_result.zip', original, settings)
    assert caught.value.code == 'saved_artifact_missing'


def test_reserved_supplement_evidence_never_overwrites_provider_artifact():
    from app.core.parsing_errors import ParserError
    data = archive('设备 EQ-003', [{'type': 'text', 'text': '设备 EQ-003'},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}], {'__mineru-figure-ocr.json': b'provider evidence'})
    with pytest.raises(ParserError) as caught:
        get_engine('mineru_cloud', Settings(_env_file=None)).to_output(data, source('png'))
    assert caught.value.code == 'artifact_identity_conflict'

def test_supplement_cannot_discard_provider_text_by_exceeding_total_text_budget():
    text = '设备 EQ-003 ' + '校准' * 495
    data = archive(text, [{'type': 'text', 'text': text},
        {'type': 'image', 'bbox': [0, 400, 900, 800]}])
    with vision_server('网关 GW-01 ' + '机柜' * 100) as remote:
        settings = Settings(_env_file=None, vision_model_base_url=remote.base_url,
            vision_model_name='test-vision', vision_model_api_key='test-only', parser_max_text_codepoints=1024)
        output = get_engine('mineru_cloud', settings, vision_client=VisionClient(settings)).to_output(data, source('png'))
    assert output.markdown == text
    assert output.outcome == 'partially_succeeded'
    assert output.segments[-1].error_code == 'vision_invalid_output'
    assert validate_result(output, None, settings)['markdown'] == text
