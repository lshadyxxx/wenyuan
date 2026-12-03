"""Semantic entailment authorization: binding alone never authorizes an answer."""
import asyncio
import hashlib
import json
import time
from uuid import UUID

import pytest

from app.core.config import Settings
from app.core.qa_errors import QAFailure
from app.modules.qa.evidence_review import (PreparedReview, apply_verification, prepare_review,
    prepare_verification, validate_verification, verify_current_evidence)
from app.modules.qa.planning import validate_plan
from qa_routing.planning_fixtures import concept, facts


BODY = 'ACOS = advertising spend / attributed sales.'


def prepared():
    request = facts('ACOS 是什么？')
    plan = validate_plan(concept(), request)
    reference = dict(source_kind='knowledge_base',
        knowledge_base_id=str(request['source_catalog']['kb_1']['resource_id']),
        document_id=str(UUID(int=10)), chunk_id=str(UUID(int=11)),
        revision_id=str(UUID(int=12)), attempt_id=str(UUID(int=13)),
        generation_id=None, source_hash='a' * 64, actual_text=BODY,
        content_hash=hashlib.sha256(BODY.encode()).hexdigest(),
        source_locations=[], verified_at='2026-10-30T15:30:00+00:00', ref_no=1)
    return prepare_review(request, plan, [reference])


def review_result(item):
    key = item.payload()['evidence'][0]['evidence_key']
    claim = dict(text='ACOS 是广告花费占归因销售额的比例。', citations=[dict(
        evidence_key=key, quote=BODY, start=0, end=len(BODY))])
    return dict(status='bindings_validated', semantic_verified=False, generation_authorized=False,
        review=dict(tasks=[dict(task_id='t1', supported_claims=[claim], condition_updates=[],
            unresolved=[], conflicts=[], needs_supplement=[])]),
        task_assessments=[dict(task_id='t1', status='pending_semantic_verification')],
        source_manifest_sha256=item.manifest_sha256, calls=[])


def verdict(item, value='entailed'):
    key = item.payload()['evidence'][0]['evidence_key']
    return dict(version=1, manifest_sha256=item.manifest_sha256,
        tasks=[dict(task_id='t1', verdicts=[dict(index=0, verdict=value, reason='fixture')])])


def test_verifier_input_contains_claims_and_only_cited_text():
    item = prepared()
    messages, counts = prepare_verification(item, review_result(item))
    payload = json.loads(messages[1]['content'])
    assert counts == {'t1': 1}
    assert payload['tasks'][0]['claims'][0]['index'] == 0
    assert payload['tasks'][0]['claims'][0]['text'].startswith('ACOS')
    assert list(payload['evidence'].values()) == [BODY]
    assert payload['manifest_sha256'] == item.manifest_sha256


def test_pending_answer_scope_is_independently_checked_before_authorization():
    item = prepared()
    payload = item.payload()
    payload['tasks'][0]['condition_requirements'] = [dict(
        name='marketplace', status='pending', required_before='answer')]
    encoded = json.dumps(payload)
    item = PreparedReview(encoded, hashlib.sha256(encoded.encode()).hexdigest())
    result = review_result(item)
    result['task_assessments'][0]['status'] = 'needs_clarification'
    result['review']['tasks'][0]['unresolved'] = [dict(name='marketplace', reason='source only')]
    messages, counts = prepare_verification(item, result)
    claims = json.loads(messages[1]['content'])['tasks'][0]['claims']
    assert counts == {'t1': 2}
    assert claims[-1]['kind'] == 'condition_scope'
    assert not result['generation_authorized']
    rejected = apply_verification(result, {'t1':[dict(index=0, verdict='entailed', reason='literal'),
        dict(index=1, verdict='insufficient', reason='business scope required')]}, [])
    assert rejected['task_assessments'][0]['status'] == 'needs_clarification'
    assert not rejected['generation_authorized']


def test_conflicting_scope_cannot_enter_scope_waiver_verification():
    item = prepared()
    payload = item.payload()
    payload['tasks'][0]['condition_requirements'] = [dict(
        name='marketplace', status='conflicting', required_before='evidence')]
    encoded = json.dumps(payload)
    item = PreparedReview(encoded, hashlib.sha256(encoded.encode()).hexdigest())
    result = review_result(item)
    result['task_assessments'][0]['status'] = 'needs_clarification'
    assert prepare_verification(item, result) == (None, None)


