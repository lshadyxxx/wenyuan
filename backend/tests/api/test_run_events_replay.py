"""Replay failure paths: auth, hidden/unknown runs, failed terminals, long paging.

Cross-account access is deliberately folded into 404 (never 403) so the API does
not confirm that another account's run exists. Event pages are capped at 200
rows; the stream must still deliver every row for a terminal run.
"""
import asyncio
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.modules.conversations.models import Message
from app.modules.qa.models import RunEvent
from support.indexing import world  # noqa: F401 - pytest fixture
from support.qa import ready, create_question, execute, FakeModels


def stream_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


def test_event_replay_requires_authentication_and_hides_foreign_runs(world, tmp_path):
    ready(world, tmp_path)
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    world[0].post(f'/api/v1/runs/{rid}/stop')
    client = world[0]
    state = dict(client.cookies), client.headers.get('X-CSRF-Token', '')

    client.cookies.clear()
    client.headers.pop('X-CSRF-Token', None)
    assert client.get(f'/api/v1/runs/{rid}/events').status_code == 401

    client.cookies.update(state[0])
    client.headers['X-CSRF-Token'] = state[1]
    assert client.get(f'/api/v1/runs/{uuid4()}/events').status_code == 404

    created = client.post('/api/v1/accounts', json={'username': 'replay-outsider'})
    assert created.status_code == 201, created.text
    temporary = created.json()['temporary_password']
    client.cookies.clear()
    client.headers.pop('X-CSRF-Token', None)
    login = client.post('/api/v1/auth/login', json={'username': 'replay-outsider', 'password': temporary})
    assert login.status_code == 200, login.text
    client.headers['X-CSRF-Token'] = login.json()['csrf_token']
    password = client.post('/api/v1/auth/password', json={
        'current_password': temporary, 'password': 'replay-outsider-password'})
    assert password.status_code == 200, password.text
    client.headers['X-CSRF-Token'] = password.json()['csrf_token']
    denied = client.get(f'/api/v1/runs/{rid}/events')
    assert denied.status_code == 404 and denied.json()['code'] == 'run_not_found'


def test_failed_run_replay_exposes_failed_terminal(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    model = FakeModels()
    model.output = '没有引用的未完成回答'
    asyncio.run(execute(world, rid, model, search))
    run = world[0].get(f'/api/v1/runs/{rid}').json()
    assert run['run_state'] == 'failed'

    body = world[0].get(f'/api/v1/runs/{rid}/events').text
    assert 'event: stage_changed' in body
    events = stream_events(world[0].get(f'/api/v1/runs/{rid}/events'))
    finished = [row for row in events if row['data'].get('run_state') in {'failed', 'interrupted'}]
    assert finished and finished[-1]['data']['run_state'] == 'failed'
    assert events[-1]['seq'] == run['last_seq']


def test_long_terminal_replay_delivers_every_page(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    saved = world[0].get(f'/api/v1/runs/{rid}').json()
    base = saved['last_seq']
    with Session(world[2]) as db, db.begin():
        message = db.get(Message, UUID(rid))
        for offset in range(1, 251):
            db.add(RunEvent(run_id=UUID(rid), seq=base + offset, event_type='activity',
                protocol_version=1, data={'text': f'追加步骤 {offset}'},
                created_at=datetime.now(UTC)))
        message.last_seq = base + 250

    rows = stream_events(world[0].get(f'/api/v1/runs/{rid}/events'))
    assert len(rows) == base + 250
    assert [row['seq'] for row in rows] == list(range(1, base + 251))
    assert rows[-1]['data']['text'] == '追加步骤 250'
