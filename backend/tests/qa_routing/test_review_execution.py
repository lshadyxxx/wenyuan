import asyncio
from copy import deepcopy
import hashlib
import json
import time
from uuid import UUID

import pytest

from app.core.config import Settings
from app.core.qa_errors import QAFailure
from app.modules.qa.evidence_review import prepare_review, review_current_evidence, review_input, validate_review
from app.modules.qa.planning import validate_plan
from qa_routing.planning_fixtures import concept, facts
from support.chat_counting import CountedProvider


def prepared(text='ACOS = advertising spend / attributed sales.', request=None):
    request = request or facts('ACOS 是什么？')
    plan = validate_plan(concept(), request)
    reference = {
        'source_kind': 'knowledge_base',
        'knowledge_base_id': str(request['source_catalog']['kb_1']['resource_id']),
        'document_id': str(UUID(int=10)),
        'chunk_id': str(UUID(int=11)),
        'revision_id': str(UUID(int=12)),
        'attempt_id': str(UUID(int=13)),
        'source_hash': 'a' * 64,
        'actual_text': text,
        'content_hash': hashlib.sha256(text.encode()).hexdigest(),
        'source_locations': [],
    }
    return prepare_review(request, plan, [reference])


def config(**changes):
    return Settings(_env_file=None, chat_model_name='controlled',
                    chat_model_base_url='https://chat.invalid/v1', **changes)


class Reviewer(CountedProvider):
    def __init__(self, settings):
        super().__init__(settings)
        self.invocations = []

    async def invoke(self, messages, *, max_output_tokens=None):
        self.invocations.append((messages, max_output_tokens))
        data = json.loads(messages[1]['content'])
        evidence = data['input']['evidence'][0]
        return json.dumps({
            'version': 1, 'manifest_sha256': data['manifest_sha256'],
            'tasks': [{
                'task_id': 't1',
                'supported_claims': [{
                    'text': 'A supported definition.',
                    'citations': [{
                        'evidence_key': evidence['evidence_key'],
                        'quote': evidence['reference']['actual_text'],
                        'start': 0, 'end': len(evidence['reference']['actual_text']),
                    }],
                }],
                'condition_updates': [], 'unresolved': [],
                'conflicts': [], 'needs_supplement': [],
            }],
        })


def review_document(snapshot, quote, start, end):
    payload = snapshot.payload()
    task_id = payload['tasks'][0]['task_id']
    evidence_key = payload['evidence'][0]['evidence_key']
    return json.dumps({'version': 1, 'manifest_sha256': snapshot.manifest_sha256,
        'tasks': [{'task_id': task_id, 'supported_claims': [{'text': '支持结论', 'citations': [
            {'evidence_key': evidence_key, 'quote': quote, 'start': start, 'end': end}]}],
            'condition_updates': [], 'unresolved': [], 'conflicts': [], 'needs_supplement': []}]},
        ensure_ascii=False)


def test_compact_review_resolves_only_current_application_evidence_ids():
    snapshot = prepared()
    class Compact(Reviewer):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            assert 'manifest_sha256' not in data
            assert data['input']['evidence'][0]['evidence_key'] == 's1'
            document = json.loads(review_document(snapshot, 'ACOS = advertising spend / attributed sales.', 0, 1))
            document.pop('manifest_sha256')
            citation = document['tasks'][0]['supported_claims'][0]['citations'][0]
            citation.update(evidence_key='s1')
            citation.pop('start'); citation.pop('end')
            return json.dumps(document)
    result = asyncio.run(review_current_evidence(lambda: snapshot, Compact(config()),
        settings=config(), deadline=time.monotonic() + 60, compact=True))
    citation = result['review']['tasks'][0]['supported_claims'][0]['citations'][0]
    assert citation['evidence_key'] == snapshot.payload()['evidence'][0]['evidence_key']
    assert citation['start'] == 0 and citation['end'] == len(citation['quote'])
    assert result['source_manifest_sha256'] == snapshot.manifest_sha256
    assert result['semantic_verified'] is False


def test_review_binds_a_unique_quote_and_repairs_model_offsets():
    text = '前缀 ACOS = 广告花费 / 归因销售额。 后缀'
    snapshot = prepared(text)
    quote = 'ACOS = 广告花费 / 归因销售额。'
    result = validate_review(review_document(snapshot, quote, 0, 3), snapshot)
    citation = result['review']['tasks'][0]['supported_claims'][0]['citations'][0]
    assert citation['start'] == text.find(quote)
    assert citation['end'] == text.find(quote) + len(quote)


def test_unique_quote_repairs_zero_placeholder_offsets_before_rejecting_schema():
    snapshot = prepared('前缀：双清指两端清关。')
    result = validate_review(review_document(snapshot, '双清指两端清关。', 0, 0), snapshot)
    citation = result['review']['tasks'][0]['supported_claims'][0]['citations'][0]
    assert citation['start'] == 3 and citation['end'] == 11
    assert not result['generation_authorized']


