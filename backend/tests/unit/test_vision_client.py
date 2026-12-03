"""Vision transport and OCR output validation; no live-model verification claims."""
from contextlib import contextmanager
from unittest.mock import patch
import pickle

import base64
import json

import httpx
import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.integrations.models.vision import OCR_PROMPT, VisionClient, availability, validate_ocr_text


@contextmanager
def mock_transport(handler):
    real_client = httpx.Client
    clients = []
    def create(**kwargs):
        client = real_client(transport=httpx.MockTransport(handler), **kwargs)
        clients.append(client)
        return client
    with patch('app.integrations.models.vision.httpx.Client', side_effect=create):
        yield clients
    assert all(client.is_closed for client in clients)


def configured(**kwargs):
    return Settings(_env_file=None, vision_model_base_url='https://vision.example/v1',
                    vision_model_name='vision-test', vision_model_api_key='test-secret', **kwargs)


def response(text, **overrides):
    return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop', **overrides}]}


def test_client_sends_only_fixed_transcription_prompt_and_image(caplog):
    observed = []
    def handle(request):
        observed.append(request)
        return httpx.Response(200, json=response('编号 00123\n温度 25.3°C'))
    with mock_transport(handle):
        client = VisionClient(configured())
        assert client.transcribe(b'private-image', 'image/png') == '编号 00123\n温度 25.3°C'
    request = observed[0]
    assert str(request.url) == 'https://vision.example/v1/chat/completions'
    assert request.headers['authorization'] == 'Bearer test-secret'
    payload = json.loads(request.content)
    assert payload['messages'][0] == {'role': 'system', 'content': OCR_PROMPT}
    assert 'descriptions of the image' in OCR_PROMPT
    assert payload['messages'][1]['content'][0]['image_url']['url'] == (
        'data:image/png;base64,' + base64.b64encode(b'private-image').decode())
    assert payload['stream'] is False
    assert not any(value in caplog.text for value in ('test-secret', 'private-image', 'cHJpdmF0ZS1pbWFnZQ=='))


@pytest.mark.parametrize('status,code,retryable', [
    (401, 'vision_authentication_failed', False), (403, 'vision_authentication_failed', False),
    (429, 'vision_rate_limited', True), (408, 'vision_timeout', True),
    (500, 'vision_unavailable', True), (400, 'vision_unavailable', False),
    (302, 'vision_unavailable', False),
])
def test_http_error_classification_is_sanitized(status, code, retryable, caplog):
    with mock_transport(lambda r: httpx.Response(status, text='secret-image-secret-key')):
        with pytest.raises(ParserError) as error:
            VisionClient(configured()).transcribe(b'image', 'image/jpeg')
    assert (error.value.code, error.value.retryable) == (code, retryable)
    assert 'secret-image-secret-key' not in str(error.value) + caplog.text


@pytest.mark.parametrize('exception,code', [(httpx.ReadTimeout, 'vision_timeout'),
                                           (httpx.ConnectError, 'vision_unavailable')])
def test_transport_failures_are_safe(exception, code):
    def handle(request):
        raise exception('secret credentials and data', request=request)
    with mock_transport(handle):
        with pytest.raises(ParserError) as error:
            VisionClient(configured()).transcribe(b'image', 'image/png')
    assert error.value.code == code and error.value.retryable
    assert 'secret credentials' not in str(error.value)


def test_missing_config_does_not_send_request_and_timeout_is_bounded():
    def handle(request):
        pytest.fail('unconfigured model must not send images')
    with mock_transport(handle):
        with pytest.raises(ParserError) as error:
            VisionClient(Settings(_env_file=None)).transcribe(b'image', 'image/png')
    assert error.value.code == 'vision_not_configured' and not error.value.retryable
    assert 'vision_model_base_url' in availability(Settings(_env_file=None))
    client = VisionClient(configured(parser_local_timeout_seconds=0.5))
    assert vars(client).keys() == {'settings'}
    client = pickle.loads(pickle.dumps(client))
    with mock_transport(lambda request: httpx.Response(200, json=response('正文'))) as clients:
        assert client.transcribe(b'image', 'image/png') == '正文'
        assert clients[0].timeout.read == 0.5
        assert clients[0].follow_redirects is False
    assert clients[0].is_closed


@pytest.mark.parametrize('body', [{}, {'choices': []}, {'choices': None}, response(None),
    response('正文', finish_reason='length'), response('正文', finish_reason='content_filter'),
    {'choices': [{'finish_reason': 'stop', 'message': {'content': '正文', 'refusal': 'refused'}}]},
    {'choices': [{'finish_reason': 'stop', 'message': {'content': '正文', 'tool_calls': [{}]}}]},
])
def test_invalid_or_truncated_response_cannot_be_body(body):
    with mock_transport(lambda r: httpx.Response(200, json=body)):
        with pytest.raises(ParserError) as error:
            VisionClient(configured()).transcribe(b'image', 'image/png')
    assert error.value.code == 'vision_invalid_output'


@pytest.mark.parametrize('raw', ['', '   ', '| -- |', '<p>caption</p>', '无法识别', '\ufffd',
                                  'hello\x00world', 'DECODE LOOP ' * 100, 'a' * 1025])
def test_invalid_text_is_not_a_valid_empty_result(raw):
    with pytest.raises(ParserError) as error:
        validate_ocr_text(raw, 1024)
    assert error.value.code == 'vision_invalid_output'


@pytest.mark.parametrize('raw', ['No text content.', ' NO TEXT CONTENT。 ', '无文字内容',
                                  '```text\nNo text content.\n```'])
def test_only_explicit_no_text_reply_is_empty(raw):
    assert validate_ocr_text(raw, 1024) == ''


def test_preserves_unicode_numbers_tables_and_fenced_text():
    text = '| 编号 | 金额 |\n| --- | --- |\n| 00123 | 2514.00 |\n한글 русский 25°C'
    assert validate_ocr_text('```markdown\n' + text + '\n```', 1024) == text
    assert validate_ocr_text('图示标签 ' + '0 ' * 60, 1024).startswith('图示标签')


def test_malformed_json_and_response_budget():
    for content, settings in [(b'not json', configured()), (b'x' * 2049, configured(parser_max_zip_bytes=1024))]:
        with mock_transport(lambda r: httpx.Response(200, content=content)):
            with pytest.raises(ParserError) as error:
                VisionClient(settings).transcribe(b'image', 'image/png')
        assert error.value.code == 'vision_invalid_output'
