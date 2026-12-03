"""Run task persistence through the same HTTP entry points on a private PG schema."""
import asyncio
from uuid import uuid4
from support.generations_postgres import world
from support.qa import execute
from support.skill_tasks import setup, TaskModel


def test_postgres_only_one_reply_consumes_current_version(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    body = dict(request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'],
        action='submit', values={'price':19.99})
    url = '/api/v1/skill-tasks/'+task['id']+'/respond'
    response = world[0].post(url, json=body)
    assert response.status_code == 202, response.text
    duplicate = world[0].post(url, json=body)
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()['assistant_message']['id'] == response.json()['assistant_message']['id']
    body['request_id'] = str(uuid4())
    assert world[0].post(url, json=body).status_code == 409
    asyncio.run(execute(world, response.json()['assistant_message']['id'], TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters']['price'] == 19.99
    assert updated['version'] == 2