def test_unresolved_optional_condition_requires_independent_necessity_check():
    item = prepared()
    result = review_result(item)
    result['task_assessments'][0]['status'] = 'needs_clarification'
    result['review']['tasks'][0]['unresolved'] = [dict(
        name='reserve_type', reason='问题已由默认参数覆盖，无需平台或市场限定。')]
    messages, counts = prepare_verification(item, result)
    assert messages is not None, 'A reviewer contradiction must reach the independent verifier'
    claims = json.loads(messages[1]['content'])['tasks'][0]['claims']
    assert counts == {'t1': 2}
    assert claims[-1]['kind'] == 'condition_scope'
    assert 'reserve_type' in claims[-1]['text']
    assert not result['generation_authorized']
    checked = apply_verification(result, {'t1': [dict(index=0, verdict='entailed', reason='literal'),
        dict(index=1, verdict='entailed', reason='not necessary for a descriptive answer')]}, [])
    assert checked['generation_authorized']


def test_entailed_verdict_authorizes_only_the_verified_task():
    item = prepared()
    checked = validate_verification(json.dumps(verdict(item)), item, {'t1': 1})
    result = apply_verification(review_result(item), checked, [])
    assert result['task_assessments'][0]['status'] == 'verified'
    assert result['verified_task_ids'] == ['t1']
    assert result['semantic_verified'] is True
    assert result['generation_authorized'] is True
    assert result['verification']['status'] == 'verified'


@pytest.mark.parametrize('value', ['contradicted', 'insufficient', 'ambiguous'])
def test_non_entailed_verdict_never_authorizes_generation(value):
    item = prepared()
    checked = validate_verification(json.dumps(verdict(item, value)), item, {'t1': 1})
    result = apply_verification(review_result(item), checked, [])
    assert result['task_assessments'][0]['status'] == 'unsupported'
    assert result['verified_task_ids'] == []
    assert result['semantic_verified'] is False
    assert result['generation_authorized'] is False


def test_bad_business_claim_with_optional_scope_is_unsupported_not_clarification():
    item = prepared()
    result = review_result(item)
    result['task_assessments'][0]['status'] = 'needs_clarification'
    result['review']['tasks'][0]['unresolved'] = [dict(name='platform', reason='unknown')]
    checked = apply_verification(result, {'t1': [
        dict(index=0, verdict='contradicted', reason='claim contradicts source'),
        dict(index=1, verdict='entailed', reason='platform is unnecessary')]}, [])
    assert checked['task_assessments'][0]['status'] == 'unsupported'
    assert not checked['generation_authorized']


@pytest.mark.parametrize('mutate', ['missing', 'duplicate', 'unknown', 'manifest', 'extra'])
def test_verdict_set_must_exactly_match_the_proposed_claims(mutate):
    item = prepared()
    body = verdict(item)
    if mutate == 'missing':
        body['tasks'][0]['verdicts'] = []
    elif mutate == 'duplicate':
        body['tasks'][0]['verdicts'].append(dict(index=0, verdict='entailed', reason='again'))
    elif mutate == 'unknown':
        body['tasks'][0]['verdicts'][0]['index'] = 1
    elif mutate == 'manifest':
        body['manifest_sha256'] = '0' * 64
    else:
        body['tasks'][0]['verdicts'][0]['authorize'] = True
    with pytest.raises(ValueError):
        validate_verification(json.dumps(body), item, {'t1': 1})


class Verifier:
    def __init__(self, body):
        self.body, self.inputs = body, []

    async def verify(self, messages, *, max_output_tokens=None):
        self.inputs.append((messages, max_output_tokens))
        return self.body


class SlowVerifier(Verifier):
    async def verify(self, messages, *, max_output_tokens=None):
        await asyncio.sleep(0.2)
        return await super().verify(messages, max_output_tokens=max_output_tokens)


def settings():
    return Settings(_env_file=None, qa_verify_output_max_tokens=256,
        qa_chat_budget_admission='bounded')


def test_verification_call_is_budgeted_and_audited():
    item = prepared()
    result = review_result(item)
    model = Verifier(json.dumps(verdict(item)))
    checked = asyncio.run(verify_current_evidence(lambda: item, result, model,
        settings=settings(), deadline=time.monotonic() + 60))
    assert checked['verified_task_ids'] == ['t1']
    call = checked['verification']['calls'][0]
    assert call['purpose'] == 'verify'
    assert call['budget']['purpose'] == 'verify'
    assert call['budget']['output_reserved'] == 256
    assert call['output'] == {'t1': [dict(index=0, verdict='entailed', reason='fixture')]}
    assert len(model.inputs) == 1


