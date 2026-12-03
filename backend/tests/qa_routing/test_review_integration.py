"""Public requests and fenced executor with controlled, binding-only review replies."""
import asyncio
import json
import os
from datetime import timedelta
from uuid import UUID
import pytest
from sqlalchemy.orm import Session
from app.modules.conversations.models import Message
from app.modules.qa.models import RunEvent
from app.modules.qa.service import now
from qa_routing.planning_fixtures import concept
from support.qa import FakeModels, ready, create_question
from support.qa_models import bound_review, execute_planned as execute
if os.environ.get('WENYUAN_TEST_POSTGRES') == '1':
    from support.generations_postgres import world
else:
    from support.indexing import world


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


class ReviewModel(FakeModels):
    def __init__(self, kind='support'):
        super().__init__()
        self.kind, self.review_inputs = kind, []

    async def invoke(self, messages, *, max_output_tokens=None):
        data = json.loads(messages[-1]['content'])
        assert self.factory.kw['bind'].sync_engine.pool.checkedout() == 0
        if 'input' not in data:
            return json.dumps(concept())
        self.review_inputs.append(messages)
        response = json.loads(bound_review(messages))
        task = response['tasks'][0]
        if self.kind == 'unsupported':
            task['supported_claims'] = []
        elif self.kind == 'unresolved':
            task['unresolved'] = [dict(name='platform', reason='Unknown applicability')]
        elif self.kind == 'conflict':
            task['conflicts'] = [dict(topic='Unverified disagreement', alternatives=[
                task['supported_claims'][0], task['supported_claims'][0]])]
        elif self.kind == 'supplement':
            task['needs_supplement'] = [dict(query='Current applicability', reason='Missing source', condition_names=[])]
        elif self.kind == 'invalid':
            task['supported_claims'][0]['citations'][0]['quote'] = 'invented'
        elif self.kind == 'expired':
            async with self.factory() as db, db.begin():
                row = await db.get(Message, self.run_id)
                row.lease_until = now() - timedelta(seconds=1)
        return json.dumps(response)


