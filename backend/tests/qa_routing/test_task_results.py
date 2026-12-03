"""Task result admission and frozen suggestion contract checks."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID
import pytest
from app.modules.qa.task_results import result_context, frozen_suggestions, result_text
from app.modules.qa.planning import validate_plan
from qa_routing.planning_fixtures import concept, facts


def test_unverified_binding_result_never_becomes_ready():
    plan = validate_plan(concept(), facts('ACOS 是什么？'))
    result = result_context(plan, review={'task_assessments': [dict(task_id='t1', status='pending_semantic_verification')]})
    assert result['task_results'][0]['outcome'] == 'technical_error'
    assert result['task_results'][0]['error']['code'] == 'semantic_review_unverified'
    assert not result['task_results'][0]['coverage']['generation_authorized']
    assert result['related_questions'] == []
    assert '出处绑定' in result_text(result)


@pytest.mark.parametrize('verified,completed', [(True,True), (True,False), (False,True)])
def test_review_answer_coverage_requires_completed_semantic_verification(verified, completed):
    plan = validate_plan(concept(), facts('ACOS 是什么？'))
    context = result_context(plan, completed=completed,
        review={'task_assessments':[dict(task_id='t1',status='verified' if verified else 'unsupported')]},
        coverage={'model_call_planned':False,'answer_from_verified_review':True})
    assert (context['task_results'][0]['outcome'] == 'ready') is (verified and completed)


def fixture():
    item = dict(id=str(UUID(int=2)), question='适用条件有哪些？', evidence_keys=['e_fixture'], source_manifest_sha256='a'*64)
    return SimpleNamespace(id=UUID(int=1), run_state='succeeded', result_context=dict(version=1,
        related_questions_status='ready', related_questions=[item]), turn_context=dict(state='frozen',
        run_id=str(UUID(int=1)), coverage=dict(evidence_keys=['e_fixture'],
            evidence_review=dict(source_manifest_sha256='a'*64))))


@pytest.mark.parametrize('change', ['state', 'run', 'manifest', 'key', 'empty', 'id', 'question', 'status'])
def test_suggestion_requires_exact_frozen_provenance(change):
    message = fixture()
    assert len(frozen_suggestions(message)) == 1
    if change == 'state': message.run_state = 'failed'
    if change == 'run': message.turn_context['run_id'] = str(UUID(int=99))
    if change == 'manifest': message.result_context['related_questions'][0]['source_manifest_sha256'] = 'b'*64
    if change == 'key': message.result_context['related_questions'][0]['evidence_keys'] = ['foreign']
    if change == 'empty': message.result_context['related_questions'][0]['evidence_keys'] = []
    if change == 'id': message.result_context['related_questions'][0]['id'] = 'bad'
    if change == 'question': message.result_context['related_questions'][0]['question'] = ' '
    if change == 'status': message.result_context['related_questions_status'] = 'unavailable'
    assert frozen_suggestions(message) == []


def test_suggestions_deduplicate_and_do_not_mutate_persisted_context():
    message = fixture()
    message.result_context['related_questions'] *= 2
    previous = deepcopy(message.result_context)
    assert len(frozen_suggestions(message)) == 1
    assert message.result_context == previous


def test_clarification_deduplicates_scope_aliases_and_asks_one_readable_question():
    plan = validate_plan(concept(), facts('ACOS 是什么？'))
    review = dict(task_assessments=[dict(task_id='t1', status='needs_clarification')],
        review=dict(tasks=[dict(task_id='t1', supported_claims=[], condition_updates=[], conflicts=[],
            unresolved=[dict(name='platform_name', reason='平台未知'),
                dict(name='platform', reason='同一条件'), dict(name='marketplace_name', reason='站点未知')])]))
    context = result_context(plan, review=review)
    assert context['clarification']['targets'][0]['missing_conditions'] == ['platform', 'marketplace']
    assert context['clarification']['question'] == '请确认适用的平台是哪个？'
