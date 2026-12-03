"""Task execution ends independently of business success and dock retention."""
import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from support.indexing import world
from support.skill_tasks import setup, TaskModel
from support.qa import execute
from skill_runtime.test_conversational_sop import start, command
from app.modules.skill_runtime.models import SkillTask
from app.modules.skill_runtime.tasks import now


def test_execution_ends_and_detaches_even_without_complete_business_result(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] += '，售价19.99'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    rid = response.json()['assistant_message']['id']
    model = TaskModel(dict(sku='LAMP-001', site='demomart-us', price=19.99))
    asyncio.run(execute(world, rid, model, search), loop_factory=asyncio.SelectorEventLoop)
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    task = listing['items'][0]
    assert task['status'] == 'ended'
    assert task['outcome'] == 'blocked'
    assert task['ended_at'] and listing['active_task'] is None
    assert 'pause' not in task['permitted_actions']
    run = world[0].get('/api/v1/runs/' + rid).json()
    assert run['result_context']['skill_task']['status'] == 'ended'
    # A stale default client must not silently resume the ended task.
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='下一步是什么', skill_id=payload['skill_id'], skill_selection='default'))
    assert response.status_code == 202, response.text
    assert 'skill_pending_turn' not in response.json()['assistant_message']['execution_context']


@pytest.mark.parametrize('outcome', ['complete', 'partial', 'blocked'])
def test_full_dock_evicts_earliest_ended_and_preserves_history(world, tmp_path, outcome):
    sid, payload, search, _ = setup(world, tmp_path)
    first = start(world, sid, payload, search)
    with Session(world[2]) as db, db.begin():
        row = db.get(SkillTask, UUID(first['id']))
        # Finish order differs from creation order. Only finish order controls eviction.
        oldest, newer = uuid4(), uuid4()
        for index, identifier in enumerate([oldest, newer, uuid4(), uuid4()]):
            db.add(SkillTask(id=identifier, session_id=row.session_id, principal_id=row.principal_id,
                skill_id=row.skill_id, skill_sha256=row.skill_sha256, status='ended' if index < 2 else 'paused',
                version=1, parameters={}, field_sources={}, scope=[], expires_at=row.expires_at,
                runtime={'outcome': outcome}, created_at=now()-timedelta(minutes=4-index),
                ended_at=now()-timedelta(minutes=20 if index == 1 else 10) if index < 2 else None))
    before = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert len(before['items']) == 5
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={**payload, 'request_id':str(uuid4())})
    assert response.status_code == 202, response.text
    asyncio.run(execute(world, response.json()['assistant_message']['id'], TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    after = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    ids = {item['id'] for item in after['items']}
    assert len(ids) == 5 and str(newer) not in ids and str(oldest) in ids
    assert first['id'] in ids and after['active_task']['id'] not in {item['id'] for item in before['items']}
    history = world[0].get('/api/v1/skill-tasks/' + str(newer))
    assert history.status_code == 200 and history.json()['status'] == 'ended'
    assert history.json()['outcome'] == outcome and history.json()['permitted_actions'] == []
    with Session(world[2]) as db:
        assert db.get(SkillTask, newer).dock_hidden_at is not None
        assert db.get(SkillTask, UUID(first['id'])).status == 'paused'
    denied, _ = command(world, history.json(), 'resume')
    assert denied.status_code == 409 and denied.json()['code'] == 'task_archived'


def test_five_unfinished_tasks_cannot_be_evicted(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    first = start(world, sid, payload, search)
    with Session(world[2]) as db, db.begin():
        row = db.get(SkillTask, UUID(first['id']))
        for _ in range(4):
            db.add(SkillTask(id=uuid4(), session_id=row.session_id, principal_id=row.principal_id,
                skill_id=row.skill_id, skill_sha256=row.skill_sha256, status='paused', version=1,
                parameters={}, field_sources={}, scope=[], runtime={}, expires_at=row.expires_at))
    before = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['items']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={**payload, 'request_id':str(uuid4())})
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    after = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['items']
    assert {item['id']: item['status'] for item in after} == {item['id']: item['status'] for item in before}
    assert 'capacity_reached' in str(world[0].get('/api/v1/runs/' + rid).json())


@pytest.mark.parametrize('outcome', ['complete', 'partial'])
def test_verified_result_outcome_is_separate_from_ended_status(world, tmp_path, monkeypatch, outcome):
    from app.modules.skill_runtime import completion
    monkeypatch.setattr(completion, 'evaluate', lambda *args, **kwargs: dict(outcome=outcome, missing_requirements=[]))
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] += '，售价19.99'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(dict(sku='LAMP-001',site='demomart-us',price=19.99)), search), loop_factory=asyncio.SelectorEventLoop)
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    task = listing['items'][0]
    assert listing['active_task'] is None and task['status'] == 'ended'
    assert task['outcome'] == outcome and task['result_run_id'] == rid


def test_stopped_execution_is_ended_while_waiting_and_pause_are_not(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    first = start(world, sid, payload, search)
    assert first['status'] == 'waiting' and first['ended_at'] is None
    response = world[0].post('/api/v1/skill-tasks/' + first['id'] + '/respond', json=dict(
        request_id=str(uuid4()), expected_version=first['version'], interaction_id=first['interaction']['id'],
        action='submit', values={'price':19.99}))
    rid = response.json()['assistant_message']['id']
    assert world[0].post('/api/v1/runs/' + rid + '/stop').status_code == 200
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert listing['active_task'] is None
    task = listing['items'][0]
    assert task['status'] == 'ended' and task['outcome'] == 'blocked' and task['ended_at']
    # Explicit resumption remains available and does not extend the expiry.
    resumed, _ = command(world, task, 'resume')
    assert resumed.status_code == 202, resumed.text
    assert resumed.json()['task']['status'] == 'ready'
    assert resumed.json()['task']['ended_at'] is None
    assert resumed.json()['task']['expires_at'] == first['expires_at']


def test_exhausted_explicit_resumption_returns_to_ended(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    first = start(world, sid, payload, search)
    with Session(world[2]) as db, db.begin():
        from app.modules.skill_runtime.models import SkillInteraction
        from sqlalchemy import update
        row = db.get(SkillTask, UUID(first['id']))
        row.status = 'ended'; row.ended_at = now()
        row.runtime = {**row.runtime, 'model_call_limit':len(row.runtime['model_dispatches']), 'outcome':'blocked'}
        db.execute(update(SkillInteraction).where(SkillInteraction.task_id == row.id).values(status='superseded'))
    first = world[0].get('/api/v1/skill-tasks/' + first['id']).json()
    resumed, _ = command(world, first, 'resume')
    assert resumed.status_code == 202, resumed.text
    from app.modules.qa.executor import Executor, Execution
    async def dispatch():
        executor = Executor(world[0].app.state.session_factory, world[4])
        claim = await executor.claim()
        assert claim
        models = TaskModel(); models.settings = world[4]
        await Execution(executor.factory, world[4], claim[0], executor.owner, claim[1], models=models, search=search).run()
        assert models.tool_rounds == 0
    asyncio.run(dispatch(), loop_factory=asyncio.SelectorEventLoop)
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert listing['active_task'] is None
    assert listing['items'][0]['status'] == 'ended'
