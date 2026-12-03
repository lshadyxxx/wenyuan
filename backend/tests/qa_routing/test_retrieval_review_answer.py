"""Normal HTTP entry, frozen review, independent verdict and persisted citations."""
import asyncio
import json
import os
import pytest

from qa_routing.planning_fixtures import concept
if os.environ.get('WENYUAN_TEST_POSTGRES') == '1':
    from support.generations_postgres import world
else:
    from support.indexing import world
from support.qa import FakeModels, ready, create_question
from support.qa_models import execute_planned


class ReviewedModel(FakeModels):
    def __init__(self, verdict):
        super().__init__()
        self.calls = []
        self.verdict = verdict

    async def invoke(self, messages, **kwargs):
        self.calls.append('invoke')
        data = json.loads(messages[-1]['content'])
        if 'facts' in data:
            return json.dumps(concept())
        assert 'input' in data, 'simple retrieval must reuse the planned standalone question'
        entry = data['input']['evidence'][0]
        return json.dumps(dict(version=1, tasks=[dict(task_id='t1', supported_claims=[dict(
            text='退货需要保留原包装。', citations=[dict(evidence_key=entry['evidence_key'],
                quote=entry['reference']['actual_text'])])], condition_updates=[], unresolved=[],
            conflicts=[], needs_supplement=[])]))

    async def verify(self, messages, **kwargs):
        self.calls.append('verify')
        data = json.loads(messages[-1]['content'])
        return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'], tasks=[dict(
            task_id=task['task_id'], verdicts=[dict(index=claim['index'], verdict=self.verdict,
                reason='controlled independent verdict') for claim in task['claims']]) for task in data['tasks']]))


@pytest.mark.parametrize('verdict', ['entailed', 'contradicted'])
@pytest.mark.parametrize('batch', [False, True])
def test_empty_generation_can_only_render_independently_verified_claims(world, tmp_path, verdict, batch):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_review_protocol = 'compact'
    world[4].retrieval_agent_enabled = False
    _, _, submitted = create_question(world, question='ACOS 是什么？')
    rid = submitted.json()['assistant_message']['id']
    model = ReviewedModel(verdict)
    if batch:
        from copy import deepcopy
        original = model.invoke
        async def invoke(messages, **kwargs):
            data = json.loads(messages[-1]['content'])
            if 'facts' in data:
                proposal = concept()
                task = deepcopy(proposal['tasks'][0]); task['task_id'] = 't2'
                proposal['tasks'].append(task)
                return json.dumps(proposal)
            response = json.loads(await original(messages, **kwargs))
            second = deepcopy(response['tasks'][0]); second['task_id'] = 't2'
            response['tasks'].append(second)
            return json.dumps(response)
        model.invoke = invoke
    model.output = ''
    asyncio.run(execute_planned(world, rid, model, search), loop_factory=asyncio.SelectorEventLoop)
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result['error']
    if verdict == 'entailed':
        assert model.generated == 1
        assert result['content'] == ('退货需要保留原包装。 [1]\n\n退货需要保留原包装。 [1]'
            if batch else '退货需要保留原包装。 [1]')
        assert result['turn_context']['cited_ref_nos'] == [1]
        assert result['diagnostics']['answer_fallback'] == 'verified_claims_after_empty_output'
        assert result['turn_context']['coverage']['model_call_planned'] is True
        assert result['result_context']['task_results'][0]['outcome'] == 'ready'
    else:
        assert model.generated == 0
        assert not result['source_references']
        assert result['result_context']['task_results'][0]['outcome'] == 'unsupported'


@pytest.mark.parametrize('verdict', ['entailed', 'contradicted'])
def test_simple_answer_reuses_verified_claims_only(world, tmp_path, verdict):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_compaction_enabled = False
    world[4].retrieval_agent_enabled = True
    _, _, submitted = create_question(world, question='ACOS 是什么？')
    rid = submitted.json()['assistant_message']['id']
    model = ReviewedModel(verdict)
    asyncio.run(
        execute_planned(world, rid, model, search),
        loop_factory=asyncio.SelectorEventLoop,
    )
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result['error']
    assert model.calls == ['invoke', 'invoke', 'verify']
    assert model.generated == 0
    if verdict == 'entailed':
        assert '退货需要保留原包装。 [1]' in result['content']
        assert result['turn_context']['cited_ref_nos'] == [1]
        assert result['result_context']['task_results'][0]['outcome'] == 'ready'
        assert result['turn_context']['coverage']['answer_from_verified_review']
        assert result['result_context']['task_results'][0]['coverage']['model_call_planned'] is False
        assert result['turn_context']['prompt_messages'] == []
    else:
        assert result['result_context']['task_results'][0]['outcome'] == 'unsupported'
        assert result['source_references'] == []
        assert '退货需要保留原包装' not in result['content']