def test_quote_repair_identifies_the_invalid_citation_without_weakening_binding():
    snapshot = prepared('唯一可引用原文。')
    class WrongQuote(Reviewer):
        async def invoke(self, messages, **kwargs):
            self.invocations.append(messages)
            return review_document(snapshot, '不存在的引文', 0, 7)
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, WrongQuote(config()),
            settings=config(), deadline=time.monotonic() + 60))
    assert exc.value.code == 'review_invalid'
    detail = exc.value.calls[0]['validation_error']
    assert detail['code'] == 'review_quote_mismatch'
    assert detail['path'] == 'tasks.t1.claims.0.citations.0'


@pytest.mark.parametrize('key,quote', [('s2', 'ACOS definition.'), ('s1', 'missing'), ('s1', 'ACOS')])
def test_compact_review_rejects_unknown_or_ambiguous_citations(key, quote):
    from app.modules.qa.evidence_review import _expand_compact_review
    snapshot = prepared('ACOS definition. ACOS definition.')
    document = json.loads(review_document(snapshot, quote, 0, 1))
    document.pop('manifest_sha256')
    document['tasks'][0]['supported_claims'][0]['citations'] = [dict(evidence_key=key, quote=quote)]
    with pytest.raises(ValueError):
        _expand_compact_review(json.dumps(document), snapshot)


def test_compact_repair_supplies_unique_context_for_repeated_table_rows():
    snapshot = prepared('标题甲\n重复表格行\n说明甲\n标题乙\n重复表格行\n说明乙')
    class Repeated(Reviewer):
        async def invoke(self, messages, **kwargs):
            self.invocations.append(messages)
            doc=json.loads(review_document(snapshot, '重复表格行', 0, 0))
            doc.pop('manifest_sha256')
            doc['tasks'][0]['supported_claims'][0]['citations']=[dict(evidence_key='s1',quote='重复表格行')]
            if len(self.invocations)==2:
                assert 'ambiguous_quote' in messages[0]['content']
                assert '标题甲' in messages[0]['content']
                doc['tasks'][0]['supported_claims'][0]['citations'][0]['quote']='标题甲\n重复表格行'
            return json.dumps(doc,ensure_ascii=False)
    result=asyncio.run(review_current_evidence(lambda:snapshot,Repeated(config()),
        settings=config(),deadline=time.monotonic()+60,compact=True))
    assert result['status']=='bindings_validated'
    assert result['calls'][0]['validation_error']['path'].endswith('citations.0')
    assert not result['generation_authorized']


def test_compact_review_identifies_revision_segments_with_repeated_rows():
    from app.modules.qa.evidence_review import PreparedReview
    parts=['表格甲\n重复行', '重复行\n表格乙']
    snapshot=prepared('\n\n'.join(parts))
    payload=snapshot.payload()
    payload['evidence'][0]['reference']['segments']=[dict(actual_text=t,content_hash=hashlib.sha256(t.encode()).hexdigest(),
        chunk_id=str(UUID(int=30+i)),revision_id=str(UUID(int=40+i))) for i,t in enumerate(parts)]
    raw=json.dumps(payload,ensure_ascii=False)
    snapshot=PreparedReview(raw,hashlib.sha256(raw.encode()).hexdigest())
    class Segments(Reviewer):
        async def invoke(self,messages,**kwargs):
            self.invocations.append(messages)
            data=json.loads(messages[1]['content'])
            self.evidence=data['input']['evidence']
            key=self.evidence[-1]['evidence_key']
            return json.dumps(dict(version=1,tasks=[dict(task_id='t1',supported_claims=[dict(
                text='按第二个修订片段引用',citations=[dict(evidence_key=key,quote='重复行')])],
                condition_updates=[],unresolved=[],conflicts=[],needs_supplement=[])]))
    provider=Segments(config())
    result=asyncio.run(review_current_evidence(lambda:snapshot,provider,settings=config(),
        deadline=time.monotonic()+60,compact=True))
    assert [e['reference']['actual_text'] for e in provider.evidence]==parts
    citation=result['review']['tasks'][0]['supported_claims'][0]['citations'][0]
    assert citation['start']==9 and citation['end']==12
    assert citation['evidence_key']==payload['evidence'][0]['evidence_key']


def test_review_rejects_an_ambiguous_quote_without_matching_offsets():
    text = 'ACOS 定义。中间。ACOS 定义。'
    snapshot = prepared(text)
    with pytest.raises(ValueError) as error:
        validate_review(review_document(snapshot, 'ACOS 定义。', 0, 3), snapshot)
    assert str(error.value) == 'review_quote_mismatch'