def test_model_without_verify_keeps_binding_only_fail_closed():
    item = prepared()
    result = review_result(item)
    checked = asyncio.run(verify_current_evidence(lambda: item, result, object(),
        settings=settings(), deadline=time.monotonic() + 60))
    assert checked['task_assessments'][0]['status'] == 'pending_semantic_verification'
    assert checked['verification']['status'] == 'unavailable'
    assert checked['semantic_verified'] is False


def test_invalid_verifier_output_is_retried_then_fails_closed():
    item = prepared()
    model = Verifier('not json')
    with pytest.raises(QAFailure) as error:
        asyncio.run(verify_current_evidence(lambda: item, review_result(item), model,
            settings=settings(), deadline=time.monotonic() + 60))
    assert error.value.code == 'verify_invalid'
    assert len(model.inputs) == 2


def test_verifier_timeout_fails_closed_without_authorization():
    item = prepared()
    result = review_result(item)
    model = SlowVerifier(json.dumps(verdict(item)))
    with pytest.raises(QAFailure) as error:
        asyncio.run(verify_current_evidence(lambda: item, result, model,
            settings=Settings(_env_file=None, qa_verify_output_max_tokens=256,
                qa_verify_timeout_seconds=0.05, qa_chat_budget_admission='bounded'),
            deadline=time.monotonic() + 60))
    assert error.value.code == 'verify_timeout'
    assert result['semantic_verified'] is False
    assert result['generation_authorized'] is False


def test_verifier_budget_rejection_never_calls_the_model():
    item = prepared()
    result = review_result(item)
    model = Verifier(json.dumps(verdict(item)))
    with pytest.raises(QAFailure) as error:
        asyncio.run(verify_current_evidence(lambda: item, result, model,
            settings=Settings(_env_file=None, qa_verify_output_max_tokens=256,
                qa_evidence_max_tokens=64, qa_output_max_tokens=64,
                qa_safety_tokens=3800, qa_model_context_tokens=4096,
                qa_chat_budget_admission='bounded'),
            deadline=time.monotonic() + 60))
    assert error.value.code == 'chat_context_budget_exceeded'
    assert model.inputs == []
    assert result['semantic_verified'] is False
    assert result['generation_authorized'] is False


def test_verifier_manifest_change_between_calls_fails_closed():
    item = prepared()
    result = review_result(item)
    changed = PreparedReview(item.snapshot_json, 'b' * 64)
    reads = []

    def snapshot():
        reads.append(1)
        return item if len(reads) == 1 else changed

    model = Verifier(json.dumps(verdict(item)))
    with pytest.raises(QAFailure) as error:
        asyncio.run(verify_current_evidence(snapshot, result, model,
            settings=settings(), deadline=time.monotonic() + 60))
    assert error.value.code == 'verify_invalid'
    assert len(model.inputs) == 2
    assert result['semantic_verified'] is False
    assert result['generation_authorized'] is False


def test_condition_update_is_verified_as_its_own_claim():
    item = prepared()
    result = review_result(item)
    claim = result['review']['tasks'][0]['supported_claims'][0]
    result['review']['tasks'][0]['condition_updates'] = [dict(name='currency', value='CNY',
        raw_text='42.75', citations=claim['citations'])]
    messages, counts = prepare_verification(item, result)
    payload = json.loads(messages[1]['content'])
    assert counts == {'t1': 2}
    assert payload['tasks'][0]['claims'][1]['kind'] == 'condition_update'
    assert payload['tasks'][0]['claims'][1]['index'] == 1


def test_null_scope_update_does_not_assert_unknown_or_global_source_scope():
    item = prepared()
    result = review_result(item)
    claim = result['review']['tasks'][0]['supported_claims'][0]
    result['review']['tasks'][0]['condition_updates'] = [dict(name='marketplace', value=None,
        raw_text='market: 美国', citations=claim['citations'])]
    messages, counts = prepare_verification(item, result)
    statement = json.loads(messages[1]['content'])['tasks'][0]['claims'][1]
    assert counts == {'t1': 2} and statement['kind'] == 'condition_scope'
    assert "USER'S marketplace" in statement['text']
    assert "SOURCE'S explicit scope preserved" in statement['text']
    assert 'applies globally' in statement['text']
