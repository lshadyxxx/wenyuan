import pickle

import pytest

from app.integrations.models.vision import VisionClient

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.image_ocr import vision_availability
from app.processing.engines.errors import ERROR_CODES, public_error_message
from app.processing.engines.registry import get_engine
from app.processing.normalization.output import ParsedOutput, deserialize_output, serialize_output
from app.processing.normalization.result import validate_result
from support.vision import image_bytes, vision_server


@pytest.mark.parametrize('engine', ['lightweight', 'builtin'])
@pytest.mark.parametrize('format', ['png', 'jpg'])
@pytest.mark.parametrize('text,status,code', [
    ('编号 00123\n金额 2514.00', 'ok', None),
    ('No text content.', 'empty', 'no_text_content'),
    ('', 'failed', 'vision_invalid_output'),
])
def test_image_handlers_tri_state_preserve_source_and_replay(engine, format, text, status, code):
    with vision_server(text) as provider:
        settings = Settings(_env_file=None, vision_model_base_url=provider.base_url,
            vision_model_name='fake-vision', vision_model_api_key='fake-key')
        parser = get_engine(engine, settings, vision_client=VisionClient(settings))
        parser = pickle.loads(pickle.dumps(parser))
        assert vars(parser.vision_client).keys() == {'settings'}
        assert parser.supports(format) and parser.check_available() is None
        source = ParserInput(image_bytes(format), '../untrusted filename.' + format, format, None,
            options={'image_enrichment': True, 'description_language': 'en', 'custom_instructions': 'describe this'})
        output = parser.parse(source)
        assert len(provider.requests) == 1
        assert 'describe this' not in str(provider.requests)
    assert output.segments[0].status == status
    locator = {'kind': 'image', 'resource': 'images/original.' + format}
    assert output.segments[0].locator.model_dump(exclude_none=True) == locator
    assert output.resources == {locator['resource']: source.content}
    assert deserialize_output(serialize_output(output)) == output
    if code:
        assert output.markdown == '' and output.units == []
        with pytest.raises(ParserError) as error:
            validate_result(output, None, settings)
        assert error.value.code == code
        assert error.value.retryable == (status == 'failed')
        assert code in ERROR_CODES
    else:
        result = validate_result(output, None, settings)
        assert result['markdown'] == text and result['parse_outcome'] == 'succeeded'
        assert result['locations'][0]['locator'] == locator
        assert result['readable_images'][locator['resource']]


@pytest.mark.parametrize('engine', ['lightweight', 'builtin'])
def test_missing_model_configuration_is_explicit_and_retains_original(engine):
    settings = Settings(_env_file=None)
    parser = get_engine(engine, settings, vision_client=VisionClient(settings))
    assert 'vision_model_base_url' in vision_availability(settings)
    if engine == 'lightweight':
        from app.processing.formats import combination
        for format in ('png', 'jpg'):
            state = combination(format, engine, settings)
            assert state.verified and not state.available and "vision_model_base_url" in state.reason
            image = parser.parse(ParserInput(image_bytes(format), 'source.' + format, format, None))
            assert image.segments[0].status == 'failed'
            assert image.segments[0].error_code == 'vision_not_configured'
    else:
        assert parser.check_available() is None
    content = image_bytes()
    output = parser.parse(ParserInput(content, 'source.png', 'png', None))
    assert output.segments[0].status == 'failed'
    assert output.segments[0].error_code == 'vision_not_configured'
    assert content in output.resources.values()
    assert output.diagnostics[0].code == 'recognition_failed'


def make_output(segments, markdown=''):
    return ParsedOutput(markdown=markdown, resources={}, units=[], diagnostics=[],
        segments=[{'locator': {'kind': 'page', 'page': i + 1}, **segment}
                  for i, segment in enumerate(segments)],
        raw_artifact={'data': b'raw', 'extension': 'txt', 'media_type': 'text/plain'})


@pytest.mark.parametrize('segments,code,retryable', [
    ([{'status': 'empty'}], 'no_text_content', False),
    ([{'status': 'empty'}, {'status': 'empty'}], 'no_text_content', False),
    ([{'status': 'empty'}, {'status': 'failed', 'error_code': 'recognition_failed'}], 'recognition_failed', True),
    ([{'status': 'failed', 'error_code': 'vision_timeout'}, {'status': 'empty'}], 'vision_timeout', True),
    ([{'status': 'ok'}], 'invalid_markdown', False),
    ([{'status': 'ok'}, {'status': 'empty'}], 'invalid_markdown', False),
])
def test_no_body_classification_uses_segments_without_empty_success(segments, code, retryable):
    with pytest.raises(ParserError) as error:
        validate_result(make_output(segments), len(segments), Settings(_env_file=None))
    assert (error.value.code, error.value.retryable) == (code, retryable)


def test_successful_and_partial_pdf_behavior_is_unchanged():
    settings = Settings(_env_file=None)
    assert validate_result(make_output([{'status': 'ok'}], 'PDF 原有正文'), 1, settings)['parse_outcome'] == 'succeeded'
    partial = make_output([{'status': 'ok'}, {'status': 'failed', 'error_code': 'recognition_failed'}], '第一页正文')
    assert validate_result(partial, 2, settings)['parse_outcome'] == 'partially_succeeded'
    assert public_error_message('no_text_content') == '已完成识别，未发现可提取文字'