@pytest.mark.parametrize('kind', ['foreign_task', 'malformed_segments'])
def test_compact_segment_mapping_cannot_expand_task_scope_or_change_source(kind):
    from app.modules.qa.evidence_review import PreparedReview, _expand_compact_review
    snapshot = prepared('唯一原文。')
    payload = snapshot.payload()
    if kind == 'foreign_task':
        payload['tasks'][0]['evidence_keys'] = []
    else:
        payload['evidence'][0]['reference']['segments'] = [dict(actual_text='不同原文。')]
    raw = json.dumps(payload, ensure_ascii=False)
    snapshot = PreparedReview(raw, hashlib.sha256(raw.encode()).hexdigest())
    document = json.loads(review_document(snapshot, '唯一原文。', 0, 5))
    document.pop('manifest_sha256')
    document['tasks'][0]['supported_claims'][0]['citations'] = [dict(evidence_key='s1', quote='唯一原文。')]
    with pytest.raises(ValueError):
        validate_review(_expand_compact_review(json.dumps(document), snapshot), snapshot)


def test_review_rejects_a_fabricated_quote():
    snapshot = prepared('只有这段原文。')
    with pytest.raises(ValueError) as error:
        validate_review(review_document(snapshot, '不存在的句子', 0, 3), snapshot)
    assert str(error.value) == 'review_quote_mismatch'


def test_review_counts_complete_messages_and_reserves_own_output():
    settings = config()
    provider = Reviewer(settings)
    snapshot = prepared()
    result = asyncio.run(review_current_evidence(
        lambda: snapshot, provider, settings=settings, deadline=time.monotonic() + 60,
    ))
    assert len(provider.invocations) == 1
    assert provider.inputs == [provider.invocations[0][0]]
    assert provider.invocations[0][1] == 4096
    sent = json.loads(provider.inputs[0][1]['content'])
    assert 'schema' in sent and provider.inputs[0][0]['role'] == 'system'
    assert set(sent['schema']) >= {'required', '$defs'}
    assert sent['schema']['required'] == ['version', 'manifest_sha256', 'tasks']
    assert sent['schema']['$defs']['EvidenceCitation']['required'] == ['evidence_key', 'quote', 'start', 'end']
    assert sent['schema']['$defs']['TaskEvidenceReview']['additionalProperties'] is False
    assert sent['input'] == review_input(snapshot.payload())
    assert sent['manifest_sha256'] == snapshot.manifest_sha256
    assert result['status'] == 'bindings_validated'
    assert result['semantic_verified'] is False
    assert result['generation_authorized'] is False
    from app.integrations.models.chat_budget import digest
    assert result['calls'][0]['input_messages'] == provider.inputs[0]
    assert result['calls'][0]['input_hash'] == digest(provider.inputs[0])
    assert result['calls'][0]['budget']['exact'] is True
    assert result['calls'][0]['usage'] is None


def test_unverified_review_count_never_invokes_model():
    settings = config()
    provider = Reviewer(settings)

    async def unverified(messages):
        return {'exact': False}

    provider.count_input = unverified
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(
            lambda: snapshot, provider, settings=settings, deadline=time.monotonic() + 60,
        ))
    assert exc.value.code == 'chat_token_count_unverified'
    assert provider.invocations == []


def test_review_configuration_changes_only_foundation_identity():
    from app.modules.qa.planning_context import base_config_hash
    from app.modules.qa.service import config_hash
    settings = config()
    legacy = config_hash(settings, 'plain')
    foundation = base_config_hash(settings)
    settings.qa_review_output_max_tokens = 512
    assert base_config_hash(settings) != foundation
    assert config_hash(settings, 'plain') == legacy
    foundation = base_config_hash(settings)
    settings.qa_review_timeout_seconds = 12
    assert base_config_hash(settings) != foundation
    assert config_hash(settings, 'plain') == legacy


def test_review_budget_cannot_borrow_answer_reserve():
    settings = config(qa_model_context_tokens=4096, qa_evidence_max_tokens=64,
        qa_output_max_tokens=64, qa_review_output_max_tokens=4096)
    provider = Reviewer(settings)
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(
            lambda: snapshot, provider, settings=settings, deadline=time.monotonic() + 60))
    assert exc.value.code == 'chat_context_budget_exceeded'
    assert provider.invocations == []


