"""Model diagnostics checked against retained upstream binding observations."""
import json
import asyncio
from pathlib import Path
import pytest

from app.integrations.models.deepseek_count import diagnose_request
from app.integrations.models.chat import Models
from app.integrations.models.chat_budget import digest, inspect_budget
from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[3]
REFERENCE = json.loads((ROOT / 'docs/validation/qa-routing/p2-provider-count/authority/official-binding-replay.json').read_text(encoding='utf-8'))


def test_plain_text_count_matches_official_binding_without_granting_exactness():
    case = REFERENCE['cases'][0]
    payload = {**case['local_payload'], 'model': 'deepseek-flash'}
    report = diagnose_request(payload, 'https://api.deepseek.com')
    assert report['count'] == case['official_binding_count'] == 32
    assert report['rendered_prompt_sha256'] == case['rendered_prompt_sha256']
    assert report['token_ids_sha256'] == case['token_ids_sha256']
    assert report['status'] == 'supported' and report['exact'] is False


def test_system_and_assistant_history_match_official_binding():
    case = next(c for c in REFERENCE['cases'] if c['label'] == 'retained_history')
    report = diagnose_request({**case['local_payload'], 'model': 'deepseek-flash'}, 'https://api.deepseek.com')
    assert report['count'] == case['official_binding_count'] == 58
    assert report['rendered_prompt_sha256'] == case['rendered_prompt_sha256']
    assert report['token_ids_sha256'] == case['token_ids_sha256']


def test_disabled_thinking_matches_official_binding():
    case = next(c for c in REFERENCE['cases'] if c['label'] == 'retained_english_disabled')
    report = diagnose_request({**case['local_payload'], 'model': 'deepseek-flash'}, 'https://api.deepseek.com')
    assert report['count'] == case['official_binding_count'] == 6
    assert report['token_ids_sha256'] == case['token_ids_sha256']


def test_consecutive_user_messages_are_merged_before_encoding():
    split = diagnose_request({'model': 'deepseek-flash', 'messages': [
        {'role': 'user', 'content': 'Hello'}, {'role': 'user', 'content': 'world'}]}, 'https://api.deepseek.com')
    joined = diagnose_request({'model': 'deepseek-flash', 'messages': [
        {'role': 'user', 'content': 'Hello\n\nworld'}]}, 'https://api.deepseek.com')
    assert split['token_ids_sha256'] == joined['token_ids_sha256']


PLAIN_CASES = [c for c in REFERENCE['cases'] if not ({'tools', 'response_format'} & c['local_payload'].keys())]


@pytest.mark.parametrize('case', PLAIN_CASES, ids=lambda c: c['label'])
def test_supported_reference_corpus_matches_upstream_ids_and_rendering(case):
    report = diagnose_request({**case['local_payload'], 'model': 'deepseek-flash'}, 'https://api.deepseek.com/v1')
    assert report['count'] == case['official_binding_count']
    assert report['rendered_prompt_sha256'] == case['rendered_prompt_sha256']
    assert report['token_ids_sha256'] == case['token_ids_sha256']


def test_tool_request_is_explicitly_unsupported_and_does_not_leak_prompt():
    case = next(c for c in REFERENCE['cases'] if c['label'] == 'new_tools')
    report = diagnose_request({**case['local_payload'], 'model': 'deepseek-flash'}, 'https://api.deepseek.com')
    assert report['status'] == 'unsupported' and report['count'] is None
    assert report['reason'] == 'unsupported_request_options' and report['exact'] is False
    assert case['local_payload']['messages'][0]['content'] not in json.dumps(report, ensure_ascii=False)


