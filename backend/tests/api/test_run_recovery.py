"""Recovery/stop/retry through the persisted public QA contract."""
import asyncio
from uuid import UUID, uuid4
from support.qa import ready, create_question, execute, FakeModels
from support.indexing import world


def test_stop_queued_is_idempotent_and_never_claimed(world, tmp_path):
    ready(world, tmp_path)
    sid, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    stopped = world[0].post('/api/v1/runs/' + rid + '/stop')
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()['run_state'] == 'cancelled'
    assert world[0].post('/api/v1/runs/' + rid + '/stop').json() == stopped.json()
    from app.modules.qa.executor import Executor
    assert asyncio.run(Executor(world[0].app.state.session_factory, world[4]).claim()) is None
    assert len(world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items']) == 2


def test_stop_running_preserves_committed_partial_and_closes_provider(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_heartbeat_seconds = 0.03
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    class SlowModels(FakeModels):
        closed = False
        async def stream(self, messages):
            try:
                yield '已保存的部分回答'
                await asyncio.sleep(30)
                yield '不应写入的尾部[1]'
            finally:
                self.closed = True
    model = SlowModels()
    async def scenario():
        task = asyncio.create_task(execute(world, rid, model, search))
        for _ in range(300):
            current = (await asyncio.to_thread(world[0].get, '/api/v1/runs/' + rid)).json()
            if current['content']:
                break
            await asyncio.sleep(0.01)
        assert current['content'] == '已保存的部分回答'
        stopped = (await asyncio.to_thread(world[0].post, '/api/v1/runs/' + rid + '/stop')).json()
        assert stopped['run_state'] == 'cancelled'
        await asyncio.wait_for(task, 2)
        assert model.closed
        final = (await asyncio.to_thread(world[0].get, '/api/v1/runs/' + rid)).json()
        assert final['content'] == '已保存的部分回答'
        assert final['knowledge_references'] and final['last_seq'] == stopped['last_seq']
    asyncio.run(scenario())


def test_completed_answer_wins_late_stop(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    before = world[0].get('/api/v1/runs/' + rid).json()
    assert world[0].post('/api/v1/runs/' + rid + '/stop').json() == before
    assert before['run_state'] == 'succeeded'


def test_retry_is_idempotent_new_attempt_with_original_scope_and_current_evidence(world, tmp_path):
    _, chunk, _, search = ready(world, tmp_path)
    sid, _, response = create_question(world)
    original = response.json()
    rid = original['assistant_message']['id']
    model = FakeModels(); model.output = '旧的未完成回答'
    asyncio.run(execute(world, rid, model, search))
    old = world[0].get('/api/v1/runs/' + rid).json()
    assert old['run_state'] == 'failed'
    world[0].patch('/api/v1/chunks/' + chunk['id'] + '/enabled', json={'enabled': False, 'expected_toggle_version': 1})
    world[4].chat_model_name = 'current-model'
    payload = {'request_id': str(uuid4())}
    result = world[0].post('/api/v1/runs/' + rid + '/retry', json=payload)
    assert result.status_code == 202, result.text
    answer = result.json()['assistant_message']
    assert answer['id'] != rid and answer['content'] == '' and answer['knowledge_references'] == []
    assert answer['user_message_id'] == original['user_message']['id']
    assert answer['retry_of_message_id'] == rid and answer['attempt_no'] == 2
    assert answer['execution_context']['knowledge_base_ids'] == [world[3]]
    assert answer['execution_context']['model'] == 'current-model'
    world[4].chat_model_api_key = ''
    duplicate = world[0].post('/api/v1/runs/' + rid + '/retry', json=payload)
    assert duplicate.status_code == 202 and duplicate.json()['assistant_message']['id'] == answer['id']
    world[4].chat_model_api_key = 'SECRET'
    next_model = FakeModels()
    asyncio.run(execute(world, answer['id'], next_model, search))
    current = world[0].get('/api/v1/runs/' + answer['id']).json()
    assert current['run_state'] == 'succeeded' and '没有' in current['content']
    assert next_model.generated == 0 and not current['knowledge_references']
    assert world[0].get('/api/v1/runs/' + rid).json() == old
    messages = world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items']
    assert len(messages) == 3 and sum(m['role'] == 'user' for m in messages) == 1


def test_retry_rejects_active_success_invalid_scope_and_reused_request(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    sid, original_payload, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    invalid_override = world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4()), 'knowledge_base_ids': [str(uuid4())]})
    assert invalid_override.status_code == 422
    assert world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())}).status_code == 409
    world[0].post('/api/v1/runs/' + rid + '/stop')
    conflict = world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': original_payload['request_id']})
    assert conflict.status_code == 409 and conflict.json()['code'] == 'request_conflict'
    other = create_question(world, sid=sid)[2].json()['assistant_message']['id']
    assert world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())}).json()['code'] == 'session_busy'
    asyncio.run(execute(world, other, FakeModels(), search))
    assert world[0].post('/api/v1/runs/' + other + '/retry', json={'request_id': str(uuid4())}).json()['code'] == 'run_not_retryable'
    preview = world[0].get('/api/v1/knowledge-bases/' + world[3] + '/deletion-preview').json()
    assert world[0].request('DELETE', '/api/v1/knowledge-bases/' + world[3], json={'preview_token': preview['preview_token']}).status_code == 204
    invalid = world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())})
    assert invalid.status_code == 404
    assert len(world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items']) == 4


def test_retry_earlier_question_does_not_include_later_turns(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    sid, _, first = create_question(world, question='第一问')
    asyncio.run(execute(world, first.json()['assistant_message']['id'], FakeModels(), search))
    _, _, second = create_question(world, question='第二问', sid=sid)
    failed_id = second.json()['assistant_message']['id']
    world[0].post('/api/v1/runs/' + failed_id + '/stop')
    _, _, third = create_question(world, question='第三问', sid=sid)
    third_id = third.json()['assistant_message']['id']
    asyncio.run(execute(world, third_id, FakeModels(), search))
    later_before = world[0].get('/api/v1/runs/' + third_id).json()
    result = world[0].post('/api/v1/runs/' + failed_id + '/retry', json={'request_id': str(uuid4())})
    assert result.status_code == 202, result.text
    class Capture(FakeModels):
        history = None
        async def rewrite(self, query, history):
            self.history = history
            return query
    models = Capture()
    asyncio.run(execute(world, result.json()['assistant_message']['id'], models, search))
    assert [q for q, _ in models.history] == ['第一问']
    assert world[0].get('/api/v1/runs/' + third_id).json() == later_before
    _, _, fourth = create_question(world, question='第四问', sid=sid)
    models = Capture()
    asyncio.run(execute(world, fourth.json()['assistant_message']['id'], models, search))
    assert [q for q, _ in models.history] == ['第一问', '第二问', '第三问']


def stream_events(response):
    import json
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


def test_sse_resume_header_wins_and_expired_cursor_is_consistent_snapshot(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    model = FakeModels()
    asyncio.run(execute(world, rid, model, search))
    all_events = stream_events(world[0].get('/api/v1/runs/' + rid + '/events'))
    cursor = all_events[4]['seq']
    resumed = stream_events(world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:0', headers={'Last-Event-ID': f'{rid}:{cursor}'}))
    assert resumed == [event for event in all_events if event['seq'] > cursor]
    assert model.generated == 1
    from sqlalchemy.orm import Session
    from app.modules.qa.models import RunEvent
    with Session(world[2]) as db, db.begin():
        db.execute(RunEvent.__table__.delete().where(RunEvent.run_id == UUID(rid), RunEvent.seq <= cursor + 1))
    snapshot = stream_events(world[0].get('/api/v1/runs/' + rid + '/events'))
    saved = world[0].get('/api/v1/runs/' + rid).json()
    assert len(snapshot) == 1 and snapshot[0]['seq'] == saved['last_seq']
    assert snapshot[0]['data']['message'] == saved
    final_seq = saved['last_seq']
    assert not stream_events(world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:{final_seq}'))


def test_sse_cursor_is_bounded_and_ascii(world, tmp_path):
    ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    world[0].post('/api/v1/runs/' + rid + '/stop')
    for cursor in (rid + ':2147483648', rid + ':²', rid + ':' + '9' * 5000, rid + ':-1', rid + ':' + '9' * 28):
        assert world[0].get('/api/v1/runs/' + rid + '/events', params={'after': cursor}).status_code == 422


def test_event_retention_never_clears_active_runs_and_keeps_terminal_snapshot(world, tmp_path):
    from datetime import timedelta
    from sqlalchemy.orm import Session
    from app.modules.conversations.models import Message
    from app.modules.qa.service import now
    from app.modules.qa.executor import Executor
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    saved = world[0].get('/api/v1/runs/' + rid).json()
    with Session(world[2]) as db, db.begin():
        db.get(Message, UUID(rid)).updated_at = now() - timedelta(hours=25)
    _, _, second = create_question(world)
    active_id = second.json()['assistant_message']['id']
    asyncio.run(Executor(world[0].app.state.session_factory, world[4]).claim())
    events = world[0].get('/api/v1/runs/' + rid + '/events')
    assert 'event: snapshot' in events.text and 'event: answer_delta' not in events.text
    final = world[0].get('/api/v1/runs/' + rid).json()
    assert final['content'] == saved['content'] and final['knowledge_references'] == saved['knowledge_references']
    world[0].post('/api/v1/runs/' + active_id + '/stop')
    assert 'event: run_started' in world[0].get('/api/v1/runs/' + active_id + '/events').text


def test_stream_batches_unicode_and_flushes_while_provider_waits(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    class Tokens(FakeModels):
        async def stream(self, messages):
            for part in ['中文😀'] * 6:
                yield part
            await asyncio.sleep(0.2)
            during = world[0].get('/api/v1/runs/' + rid).json()
            assert during['content'] == '中文😀' * 6
            yield '[1]'
    asyncio.run(execute(world, rid, Tokens(), search))
    response = world[0].get('/api/v1/runs/' + rid + '/events')
    deltas = [e['data']['delta'] for e in stream_events(response) if 'delta' in e['data']]
    assert deltas == ['中文😀' * 6, '[1]']


def test_service_shutdown_marks_interrupted_and_retry_does_not_append_partial(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    class Slow(FakeModels):
        async def stream(self, messages):
            yield '中断前正文'
            await asyncio.sleep(30)
    async def scenario():
        task = asyncio.create_task(execute(world, rid, Slow(), search))
        for _ in range(300):
            if world[0].get('/api/v1/runs/' + rid).json()['content']: break
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(scenario())
    stopped = world[0].get('/api/v1/runs/' + rid).json()
    assert stopped['run_state'] == 'interrupted' and stopped['content'] == '中断前正文'
    assert stopped['error']['code'] == 'service_interrupted'
    retry = world[0].post('/api/v1/runs/' + rid + '/retry', json={'request_id': str(uuid4())})
    model = FakeModels()
    asyncio.run(execute(world, retry.json()['assistant_message']['id'], model, search))
    saved = world[0].get('/api/v1/runs/' + retry.json()['assistant_message']['id']).json()
    assert saved['content'] == model.output and saved['attempt_no'] == 2
    assert world[0].get('/api/v1/runs/' + rid).json() == stopped


def test_stream_large_unicode_output_is_bounded_and_terminal_tail_atomic(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    model = FakeModels(); model.output = '😀' * 1100 + '[1]'
    asyncio.run(execute(world, rid, model, search))
    events = stream_events(world[0].get('/api/v1/runs/' + rid + '/events'))
    deltas = [e['data']['delta'] for e in events if 'delta' in e['data']]
    assert [len(part) for part in deltas] == [512, 512, 79]
    assert ''.join(deltas) == model.output
    assert events[-1]['data']['run_state'] == 'succeeded'
    final = world[0].get('/api/v1/runs/' + rid).json()
    assert final['last_seq'] == events[-1]['seq'] and final['content'] == model.output


def test_message_page_retains_retry_question_and_all_its_attempts_across_boundary(world, tmp_path):
    ready(world, tmp_path)
    sid, _, first = create_question(world, question='很早的原问题')
    old = first.json()['assistant_message']['id']; user_id = first.json()['user_message']['id']
    world[0].post('/api/v1/runs/' + old + '/stop')
    _, _, second = create_question(world, question='后来问题', sid=sid)
    world[0].post('/api/v1/runs/' + second.json()['assistant_message']['id'] + '/stop')
    retry = world[0].post('/api/v1/runs/' + old + '/retry', json={'request_id': str(uuid4())}).json()['assistant_message']
    page = world[0].get(f'/api/v1/sessions/{sid}/messages?limit=1&order=desc').json()
    assert [item['id'] for item in page['items']] == [retry['id']]
    assert {item['id'] for item in page.get('related_items', [])} == {user_id, old}
    assert page['next_cursor']