def test_changed_evidence_is_recounted_and_only_current_review_is_returned():
    settings = config()
    request = facts('ACOS 是什么？')
    snapshots = [prepared(request=request), prepared('Revised ACOS definition.', request)]
    current = [0]
    class Changing(Reviewer):
        async def invoke(self, messages, **kwargs):
            response = await super().invoke(messages, **kwargs)
            current[0] = 1
            return response
    provider = Changing(settings)
    result = asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
        settings=settings, deadline=time.monotonic() + 60))
    assert len(provider.invocations) == 2
    assert provider.inputs == [call[0] for call in provider.invocations]
    assert result['review']['manifest_sha256'] == snapshots[1].manifest_sha256
    assert len(result['calls']) == 2
    assert result['calls'][0]['error'] == 'evidence_changed'
    assert result['calls'][1]['budget']['purpose'] == 'review'


def test_repeated_changes_fail_instead_of_returning_stale_support():
    settings = config()
    request = facts('ACOS 是什么？')
    snapshots = [prepared(text, request) for text in ('first', 'second', 'third')]
    current = [0]
    class Changing(Reviewer):
        async def invoke(self, messages, **kwargs):
            response = await super().invoke(messages, **kwargs)
            current[0] += 1
            return response
    provider = Changing(settings)
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
            settings=settings, deadline=time.monotonic() + 60))
    assert exc.value.code == 'evidence_changed'
    assert len(provider.invocations) == 2


def test_change_during_count_never_sends_stale_messages():
    settings = config()
    request = facts('ACOS 是什么？')
    snapshots = [prepared(request=request), prepared('changed while counting', request)]
    current = [0]
    class Changing(Reviewer):
        async def count_input(self, messages):
            response = await super().count_input(messages)
            current[0] = 1
            return response
    provider = Changing(settings)
    result = asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
        settings=settings, deadline=time.monotonic() + 60))
    assert len(provider.invocations) == 1
    assert json.loads(provider.invocations[0][0][1]['content'])['manifest_sha256'] == snapshots[1].manifest_sha256
    assert result['review']['manifest_sha256'] == snapshots[1].manifest_sha256


def test_expired_deadline_never_counts_or_invokes():
    settings = config()
    provider = Reviewer(settings)
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, provider,
            settings=settings, deadline=time.monotonic() - 1))
    assert exc.value.code == 'review_timeout'
    assert provider.inputs == [] and provider.invocations == []


def test_review_timeout_includes_counter_wait_and_cancels_it():
    settings = config(qa_review_timeout_seconds=0.03)
    cancelled = []
    class Slow(Reviewer):
        async def count_input(self, messages):
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.append(True)
    provider = Slow(settings)
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, provider,
            settings=settings, deadline=time.monotonic() + 0.02))
    assert exc.value.code == 'review_timeout'
    assert cancelled == [True] and provider.invocations == []


@pytest.mark.parametrize('output,code', [('not JSON', 'review_invalid'),
    ('{}', 'review_invalid'), (None, 'review_invalid'), ('failure', 'review_unavailable')])
def test_invalid_review_repairs_once_but_provider_failure_does_not_retry(output, code):
    settings = config()
    class Invalid(Reviewer):
        async def invoke(self, messages, **kwargs):
            self.invocations.append(messages)
            if output == 'failure':
                raise RuntimeError('private-provider-detail')
            return output
    provider = Invalid(settings)
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, provider,
            settings=settings, deadline=time.monotonic() + 60))
    assert exc.value.code == code
    expected = 2 if code == 'review_invalid' else 1
    assert len(provider.invocations) == expected and len(exc.value.calls) == expected
    assert exc.value.calls[0]['error'] == code
    assert 'private-provider-detail' not in str(exc.value.calls) + exc.value.message


def test_invalid_review_is_repaired_with_fresh_budget_and_preserved_failure():
    settings = config()
    class Repairing(Reviewer):
        async def invoke(self, messages, **kwargs):
            if not self.invocations:
                self.invocations.append((deepcopy(messages), kwargs))
                return '{broken JSON'
            return await super().invoke(messages, **kwargs)
    provider = Repairing(settings)
    snapshot = prepared()
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=settings, deadline=time.monotonic() + 60))
    assert result['status'] == 'bindings_validated'
    assert not result['generation_authorized']
    assert len(provider.invocations) == len(provider.inputs) == 2
    first, second = result['calls']
    assert first['error'] == 'review_invalid'
    assert first['validation_error']['code'] == 'review_json_invalid'
    assert first['raw_output'] == '{broken JSON'
    assert first['output'] is None
    assert second['retry_reason'] == 'review_json_invalid'
    assert second['input_hash'] != first['input_hash']
    assert second['budget']['input_hash'] == second['input_hash']
    assert second['output'] is not None and second['error'] is None