def test_planning_budget_overflow_is_explained_without_calling_model(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_model_context_tokens = 4096
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    model = ReviewModel()
    async def count(messages):
        return {}
    async def forbidden(*args, **kwargs):
        raise AssertionError('Overflow must be rejected before any model invocation')
    model.count_input = count
    model.invoke = forbidden
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert current['error'] == {}
    assert current['result_context']['task_results'][0]['outcome'] == 'coverage_gap'
    assert '预算' in current['content'] and '不表示知识库没有相关资料' in current['content']
    assert not current['source_references'] and not current['turn_context']['cited_ref_nos']
    assert current['turn_context']['coverage']['budget_degradation']['stage'] == 'plan_request'
    assert model.generated == 0


@pytest.mark.parametrize('kind,outcome', [('support', 'technical_error'), ('unsupported', 'unsupported'),
    ('unresolved', 'needs_clarification'), ('conflict', 'source_conflict'), ('supplement', 'needs_source')])
def test_binding_review_persists_audit_and_never_authorizes_generation(world, tmp_path, kind, outcome):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    model = ReviewModel(kind)
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == ('failed' if outcome == 'technical_error' else 'succeeded'), current
    assert current['result_context']['task_results'][0]['outcome'] == outcome
    assert current['error'] == (current['result_context']['task_results'][0]['error'] or {})
    assert model.generated == 0 and not current['source_references']
    assert current['turn_context']['prompt_messages'] == []
    assert current['turn_context']['coverage']['model_call_planned'] is False
    assert 'planning_context' not in current
    with Session(world[2]) as db:
        saved = db.get(Message, UUID(rid))
        audit = saved.planning_context['evidence_review']
        assert not audit['semantic_verified'] and not audit['generation_authorized']
        assert audit['source_manifest_sha256'] == saved.turn_context['coverage']['evidence_review']['source_manifest_sha256']
        assert len(audit['calls']) == len(model.review_inputs) == 1
        assert audit['calls'][0]['input_messages'] == model.review_inputs[0]
        assert audit['calls'][0]['budget']['exact'] is True
        assert len(saved.planning_context['revisions']) == 1
        events = db.query(RunEvent).filter_by(run_id=UUID(rid), event_type='task_result').all()
        assert len(events) == 2 and all(item.data['result_context'] == saved.result_context for item in events)
        assert saved.result_context == current['result_context']
    stream = world[0].get('/api/v1/runs/' + rid + '/events').text
    assert 'event: task_result' in stream and 'SECRET' not in stream
    if outcome == 'needs_clarification':
        assert current['result_context']['clarification']['targets'][0]['task_id'] == 't1'


@pytest.mark.parametrize('kind,code', [('invalid', 'review_invalid'), ('unverified', 'chat_token_count_unverified')])
def test_failed_review_is_audited_without_freezing(world, tmp_path, kind, code):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    model = ReviewModel(kind)
    if kind == 'unverified':
        original = model.count_input
        async def count(messages):
            data = json.loads(messages[-1]['content'])
            return None if 'input' in data else await original(messages)
        model.count_input = count
    run_async(execute(world, rid, model, search))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed' and result['error']['code'] == code
    assert model.generated == 0 and result['turn_context']['state'] == 'pending'
    assert result['result_context']['task_results'][0]['outcome'] == 'technical_error'
    with Session(world[2]) as db:
        audit = db.get(Message, UUID(rid)).planning_context['evidence_review']
        assert audit['status'] == 'failed' and audit['error'] == code
        assert len(audit['calls']) == (2 if kind == 'invalid' else 1)


def test_review_budget_overflow_returns_explained_coverage_gap(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    model = ReviewModel()
    original = model.count_input
    async def count(messages):
        report = await original(messages)
        if 'input' in json.loads(messages[-1]['content']):
            report['count'] = 1000000
        return report
    model.count_input = count
    run_async(execute(world, rid, model, search))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result['error']
    assert result['result_context']['task_results'][0]['outcome'] == 'coverage_gap'
    assert result['diagnostics']['budget_degradation']['reason'] == 'chat_context_budget_exceeded'
    assert '预算' in result['content'] and not result['source_references']
    assert model.generated == 0


def test_compact_review_can_run_without_enabling_retrieval_agent(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_review_protocol = 'compact'
    assert world[4].retrieval_agent_enabled is False
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    class Compact(ReviewModel):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            if 'input' not in data:
                return json.dumps(concept())
            self.review_inputs.append(messages)
            assert 'manifest_sha256' not in data
            entry = data['input']['evidence'][0]
            assert entry['evidence_key'] == 's1'
            return json.dumps(dict(version=1,tasks=[dict(task_id='t1',supported_claims=[dict(
                text='退货需保留原包装。', citations=[dict(evidence_key='s1',quote=entry['reference']['actual_text'])])],
                condition_updates=[],unresolved=[],conflicts=[],needs_supplement=[])]))
    model = Compact()
    run_async(execute(world, rid, model, search))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['error']['code'] == 'semantic_review_unverified'
    assert len(model.review_inputs) == 1 and model.generated == 0


def test_review_late_write_loses_lease_and_cannot_persist_or_freeze(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    model = ReviewModel('expired'); model.run_id = UUID(rid)
    run_async(execute(world, rid, model, search))
    with Session(world[2]) as db:
        saved = db.get(Message, UUID(rid))
        assert 'evidence_review' not in saved.planning_context
        assert saved.result_context == {} and not saved.content
        assert saved.turn_context['state'] == 'pending'
    assert model.generated == 0


def test_path_configuration_changed_after_review_never_freezes(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    class Changed(ReviewModel):
        async def invoke(self, messages, **kwargs):
            reply = await super().invoke(messages, **kwargs)
            if 'input' in json.loads(messages[-1]['content']):
                world[4].rerank_model_name = 'changed-after-review-fixture'
            return reply
    model = Changed()
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'failed', current
    assert current['error']['code'] == 'qa_configuration_changed'
    assert current['turn_context']['state'] == 'pending' and model.generated == 0
    with Session(world[2]) as db:
        audit = db.get(Message, UUID(rid)).planning_context['evidence_review']
        assert audit['status'] == 'failed' and len(audit['calls']) == 1


@pytest.mark.parametrize('action', ['transform', 'extract', 'summarize'])
def test_current_message_processing_uses_actual_user_text_not_selected_kb(world, tmp_path, action):
    ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = 'Process this text: hello customer, order AB-123 is pending.'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']
    class TextModel(ReviewModel):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            assert 'input' not in data, 'Current text must not enter external evidence review'
            proposal = concept(); task = proposal['tasks'][0]
            task.update(action=action, target=question, standalone_question=question, constraints=[],
                input_refs=['msg_1'])
            task['evidence'].update(basis='input_bound', coverage='focused', allowed_source_refs=['msg_1'])
            return json.dumps(proposal)
        async def stream(self, messages, **kwargs):
            assert question in str(messages)
            assert 'source_kind' not in str(messages) and 'selected_knowledge_base' not in str(messages)
            async for part in super().stream(messages, **kwargs):
                yield part
    model = TextModel()
    def no_search(*args):
        raise AssertionError('Explicit current-message processing must not retrieve selected KB')
    run_async(execute(world, rid, model, no_search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert current['result_context']['task_results'][0]['outcome'] == 'ready'
    assert model.generated == 1 and not current['source_references']


def test_supplement_changes_manifest_once_with_same_scope_and_shared_review_limit(world, tmp_path):
    _, _, store, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    scopes = []
    from support.multi_qa import indexed
    other = world[0].post('/api/v1/knowledge-bases', json={'name': 'Second fixture KB'}).json()['id']
    _, second = indexed(world, tmp_path, other, 'Second qualified source for fixture applicability.')
    # Both sources are selected through HTTP; the supplement must not widen this scope.
    world[0].post('/api/v1/runs/' + rid + '/stop')
    _, _, response = create_question(world, question='ACOS 是什么？')
    world[0].post('/api/v1/runs/' + response.json()['assistant_message']['id'] + '/stop')
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    from uuid import uuid4
    response = world[0].post('/api/v1/sessions/' + sid + '/questions', json=dict(
        request_id=str(uuid4()), question='ACOS 是什么？', knowledge_base_ids=[world[3], other]))
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    def supplemented(settings, query, vector, ids, limit):
        scopes.append(list(ids))
        result = search(settings, query, vector, ids, limit)
        return result if len(scopes) == 1 else [[*result[0], *[{'id': row['id'], 'entity': row} for row in second.rows.values()]], []]
    model = ReviewModel('supplement')
    run_async(execute(world, rid, model, supplemented))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    assert len(scopes) == len(model.review_inputs) == 2
    assert all(set(scope) == {world[3], other} for scope in scopes)
    manifests = [json.loads(item[-1]['content'])['manifest_sha256'] for item in model.review_inputs]
    assert manifests[0] != manifests[1]
    assert model.generated == 0
    with Session(world[2]) as db:
        audit = db.get(Message, UUID(rid)).planning_context['evidence_review']
        assert audit['supplement']['batches'] == 2 and len(audit['calls']) == 2


def test_multiple_evidence_tasks_share_one_review_and_persist_distinct_outcomes(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = 'ACOS 和退货规则分别是什么？'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']
    class Multiple(ReviewModel):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            if 'input' in data:
                self.review_inputs.append(messages)
                reply = json.loads(bound_review(messages))
                reply['tasks'][1]['unresolved'] = [dict(name='platform', reason='Unknown applicability')]
                return json.dumps(reply)
            from copy import deepcopy
            proposal = concept()
            proposal['tasks'][0].update(standalone_question=question, target=question, constraints=[])
            second = deepcopy(proposal['tasks'][0]); second['task_id'] = 't2'
            proposal['tasks'].append(second)
            return json.dumps(proposal)
    model = Multiple()
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'failed', current
    assert current['error']['code'] == 'semantic_review_unverified'
    assert [(item['task_id'], item['outcome']) for item in current['result_context']['task_results']] == [
        ('t1', 'technical_error'), ('t2', 'needs_clarification')]
    assert len(model.review_inputs) == 1 and model.generated == 0
    data = json.loads(model.review_inputs[0][-1]['content'])['input']
    assert len(data['evidence']) == 1 and data['tasks'][0]['evidence_keys'] == data['tasks'][1]['evidence_keys']
    assert current['turn_context']['coverage']['task_coverages'].keys() == {'t1', 't2'}


def test_multiple_tasks_authorize_only_the_verified_evidence_task(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = 'ACOS 和退货规则分别是什么？'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']

    class Multiple(ReviewModel):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            if 'input' in data:
                self.review_inputs.append(messages)
                reply = json.loads(bound_review(messages))
                reply['tasks'][1]['unresolved'] = [dict(name='platform', reason='Unknown applicability')]
                return json.dumps(reply)
            from copy import deepcopy
            proposal = concept()
            proposal['tasks'][0].update(standalone_question=question, target=question, constraints=[])
            second = deepcopy(proposal['tasks'][0]); second['task_id'] = 't2'
            proposal['tasks'].append(second)
            return json.dumps(proposal)

        async def verify(self, messages, *, max_output_tokens=None):
            data = json.loads(messages[-1]['content'])
            return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'],
                tasks=[dict(task_id=task['task_id'], verdicts=[dict(
                    index=claim['index'], verdict='insufficient' if claim['kind'] == 'condition_scope' else 'entailed', reason='fixture')
                    for claim in task['claims']]) for task in data['tasks']]))

    model = Multiple()
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'succeeded', current
    outcomes = {item['task_id']: item['outcome'] for item in current['result_context']['task_results']}
    assert outcomes == {'t1': 'ready', 't2': 'needs_clarification'}
    assert model.generated == 1
    assert current['source_references'] and 'ACOS' in str(current['turn_context']['prompt_messages'])
    assert current['turn_context']['coverage']['evidence_review']['semantic_verified'] is False


def test_serialization_retry_reuses_review_call_and_deadline(world, tmp_path, monkeypatch):
    from sqlalchemy.exc import DBAPIError
    from app.modules.qa.executor import Execution
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    _, _, response = create_question(world, question='ACOS 是什么？')
    rid = response.json()['assistant_message']['id']
    original, attempts = Execution.snapshot_phase, []
    async def snapshot(execution, state, checked=None, **kwargs):
        if checked is not None:
            attempts.append(execution.review_session.expires)
            if len(attempts) == 1:
                error = type('Serialization', (Exception,), {'sqlstate': '40001'})()
                raise DBAPIError('fixture', {}, error)
        return await original(execution, state, checked=checked, **kwargs)
    monkeypatch.setattr(Execution, 'snapshot_phase', snapshot)
    model = ReviewModel()
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'failed', current
    assert current['error']['code'] == 'semantic_review_unverified'
    assert len(model.review_inputs) == 1 and len(attempts) == 2 and attempts[0] == attempts[1]
    with Session(world[2]) as db:
        assert db.query(RunEvent).filter_by(run_id=UUID(rid), event_type='task_result').count() == 2


def test_mixed_plan_keeps_independent_plain_result_without_generating_evidence_claim(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = '你好；请按所选资料解释 ACOS'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']
    class Mixed(ReviewModel):
        async def invoke(self, messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            if 'input' in data:
                self.review_inputs.append(messages)
                return bound_review(messages)
            from copy import deepcopy
            proposal = concept(); source = proposal['tasks'][0]
            source.update(target=question, standalone_question=question, constraints=[])
            plain = deepcopy(source)
            plain.update(task_id='t2', action='converse', target='回应问候', standalone_question='你好', input_refs=[])
            proposal['tasks'].insert(0, plain)
            return json.dumps(proposal)
    model = Mixed(); model.output = '你好！'
    run_async(execute(world, rid, model, search))
    current = world[0].get('/api/v1/runs/' + rid).json()
    assert current['run_state'] == 'failed', current
    assert current['error']['code'] == 'semantic_review_unverified'
    outcomes = {item['task_id']: item['outcome'] for item in current['result_context']['task_results']}
    assert outcomes == {'t2': 'ready', 't1': 'technical_error'}
    assert model.generated == 1 and len(model.review_inputs) == 1
    assert 'ACOS' not in str(current['turn_context']['prompt_messages'])
    assert not current['source_references'] and '你好！' in current['content']
    with Session(world[2]) as db:
        events = db.query(RunEvent).filter_by(run_id=UUID(rid), event_type='task_result').order_by(RunEvent.seq).all()
        assert len(events) == 2 and all(item['outcome'] != 'ready' for item in events[0].data['result_context']['task_results'])
        assert events[1].data['result_context'] == current['result_context']
