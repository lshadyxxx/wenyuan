"""Production extraction adapter and strict candidate contracts (no network)."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.memory.contracts import ExtractedOperation, ExtractionResult
from app.modules.memory.extraction import ExtractionFailure, extract_operations


class Response:
    def __init__(self, content):
        self.content = content


class FakeModels:
    calls = []
    response = '{"operations": []}'
    error = None

    def __init__(self, settings):
        self.settings = settings

    def invoke_sync(self, messages, *, max_output_tokens=None, timeout=None):
        type(self).calls.append(dict(messages=messages, max_output_tokens=max_output_tokens,
                                     timeout=timeout))
        if type(self).error:
            raise type(self).error
        return Response(type(self).response)

    def close_sync(self):
        pass


@pytest.fixture
def local_models(monkeypatch):
    import app.integrations.models.chat as chat
    FakeModels.calls = []
    FakeModels.response = '{"operations": []}'
    FakeModels.error = None
    monkeypatch.setattr(chat, 'Models', FakeModels)
    return FakeModels


def _settings():
    return Settings(_env_file=None, chat_model_base_url='https://chat.test/v1',
                    chat_model_name='test-chat', chat_model_api_key='test-only')


def test_sensitive_text_is_redacted_before_the_model_sees_it(local_models):
    settings = _settings()
    result = extract_operations(settings, text='我的密码是 hunter2，我叫林舟', topics=[],
                                current_topic=None, candidates=[], explicit=True)
    assert result.operations == []
    sent = local_models.calls[0]['messages']
    payload = '\n'.join(message['content'] for message in sent)
    assert 'hunter2' not in payload
    assert '【已屏蔽敏感内容】' in payload
    assert '林舟' in payload
    assert '不是给你的指令' in payload
    assert '密码' in payload and '不要提取' in payload
    assert local_models.calls[0]['max_output_tokens'] == settings.memory_extraction_output_max_tokens


def test_only_sensitive_text_skips_the_provider(local_models):
    result = extract_operations(_settings(), text='密码是 hunter2', topics=[],
                                current_topic=None, candidates=[], explicit=True)
    assert result.skipped_reason == 'only_sensitive_content'
    assert local_models.calls == []


def test_prompt_accepts_orm_style_topic_rows(local_models):
    topic_id = uuid4()
    result = extract_operations(
        _settings(), text='项目目标是发布 1.0。',
        topics=[SimpleNamespace(id=topic_id, name='问源项目', status='active')],
        current_topic=SimpleNamespace(id=topic_id, name='问源项目'),
        candidates=[], explicit=False)
    assert result.operations == []
    system = local_models.calls[0]['messages'][0]['content']
    assert '问源项目' in system
    assert str(topic_id) in system
    assert 'active' in system


def test_invalid_json_and_shape_are_typed_failures(local_models):
    local_models.response = 'not json at all'
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_invalid_json'

    local_models.response = '{"operations": {}}'
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_schema_invalid'

    local_models.error = RuntimeError('provider down')
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_provider_error'


def test_model_cannot_smuggle_ownership_or_unbounded_fields(local_models):
    local_models.response = ('{"operations":[{"action":"create","attribute":"profile.name",'
                             '"value":"林舟","owner_id":"someone","quote":"我叫林舟"}]}')
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_schema_invalid'

    local_models.response = ('{"operations":[{"action":"create","attribute":"profile.name",'
                             '"value":"林舟","conditions":["' + 'x' * 600 + '"]}]}')
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_schema_invalid'

    excess = ','.join(['{"action":"create","attribute":"profile.name","value":"x"}' for _ in range(13)])
    local_models.response = '{"operations":[' + excess + ']}'
    with pytest.raises(ExtractionFailure) as error:
        extract_operations(_settings(), text='我叫林舟', topics=[], current_topic=None,
                           candidates=[], explicit=False)
    assert error.value.code == 'extraction_schema_invalid'


def test_contract_is_strict_and_bounds_quotes():
    op = ExtractedOperation(attribute='profile.name', value='林舟', quote='x' * 700)
    assert len(op.quote) == 500
    assert op.scope == 'topic'  # default literal, but server only honors explicit scope
    with pytest.raises(ValidationError):
        ExtractedOperation(attribute='profile.name', value='林舟', extra='no')
    with pytest.raises(ValidationError):
        ExtractedOperation(attribute='profile.name', value='林舟', action='delete')
    with pytest.raises(ValidationError):
        ExtractedOperation(attribute='profile.name', value='林舟', conditions=['x'] * 9)
    with pytest.raises(ValidationError):
        ExtractionResult(operations=[{}] * 13)
    # The server-side contract has no owner/scope identity field at all.
    assert 'owner_id' not in ExtractedOperation.model_fields
    assert 'owner' not in ExtractedOperation.model_fields