def test_review_diagnostics_bound_and_redact_raw_output_and_keep_finish_reason():
    from types import SimpleNamespace
    settings = config(chat_model_api_key='private-test-provider-key')
    class Truncated(Reviewer):
        async def invoke(self, messages, **kwargs):
            self.invocations.append(messages)
            return SimpleNamespace(content='private-test-provider-key Bearer secret-token ' + '中' * 20000,
                response_metadata={'finish_reason': 'length'}, usage_metadata={'output_tokens': 2048})
    snapshot = prepared()
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, Truncated(settings),
            settings=settings, deadline=time.monotonic() + 60))
    assert len(exc.value.calls) == 2
    for call in exc.value.calls:
        assert len(call['raw_output'].encode()) <= 16384
        assert call['raw_output_truncated'] is True
        assert 'private-test-provider-key' not in call['raw_output']
        assert 'secret-token' not in call['raw_output']
        assert call['finish_reason'] == 'length' and call['usage']['output_tokens'] == 2048
        assert len(call['raw_output_sha256']) == 64


@pytest.mark.parametrize('stage', ['count', 'model', 'reader'])
def test_review_cancellation_is_not_reclassified_or_retried(stage):
    settings = config()
    class Cancelled(Reviewer):
        async def count_input(self, messages):
            if stage == 'count':
                raise asyncio.CancelledError()
            return await super().count_input(messages)
        async def invoke(self, messages, **kwargs):
            raise asyncio.CancelledError()
    provider = Cancelled(settings)
    snapshot = prepared()
    async def reader():
        if stage == 'reader':
            raise asyncio.CancelledError()
        return snapshot
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(review_current_evidence(reader, provider,
            settings=settings, deadline=time.monotonic() + 60))
    assert len(provider.inputs) <= 1


def test_recheck_shares_timeout_instead_of_resetting_it():
    settings = config(qa_review_timeout_seconds=0.08)
    request = facts('ACOS 是什么？')
    snapshots = [prepared(request=request), prepared('new', request)]
    current = [0]
    class Slow(Reviewer):
        async def invoke(self, messages, **kwargs):
            await asyncio.sleep(0.05)
            response = await super().invoke(messages, **kwargs)
            current[0] = 1
            return response
    provider = Slow(settings)
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
            settings=settings, deadline=time.monotonic() + 60))
    assert exc.value.code == 'review_timeout'
    assert len(provider.invocations) == 1


def test_removed_evidence_cannot_return_its_previous_support():
    settings = config()
    request = facts('ACOS 是什么？')
    snapshots = [prepared(request=request), prepare_review(request, validate_plan(concept(), request), [])]
    current = [0]
    class Removing(Reviewer):
        async def invoke(self, messages, **kwargs):
            response = await super().invoke(messages, **kwargs)
            current[0] = 1
            return response
    provider = Removing(settings)
    result = asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
        settings=settings, deadline=time.monotonic() + 60))
    assert len(provider.invocations) == 1
    assert result['review'] is None
    assert result['task_assessments'] == [{'task_id': 't1', 'status': 'needs_source'}]
    assert result['generation_authorized'] is False


@pytest.mark.parametrize('action', ['converse', 'transform', 'extract', 'summarize'])
def test_direct_response_and_explicit_short_text_transformation_skip_review(action):
    question = 'Translate: hello' if action != 'converse' else '你好'
    request = facts(question)
    proposal = concept()
    task = proposal['tasks'][0]
    task.update(action=action, constraints=[], conditions=[],
        input_refs=['msg_1'] if action != 'converse' else [])
    task['evidence'].update(basis='input_bound' if action != 'converse' else 'none',
        allowed_source_refs=['msg_1'] if action != 'converse' else [])
    snapshot = prepare_review(request, validate_plan(proposal, request), [])
    provider = Reviewer(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=provider.settings, deadline=time.monotonic() + 60))
    assert provider.inputs == [] and provider.invocations == []
    assert result['task_assessments'] == [{'task_id': 't1', 'status': 'not_required'}]
    assert result['review'] is None and result['generation_authorized'] is False


@pytest.mark.parametrize('step,status', [('clarify', 'needs_clarification'),
    ('request_source', 'needs_source'), ('report_capability_gap', 'capability_gap'),
    ('report_source_conflict', 'source_conflict'), ('report_coverage_gap', 'coverage_gap'),
    ('fail', 'technical_error')])
def test_application_blockers_do_not_become_semantic_success(step, status):
    request = facts('ACOS 是什么？')
    plan = validate_plan(concept(), request)
    plan.tasks[0].next_step = step
    snapshot = prepare_review(request, plan, [])
    provider = Reviewer(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=provider.settings, deadline=time.monotonic() + 60))
    assert result['task_assessments'] == [{'task_id': 't1', 'status': status}]
    assert provider.inputs == [] and provider.invocations == []


@pytest.mark.parametrize('change,status', [('supported', 'pending_semantic_verification'),
    ('unresolved', 'needs_clarification'), ('conflict', 'source_conflict'),
    ('supplement', 'needs_source'), ('empty', 'unsupported'),
    ('condition', 'pending_semantic_verification')])