def test_non_plain_message_is_refused_before_encoding():
    report = diagnose_request({'model': 'deepseek-flash', 'messages': [
        {'role': 'user', 'content': 'secret-prompt', 'name': 'secret-name'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_messages' and report['count'] is None
    assert 'secret' not in str(report)


def test_empty_message_list_has_no_count():
    report = diagnose_request({'model': 'deepseek-flash', 'messages': []}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_messages' and report['count'] is None


def test_alias_on_another_endpoint_cannot_be_counted_as_official_deepseek():
    report = diagnose_request({'model': 'deepseek-flash', 'messages': [{'role': 'user', 'content': 'Hi'}]},
        'https://api.deepseek.com.example.invalid')
    assert report.get('reason') == 'unsupported_endpoint' and report['count'] is None


def test_unverified_model_mapping_is_refused():
    report = diagnose_request({'model': 'deepseek-reasoner', 'messages': [{'role': 'user', 'content': 'Hi'}]},
        'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_model' and report['count'] is None


def test_non_default_effort_is_not_silently_counted_as_high():
    report = diagnose_request({'model': 'deepseek-flash', 'reasoning_effort': 'low',
        'messages': [{'role': 'user', 'content': 'Hi'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_request_options' and report['count'] is None


def test_unknown_thinking_mode_is_not_treated_as_disabled():
    report = diagnose_request({'model': 'deepseek-flash', 'thinking': {'type': 'adaptive'},
        'messages': [{'role': 'user', 'content': 'Hi'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_thinking' and report['count'] is None


def test_changed_asset_is_refused_even_after_a_successful_count(tmp_path):
    from app.integrations.models.deepseek_count import TOKENIZER_PATH
    asset = tmp_path / 'tokenizer.json'
    asset.write_bytes(TOKENIZER_PATH.read_bytes())
    payload = {'model': 'deepseek-flash', 'messages': [{'role': 'user', 'content': 'Hello!'}]}
    assert diagnose_request(payload, 'https://api.deepseek.com', tokenizer_path=asset)['count'] == 32
    asset.write_bytes(asset.read_bytes() + b' ')
    report = diagnose_request(payload, 'https://api.deepseek.com', tokenizer_path=asset)
    assert report.get('reason') == 'tokenizer_checksum_mismatch' and report['count'] is None


def test_missing_asset_returns_safe_unavailable_report(tmp_path):
    try:
        report = diagnose_request({'model': 'deepseek-flash', 'messages': [{'role': 'user', 'content': 'Hi'}]},
            'https://api.deepseek.com', tokenizer_path=tmp_path / 'private-path.json')
    except OSError:
        report = {}
    assert report.get('reason') == 'tokenizer_unavailable'
    assert 'private-path' not in str(report)


def test_assistant_grounding_requires_an_explicitly_supported_encoder():
    report = diagnose_request({'model': 'deepseek-flash', 'messages': [
        {'role': 'assistant', 'content': '<｜ref｜>product<｜/ref｜>'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_assistant_grounding' and report['count'] is None


def config(**changes):
    return Settings(_env_file=None, chat_model_base_url='https://api.deepseek.com/v1',
        chat_model_name='deepseek-flash', chat_model_api_key='private-test-key', **changes)


def test_invoke_diagnostic_identifies_the_actual_http_body_and_stays_out_of_admission(monkeypatch):
    import httpx
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'fixture', 'object': 'chat.completion',
            'created': 1, 'model': 'deepseek-flash', 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': 'Done'}, 'finish_reason': 'stop'}]})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    async def scenario():
        model = Models(config())
        try:
            messages = [{'role': 'user', 'content': 'Hello!'}]
            report = await model.diagnose_input(messages, max_output_tokens=32)
            assert requests == []  # Counting is offline.
            await model.invoke(messages, max_output_tokens=32)
            assert report.get('request_hash') == digest(requests[0])
            assert requests[0]['max_tokens'] == 32 and requests[0]['stream'] is False
            # Structured invoke disables thinking, so the offline recipe omits
            # the thinking template tokens; the count still remains inexact.
            assert report['count'] == 6 and report['exact'] is False
            budget = await inspect_budget(model, model.settings, messages, purpose='answer')
            assert budget['status'] == 'blocked' and budget['method'] == 'utf8_bytes_guard_not_exact'
            assert 'private-test-key' not in str(report) and 'Hello!' not in str(report)
        finally:
            await model.close()
    asyncio.run(scenario())


def test_stream_diagnostic_identifies_actual_http_body_including_usage_option(monkeypatch):
    import httpx
    requests = []
    def response(request):
        requests.append(json.loads(request.content))
        chunk = {'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 1,
            'model': 'deepseek-flash', 'choices': [{'index': 0, 'delta': {'content': 'Done'}, 'finish_reason': None}]}
        return httpx.Response(200, content=('data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n').encode(),
            headers={'content-type': 'text/event-stream'})
    class Client(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(response), **kw)
    monkeypatch.setattr(httpx, 'AsyncClient', Client)
    async def scenario():
        model = Models(config())
        try:
            messages = [{'role': 'user', 'content': 'Hello!'}]
            report = await model.diagnose_input(messages, stream=True, max_output_tokens=64)
            assert [p async for p in model.stream(messages, max_output_tokens=64)] == ['Done']
            assert report.get('request_hash') == digest(requests[-1])
            assert requests[-1]['stream'] is True and requests[-1]['max_tokens'] == 64
            model.chat.stream_usage = True
            report = await model.diagnose_input(messages, stream=True)
            assert [p async for p in model.stream(messages)] == ['Done']
            assert requests[-1]['stream_options'] == {'include_usage': True}
            assert report.get('request_hash') == digest(requests[-1]) and report['count'] == 32
        finally:
            await model.close()
    asyncio.run(scenario())


def test_diagnostic_provenance_binds_request_mapping_and_encoding_versions():
    first = {'model': 'deepseek-flash', 'messages': [{'role': 'user', 'content': 'Hello!'}], 'max_tokens': 32}
    a = diagnose_request(first, 'https://api.deepseek.com')
    b = diagnose_request({**first, 'max_tokens': 64}, 'https://api.deepseek.com')
    assert a.get('method') == 'deepseek_v41_plain_text_diagnostic_v1'
    assert a['count'] == b['count'] == 32
    assert a.get('diagnostic_fingerprint') and a['diagnostic_fingerprint'] != b['diagnostic_fingerprint']
    assert a['model_fingerprint'] == b['model_fingerprint']
    assert a['provenance']['local_model'] == 'DeepSeek-V4.1-Flash'
    assert a['provenance']['tokenizer_sha256'] == REFERENCE['tokenizer_sha256']
    assert a['provenance']['recipe_commit'] == '935817c66f5d6e64838f419692545f06787e485f'
    assert a['provenance']['thinking'] == 'enabled' and a['provenance']['effort'] == 'high'
    assert set(a['provenance']['libraries']) == {'tokenizers', 'langchain-core', 'langchain-openai', 'openai'}
    assert a['input_hash'] == b['input_hash'] == digest(first['messages'])


def test_multimodal_content_has_no_text_count():
    try:
        report = diagnose_request({'model': 'deepseek-flash', 'messages': [
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'private-image'}}]}]},
            'https://api.deepseek.com')
    except (TypeError, AttributeError):
        report = {}
    assert report.get('reason') == 'unsupported_messages'


def test_developer_role_is_not_silently_counted_as_user():
    report = diagnose_request({'model': 'deepseek-flash', 'messages': [
        {'role': 'developer', 'content': 'Private instructions'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_messages'


def test_settings_drift_from_the_initialized_client_invalidates_diagnostic():
    async def scenario():
        model = Models(config())
        try:
            model.settings.chat_model_name = 'deepseek-reasoner'
            report = await model.diagnose_input([{'role': 'user', 'content': 'Hello!'}])
            assert report.get('reason') == 'model_configuration_drift' and report['count'] is None
        finally:
            await model.close()
    asyncio.run(scenario())


def test_endpoint_drift_is_not_hidden_by_the_old_client():
    async def scenario():
        model = Models(config())
        try:
            model.settings.chat_model_base_url = 'https://unverified.invalid/v1'
            report = await model.diagnose_input([{'role': 'user', 'content': 'Hello!'}])
            assert report.get('reason') == 'model_configuration_drift'
        finally:
            await model.close()
    asyncio.run(scenario())


def test_malformed_message_container_returns_a_diagnostic_instead_of_crashing():
    try:
        report = diagnose_request({'model': 'deepseek-flash', 'messages': None}, 'https://api.deepseek.com')
    except TypeError:
        report = {}
    assert report.get('reason') == 'unsupported_messages'


def test_non_object_message_is_refused():
    try:
        report = diagnose_request({'model': 'deepseek-flash', 'messages': [None]}, 'https://api.deepseek.com')
    except TypeError:
        report = {}
    assert report.get('reason') == 'unsupported_messages'


def test_unaccounted_stream_option_has_no_count():
    report = diagnose_request({'model': 'deepseek-flash', 'stream': True,
        'stream_options': {'include_usage': True, 'future_prompt_option': 'unknown'},
        'messages': [{'role': 'user', 'content': 'Hello!'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_request_options'


def test_prefix_message_is_rejected_by_model_diagnostic_before_serialization():
    async def scenario():
        model = Models(config())
        try:
            report = await model.diagnose_input([{'role': 'assistant', 'content': 'Continue', 'prefix': True}])
            assert report.get('reason') == 'unsupported_messages'
        finally:
            await model.close()
    asyncio.run(scenario())


def test_invalid_output_limit_is_not_a_supported_request():
    report = diagnose_request({'model': 'deepseek-flash', 'max_tokens': True,
        'messages': [{'role': 'user', 'content': 'Hello!'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_request_options'


def test_non_boolean_stream_flag_is_refused():
    report = diagnose_request({'model': 'deepseek-flash', 'stream': 'yes',
        'messages': [{'role': 'user', 'content': 'Hello!'}]}, 'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_request_options'


def test_integer_usage_flag_is_not_treated_as_boolean():
    report = diagnose_request({'model': 'deepseek-flash', 'stream': True,
        'stream_options': {'include_usage': 1}, 'messages': [{'role': 'user', 'content': 'Hello!'}]},
        'https://api.deepseek.com')
    assert report.get('reason') == 'unsupported_request_options'


def test_default_output_limit_drift_requires_reinitializing_the_client():
    async def scenario():
        model = Models(config())
        try:
            model.settings.qa_output_max_tokens = 4096
            report = await model.diagnose_input([{'role': 'user', 'content': 'Hello!'}])
            assert report.get('reason') == 'model_configuration_drift'
        finally:
            await model.close()
    asyncio.run(scenario())
