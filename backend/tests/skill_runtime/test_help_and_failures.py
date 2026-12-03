import asyncio
from uuid import uuid4

import pytest

from support.indexing import world
from support.qa import execute
from support.skill_tasks import setup, TaskModel


@pytest.mark.parametrize('question', [
    '这个技能怎么用', '这个技能能做什么', '介绍一下新品利润核算',
    '请问，这个技能怎么用？', '这个技能怎么用呀？', '这个技能有哪些功能？',
])
def test_skill_usage_question_explains_without_starting_business_task(world, tmp_path, question):
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] = question
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 202, response.text
    run_id = response.json()['assistant_message']['id']
    model = TaskModel()
    asyncio.run(execute(world, run_id, model, search))
    message = world[0].get('/api/v1/runs/' + run_id).json()
    assert message['run_state'] == 'succeeded', message['error']
    assert '使用方法' in message['content']
    assert '商品 SKU' in message['content']
    assert '平台站点' in message['content']
    assert model.tool_rounds == 0
    assert world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task'] is None


def test_help_keeps_pending_inputs_and_their_reply_version(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    run_id = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, run_id, TaskModel(), search))
    before = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={
        **payload, 'request_id': str(uuid4()), 'question': '这个技能怎么用',
        'skill_selection': 'default',
        'skill_turn': {'task_id': before['id'], 'expected_version': before['version']},
    })
    assert response.status_code == 202, response.text
    help_run = response.json()['assistant_message']['id']
    asyncio.run(execute(world, help_run, TaskModel(), search))
    after = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    assert after['version'] == before['version']
    assert after['parameters'] == before['parameters']
    assert after['interaction']['id'] == before['interaction']['id']
    assert '使用方法' in world[0].get('/api/v1/runs/' + help_run).json()['content']
    reply = world[0].post('/api/v1/skill-tasks/' + before['id'] + '/respond', json={
        'request_id': str(uuid4()), 'expected_version': before['version'],
        'interaction_id': before['interaction']['id'], 'action': 'submit', 'values': {'price': 20},
    })
    assert reply.status_code == 202, reply.text
    asyncio.run(execute(world, reply.json()['assistant_message']['id'], TaskModel(), search))
    assert world[0].get('/api/v1/skill-tasks/' + before['id']).json()['parameters']['price'] == 20


def test_internal_skill_failure_is_not_reported_as_model_unavailable(world, tmp_path, monkeypatch):
    from app.modules.skill_runtime.graph import SkillExecution

    sid, payload, search, _ = setup(world, tmp_path)
    async def broken_step(self):
        raise TypeError('private request content must not leak')
    monkeypatch.setattr(SkillExecution, 'act', broken_step)
    run_id = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, run_id, TaskModel(), search))
    message = world[0].get('/api/v1/runs/' + run_id).json()
    assert message['run_state'] == 'failed'
    assert message['error']['code'] == 'answer_execution_failed'
    assert message['error']['category'] == 'execution'
    assert message['error']['exception_type'] == 'TypeError'
    assert message['error']['detail']
    assert message['error']['suggestion']
    assert '检查模型服务' not in message['error']['message']
    assert 'private request content' not in str(message)


@pytest.mark.parametrize('question', [
    '帮我核算 LAMP-001 美国站利润',
    '这个技能怎么用？顺便帮我核算 LAMP-001 美国站利润',
])
def test_business_request_still_collects_required_inputs(world, tmp_path, question):
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] = question
    run_id = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, run_id, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    assert task['interaction']['kind'] == 'inputs'
    assert task['parameters']['sku'] == 'LAMP-001'


@pytest.mark.parametrize('status,code,category', [
    (401, 'model_access_denied', 'permission'),
    (403, 'model_access_denied', 'permission'),
    (429, 'model_rate_limited', 'capacity'),
    (400, 'model_request_invalid', 'arguments'),
    (503, 'model_service_unavailable', 'connection'),
])
def test_model_failures_have_safe_specific_details(world, tmp_path, monkeypatch, status, code, category):
    import httpx
    import openai
    from app.modules.skill_runtime.graph import SkillExecution

    sid, payload, search, _ = setup(world, tmp_path)
    async def failing_step(self):
        response = httpx.Response(status, request=httpx.Request('POST', 'https://model.test/v1/chat/completions'))
        raise openai.APIStatusError('private provider body', response=response, body={'secret': 'token'})
    monkeypatch.setattr(SkillExecution, 'act', failing_step)
    run_id = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, run_id, TaskModel(), search))
    error = world[0].get('/api/v1/runs/' + run_id).json()['error']
    assert error['code'] == code
    assert error['category'] == category
    assert 'private provider body' not in str(error)
    assert 'secret' not in str(error)