def test_bound_model_findings_are_conservative_assessments_not_ready_tasks(change, status):
    settings = config()
    class Findings(Reviewer):
        async def invoke(self, messages, **kwargs):
            response = json.loads(await super().invoke(messages, **kwargs))
            task = response['tasks'][0]
            if change == 'unresolved':
                task['unresolved'] = [{'name': 'marketplace', 'reason': 'ambiguous'}]
            if change == 'conflict':
                task['conflicts'] = [{'topic': 'definition',
                    'alternatives': [deepcopy(task['supported_claims'][0])] * 2}]
            if change == 'supplement':
                task['needs_supplement'] = [{'query': 'definition source', 'reason': 'missing',
                    'condition_names': []}]
            if change == 'empty':
                task['supported_claims'] = []
            if change == 'condition':
                task['condition_updates'] = [{'name': 'formula', 'value': 'proposed-only',
                    'raw_text': 'ACOS', 'citations': task['supported_claims'][0]['citations']}]
            return json.dumps(response)
    provider = Findings(settings)
    snapshot = prepared()
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=settings, deadline=time.monotonic() + 60))
    assert result['task_assessments'] == [{'task_id': 't1', 'status': status}]
    assert result['generation_authorized'] is False and result['semantic_verified'] is False
    assert snapshot.payload()['tasks'][0]['conditions'] == []


@pytest.mark.parametrize('mixed', [False, True])
def test_pending_tasks_are_reviewed_together_without_skipped_task_evidence(mixed):
    request = facts('ACOS 是什么？')
    request['source_catalog']['kb_2'] = dict(kind='selected_knowledge_base', resource_id=UUID(int=25))
    proposal = concept()
    proposal['tasks'][0]['action'] = 'lookup'
    second = deepcopy(proposal['tasks'][0])
    second.update(task_id='t2', input_refs=['kb_2'])
    second['evidence']['allowed_source_refs'] = ['kb_2']
    proposal['tasks'].append(second)
    plan = validate_plan(proposal, request)
    if mixed:
        plan.tasks[1].next_step = 'report_coverage_gap'
    first_ref = prepared(request=request).payload()['evidence'][0]['reference']
    other_ref = {**first_ref, 'knowledge_base_id': str(UUID(int=25)),
        'document_id': str(UUID(int=26)), 'actual_text': 'PRIVATE_SKIPPED_SOURCE',
        'content_hash': hashlib.sha256(b'PRIVATE_SKIPPED_SOURCE').hexdigest()}
    snapshot = prepare_review(request, plan, [first_ref, other_ref])
    class Combined(Reviewer):
        async def invoke(self, messages, **kwargs):
            response = json.loads(await super().invoke(messages, **kwargs))
            data = json.loads(messages[1]['content'])['input']
            response['tasks'] = []
            for task in data['tasks']:
                entry = next(entry for entry in data['evidence']
                    if entry['evidence_key'] in task['evidence_keys'])
                text = entry['reference']['actual_text']
                response['tasks'].append(dict(task_id=task['task_id'], supported_claims=[dict(
                    text='provider support proposal', citations=[dict(evidence_key=entry['evidence_key'],
                        quote=text, start=0, end=len(text))])], condition_updates=[],
                    unresolved=[], conflicts=[], needs_supplement=[]))
            return json.dumps(response)
    provider = Combined(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=provider.settings, deadline=time.monotonic() + 60))
    assert len(provider.invocations) == 1
    assert [task['task_id'] for task in result['review']['tasks']] == (['t1'] if mixed else ['t1', 't2'])
    assert result['task_assessments'][1]['status'] == ('coverage_gap' if mixed else 'pending_semantic_verification')
    if mixed:
        assert 'PRIVATE_SKIPPED_SOURCE' not in provider.inputs[0][1]['content']
        assert 'kb_2' not in json.loads(provider.inputs[0][1]['content'])['input']['source_catalog']


def test_model_condition_update_cannot_satisfy_application_requirement():
    request = facts('ACOS 是什么？')
    proposal = concept()
    proposal['tasks'][0]['domains'] = ['platform_rules']
    plan = validate_plan(proposal, request)
    reference = prepared(request=request).payload()['evidence'][0]['reference']
    snapshot = prepare_review(request, plan, [reference])
    class Updating(Reviewer):
        async def invoke(self, messages, **kwargs):
            output = json.loads(await super().invoke(messages, **kwargs))
            task = output['tasks'][0]
            task['condition_updates'] = [dict(name='marketplace', value='Amazon',
                raw_text='ACOS', citations=task['supported_claims'][0]['citations'])]
            return json.dumps(output)
    provider = Updating(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=provider.settings, deadline=time.monotonic() + 60))
    assert result['task_assessments'] == [{'task_id': 't1', 'status': 'needs_clarification'}]
    assert all(item.status == 'pending' for item in plan.tasks[0].condition_requirements)


@pytest.mark.parametrize('condition_value,expected', [
    ('demomart-us', 'pending_semantic_verification'),
    (None, 'pending_semantic_verification'),
    ('another-market', 'needs_clarification'),
])
def test_literal_source_scope_can_only_proceed_to_independent_verification(condition_value, expected):
    request = facts('ACOS 是什么？')
    proposal = concept()
    proposal['tasks'][0]['domains'] = ['platform_rules']
    plan = validate_plan(proposal, request)
    reference = prepared('DemoMart 适用站点 demomart-us，佣金 15%。', request).payload()['evidence'][0]['reference']
    snapshot = prepare_review(request, plan, [reference])
    class Scoped(Reviewer):
        async def invoke(self, messages, **kwargs):
            output = json.loads(await super().invoke(messages, **kwargs))
            task = output['tasks'][0]
            task['condition_updates'] = [dict(name=name, value=value,
                raw_text=reference['actual_text'], citations=task['supported_claims'][0]['citations'])
                for name, value in [('platform', 'DemoMart'), ('marketplace', condition_value)]]
            return json.dumps(output)
    provider = Scoped(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider,
        settings=provider.settings, deadline=time.monotonic() + 60))
    assert result['task_assessments'] == [{'task_id': 't1', 'status': expected}]
    assert not result['generation_authorized']
    assert all(item.status == 'pending' for item in plan.tasks[0].condition_requirements)


def test_async_reader_is_awaited_and_manifest_tampering_fails_before_count():
    from app.modules.qa.evidence_review import PreparedReview
    snapshot = prepared()
    provider = Reviewer(config())
    async def reader():
        return PreparedReview(snapshot.snapshot_json + ' ', snapshot.manifest_sha256)
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(reader, provider, settings=provider.settings,
            deadline=time.monotonic() + 60))
    assert exc.value.code == 'review_invalid'
    assert provider.inputs == [] and provider.invocations == []


def test_second_review_cannot_reuse_first_budget_after_evidence_growth():
    request = facts('ACOS 是什么？')
    snapshots = [prepared(request=request), prepared('grown evidence', request)]
    current = [0]
    class Growing(Reviewer):
        async def count_input(self, messages):
            self.count = 100 if not self.inputs else self.settings.qa_model_context_tokens
            return await super().count_input(messages)
        async def invoke(self, messages, **kwargs):
            response = await super().invoke(messages, **kwargs)
            current[0] = 1
            return response
    provider = Growing(config())
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
            settings=provider.settings, deadline=time.monotonic() + 60))
    assert exc.value.code == 'chat_context_budget_exceeded'
    assert len(provider.invocations) == 1 and len(provider.inputs) == 2
    assert [call['budget']['status'] for call in exc.value.calls] == ['ready', 'exceeded']


@pytest.mark.parametrize('changes', [{'qa_review_timeout_seconds': 0},
    {'qa_review_timeout_seconds': 61}, {'qa_review_output_max_tokens': 63},
    {'qa_review_output_max_tokens': 8193}])
def test_review_configuration_rejects_unbounded_or_empty_limits(changes):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        config(**changes)


def test_async_snapshot_and_message_response_use_configured_review_output():
    settings = config(qa_review_output_max_tokens=512)
    snapshot = prepared()
    class MessageReviewer(Reviewer):
        async def invoke(self, messages, **kwargs):
            content = await super().invoke(messages, **kwargs)
            return type('Response', (), {'content': content})()
    provider = MessageReviewer(settings)
    async def reader():
        await asyncio.sleep(0)
        return snapshot
    result = asyncio.run(review_current_evidence(reader, provider, settings=settings,
        deadline=time.monotonic() + 60))
    assert result['status'] == 'bindings_validated'
    assert provider.invocations[0][1] == 512
    assert result['calls'][0]['budget']['output_reserved'] == 512


def test_snapshot_reader_wait_is_included_in_shared_deadline():
    settings = config(qa_review_timeout_seconds=0.02)
    provider = Reviewer(settings)
    snapshot = prepared()
    async def reader():
        await asyncio.sleep(10)
        return snapshot
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(reader, provider, settings=settings,
            deadline=time.monotonic() + 60))
    assert exc.value.code == 'review_timeout'
    assert provider.inputs == [] and provider.invocations == []


def test_snapshot_serialization_retry_does_not_consume_model_retry():
    from sqlalchemy.exc import OperationalError
    from app.modules.qa.executor import Execution
    settings = config()
    execution = Execution(None, settings, None, 'fixture', 1)
    reads = []
    async def phase(state, **kwargs):
        reads.append(1)
        if len(reads) == 1:
            original = type('SerializationFailure', (Exception,), {'sqlstate': '40001'})()
            raise OperationalError(None, None, original)
        return {'review_references': []}
    execution.snapshot_phase = phase
    result = asyncio.run(execution.read_review_snapshot({}))
    assert result == {'review_references': []} and len(reads) == 2
    assert execution.review_session is None


def test_bounded_recheck_is_not_a_boundless_count_retry():
    settings = config()
    request = facts('ACOS 是什么？')
    snapshots = [prepared(text, request) for text in ('one', 'two', 'three')]
    current = [0]
    class Churning(Reviewer):
        async def count_input(self, messages):
            result = await super().count_input(messages)
            current[0] += 1
            return result
    provider = Churning(settings)
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshots[current[0]], provider,
            settings=settings, deadline=time.monotonic() + 60))
    assert exc.value.code == 'evidence_changed'
    assert len(provider.inputs) == 2 and provider.invocations == []


def test_complete_body_is_observable_without_provider_parsing_the_input():
    snapshot = prepared()
    entry = snapshot.payload()['evidence'][0]
    text = entry['reference']['actual_text']
    class Recording(CountedProvider):
        async def invoke(self, messages, **kwargs):
            self.sent = messages
            return json.dumps(dict(version=1, manifest_sha256=snapshot.manifest_sha256,
                tasks=[dict(task_id='t1', supported_claims=[dict(text='proposal',
                    citations=[dict(evidence_key=entry['evidence_key'], quote=text, start=0, end=len(text))])],
                    condition_updates=[], unresolved=[], conflicts=[], needs_supplement=[])]))
    provider = Recording(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider, settings=provider.settings,
        deadline=time.monotonic() + 60))
    assert json.loads(provider.sent[1]['content'])['input'] == review_input(snapshot.payload())
    assert result['generation_authorized'] is False


def test_empty_evidence_skips_even_a_provider_that_accepts_empty_input():
    request = facts('ACOS 是什么？')
    snapshot = prepare_review(request, validate_plan(concept(), request), [])
    class Empty(CountedProvider):
        async def invoke(self, messages, **kwargs):
            return json.dumps(dict(version=1, manifest_sha256=snapshot.manifest_sha256,
                tasks=[dict(task_id='t1', supported_claims=[], condition_updates=[],
                    unresolved=[], conflicts=[], needs_supplement=[])]))
    provider = Empty(config())
    result = asyncio.run(review_current_evidence(lambda: snapshot, provider, settings=provider.settings,
        deadline=time.monotonic() + 60))
    assert provider.inputs == []
    assert result['task_assessments'] == [{'task_id': 't1', 'status': 'needs_source'}]


def test_review_session_does_not_reset_call_allowance_between_invocations():
    from app.modules.qa.evidence_review import ReviewSession
    settings = config()
    provider = Reviewer(settings)
    session = ReviewSession.start(settings, time.monotonic() + 60)
    snapshot = prepared()
    for _ in range(2):
        asyncio.run(review_current_evidence(lambda: snapshot, provider, settings=settings,
            deadline=time.monotonic() + 60, session=session))
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, provider, settings=settings,
            deadline=time.monotonic() + 60, session=session))
    assert exc.value.code == 'evidence_changed'
    assert len(provider.invocations) == len(provider.inputs) == len(session.calls) == 2


def test_review_session_expiry_survives_invocation_boundaries():
    from app.modules.qa.evidence_review import ReviewSession
    settings = config()
    provider = Reviewer(settings)
    snapshot = prepared()
    session = ReviewSession(time.monotonic() - 1, [])
    with pytest.raises(QAFailure) as exc:
        asyncio.run(review_current_evidence(lambda: snapshot, provider, settings=settings,
            deadline=time.monotonic() + 60, session=session))
    assert exc.value.code == 'review_timeout'
    assert provider.inputs == []


def test_executor_retrieval_batch_allowance_is_shared_across_tasks():
    from app.modules.qa.executor import Execution
    execution = Execution(None, config(), None, 'fixture', 1)
    for i in range(4):
        state = dict(execution_version=3, plan_task=dict(task_id='t'+str(i+1)))
        execution.take_retrieval_batch(state); execution.take_retrieval_batch(state)
    with pytest.raises(QAFailure) as exc:
        execution.take_retrieval_batch(dict(execution_version=3, plan_task=dict(task_id='t5')))
    assert exc.value.code == 'retrieval_batch_limit' and execution.retrieval_batches == 8
    execution = Execution(None, config(), None, 'fixture', 1)
    state = dict(execution_version=3, plan_task=dict(task_id='t1'))
    execution.take_retrieval_batch(state); execution.take_retrieval_batch(state)
    with pytest.raises(QAFailure): execution.take_retrieval_batch(state)
    assert execution.task_retrieval_batches == {'t1': 2}
