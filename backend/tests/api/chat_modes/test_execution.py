"""Q1 API + real local persistence, all model/retrieval providers controlled."""
import asyncio
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.api.v1.qa.schemas import QuestionCreate
from app.core.errors import ApiError
from app.modules.conversations.models import Message, QASession
from app.modules.qa import retrieval, service
from app.modules.qa.executor import Execution, Executor, LostLease
from app.modules.qa.models import QARequest, RunEvent
from support.qa import FakeModels, ready, execute


class PlainModel(FakeModels):
    def __init__(self, output='你好，小王。'):
        super().__init__()
        self.output = output

    async def rewrite(self, *args):
        raise AssertionError('Plain must not rewrite for retrieval')

    async def embed(self, *args):
        raise AssertionError('Plain must not embed')

    async def rerank(self, *args):
        raise AssertionError('Plain must not rerank')


def ask(world, sid=None, ids=None, request_id=None, **kwargs):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    payload = dict(request_id=request_id or str(uuid4()), question='我叫小王，请打招呼',
                   knowledge_base_ids=ids or [], **kwargs)
    response = client.post(f'/api/v1/sessions/{sid}/questions', json=payload)
    return sid, payload, response


def guard_retrieval(monkeypatch):
    spies = []
    for name in ('search', 'qualify', 'expand', 'freeze', 'VectorStore'):
        spy = Mock(side_effect=AssertionError(f'Plain called {name}'))
        monkeypatch.setattr(retrieval, name, spy)
        spies.append(spy)
    return spies


def test_plain_skips_entire_retrieval_chain_and_keeps_recent_history(world, monkeypatch):
    spies = guard_retrieval(monkeypatch)
    sql = []
    event.listen(world[0].app.state.session_factory.kw['bind'].sync_engine, 'before_cursor_execute', lambda conn, cursor, statement, parameters, context, many: sql.append(statement))
    sid, payload, response = ask(world)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    model = PlainModel()
    world[0].portal.call(execute, world, rid, model, retrieval.search)
    first = world[0].get('/api/v1/runs/' + rid).json()
    assert first['run_state'] == 'succeeded', first
    assert first['content'] == model.output and first['knowledge_references'] == []
    assert first['execution_context']['mode'] == 'plain'
    assert first['execution_context']['version'] == 2
    assert first['execution_context']['attachment_ids'] == []
    assert model.generated == 1
    # Retrieval-only configuration may change while a plain run is queued.
    _, _, response = ask(world, sid)
    world[4].milvus_uri = 'http://never-used.test'
    world[4].embedding_model_name = 'unrelated'
    world[4].rerank_model_name = 'unrelated'
    second_model = PlainModel('我记得你是小王。')
    world[0].portal.call(execute, world, response.json()['assistant_message']['id'], second_model, retrieval.search)
    assert model.output in str(second_model.prompts)
    assert payload['question'] in str(second_model.prompts)
    assert '未检索任何知识库' in str(second_model.prompts)
    for spy in spies:
        spy.assert_not_called()
    assert not any('FROM knowledge_bases' in text for text in sql)
    stream = world[0].get(f'/api/v1/runs/{rid}/events')
    assert 'event: run_finished' in stream.text and 'event: references' in stream.text
    for stage in ('prepare_query', 'retrieve', 'fuse_and_check', 'rerank'):
        assert f'"stage": "{stage}"' not in stream.text


def test_mode_switch_keeps_old_sources_out_of_current_references(world, tmp_path, monkeypatch):
    _, chunk, _, search = ready(world, tmp_path)
    sid, _, response = ask(world, ids=[world[3]])
    old_id = response.json()['assistant_message']['id']
    world[0].portal.call(execute, world, old_id, FakeModels(), search)
    previous = world[0].get('/api/v1/runs/' + old_id).json()
    assert previous['knowledge_references'][0]['actual_text'] == chunk['content']
    stream = world[0].get(f'/api/v1/runs/{old_id}/events').text
    assert 'event: activity' in stream and '已召回' in stream
    with monkeypatch.context() as scoped:
        spies = guard_retrieval(scoped)
        _, _, response = ask(world, sid)
        rid = response.json()['assistant_message']['id']
        model = PlainModel('根据此前交流，你在询问退货。')
        world[0].portal.call(execute, world, rid, model, retrieval.search)
        message = world[0].get('/api/v1/runs/' + rid).json()
        assert message['run_state'] == 'succeeded' and message['knowledge_references'] == []
        assert previous['content'] in str(model.prompts)
        for spy in spies:
            spy.assert_not_called()
    assert world[0].get('/api/v1/runs/' + old_id).json() == previous
    # Switching back to an empty selected KB must not use historical business claims.
    _, _, response = ask(world, sid, [world[3]])
    model = FakeModels()
    rid = response.json()['assistant_message']['id']
    world[0].portal.call(execute, world, rid, model, lambda *args: [[], []])
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded' and model.generated == 0
    assert '没有可用于回答' in message['content'] and message['knowledge_references'] == []


def test_scope_freezes_and_duplicate_conflict_checks_precede_configuration(world):
    sid, payload, response = ask(world)
    rid = response.json()['assistant_message']['id']
    with Session(world[2]) as db, db.begin():
        db.get(QASession, UUID(sid)).last_request_state = {'knowledge_base_ids': [world[3]]}
    world[4].chat_model_api_key = ''
    repeated = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert repeated.status_code == 202 and repeated.json()['assistant_message']['id'] == rid
    assert repeated.json()['assistant_message']['execution_context']['knowledge_base_ids'] == []
    for change in ({'knowledge_base_ids': [world[3]]}, {'question': '不同问题'}, {'attachment_ids': [str(uuid4())]}):
        result = world[0].post(f'/api/v1/sessions/{sid}/questions', json={**payload, **change})
        assert result.status_code == 409 and result.json()['code'] == 'request_conflict'
    # Exercise the service seam even while coordinator owns the router guard.
    async def changed_files():
        async with world[0].app.state.session_factory() as db:
            with pytest.raises(ApiError) as error:
                await service.question(db, UUID(sid), QuestionCreate(**{**payload, 'attachment_ids': [str(uuid4())]}), world[4])
            assert error.value.status_code == 409 and error.value.code == 'request_conflict'
    world[0].portal.call(changed_files)


@pytest.mark.parametrize('ids', [[], ['selected']])
def test_attachment_modes_reject_explicitly_without_messages(world, ids):
    _, _, response = ask(world, ids=[world[3]] if ids else [], attachment_ids=[str(uuid4())])
    assert response.status_code == 503 and response.json()['code'] == 'attachments_not_ready'
    with Session(world[2]) as db:
        assert list(db.scalars(select(Message))) == []
        assert list(db.scalars(select(QARequest))) == []


def test_stop_retry_replay_and_snapshot_resume_preserve_original_question(world, monkeypatch):
    guard_retrieval(monkeypatch)
    client = world[0]
    sid, payload, response = ask(world)
    old = response.json()['assistant_message']
    stopped = client.post(f'/api/v1/runs/{old["id"]}/stop').json()
    assert stopped['run_state'] == 'cancelled'
    assert client.post(f'/api/v1/runs/{old["id"]}/stop').json()['last_seq'] == stopped['last_seq']
    with Session(world[2]) as db, db.begin():
        db.get(QASession, UUID(sid)).last_request_state = {'knowledge_base_ids': [world[3]]}
    retry_request = {'request_id': str(uuid4())}
    retried = client.post(f'/api/v1/runs/{old["id"]}/retry', json=retry_request)
    assert retried.status_code == 202, retried.text
    new = retried.json()['assistant_message']
    assert new['user_message_id'] == old['user_message_id']
    assert new['retry_of_message_id'] == old['id'] and new['attempt_no'] == 2
    assert new['execution_context'] == old['execution_context']
    replay = client.post(f'/api/v1/runs/{old["id"]}/retry', json=retry_request)
    assert replay.json()['assistant_message']['id'] == new['id']
    client.portal.call(execute, world, new['id'], PlainModel(), retrieval.search)
    message = client.get('/api/v1/runs/' + new['id']).json()
    assert message['run_state'] == 'succeeded', message
    assert 'event: snapshot' in client.get(f'/api/v1/runs/{new["id"]}/events?after={new["id"]}:999').text
    with Session(world[2]) as db:
        rows = db.scalars(select(RunEvent).where(RunEvent.run_id == UUID(new['id'])).order_by(RunEvent.seq)).all()
        assert [row.seq for row in rows] == list(range(1, message['last_seq'] + 1))
        assert rows[-1].event_type == 'run_finished'
        assert len(db.scalars(select(Message).where(Message.role == 'user')).all()) == 1
    assert client.get('/api/v1/runs/' + old['id']).json()['run_state'] == 'cancelled'


def test_plain_lease_heartbeat_and_stop_fence_late_generation(world):
    client = world[0]
    _, _, response = ask(world)
    rid = UUID(response.json()['assistant_message']['id'])
    async def check():
        executor = Executor(client.app.state.session_factory, world[4])
        _, epoch = await executor.claim()
        execution = Execution(executor.factory, world[4], rid, executor.owner, epoch, models=PlainModel())
        world[4].qa_heartbeat_seconds = 0.1
        async with executor.factory() as db, db.begin():
            message = await db.get(Message, rid)
            original_lease = message.lease_until
        task = asyncio.create_task(execution.heartbeat())
        try:
            await asyncio.sleep(0.22)
            async with executor.factory() as db:
                assert (await db.get(Message, rid)).lease_until > original_lease
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        async with executor.factory() as db:
            await service.stop_run(db, rid)
        with pytest.raises(LostLease):
            await execution.write('answer_delta', {'delta': 'late answer forbidden'})
        assert await executor.claim() is None
    client.portal.call(check)
    message = client.get('/api/v1/runs/' + str(rid)).json()
    assert message['run_state'] == 'cancelled' and message['content'] == ''


def test_old_v1_context_replays_executes_and_retries_without_rewriting(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    sid, payload, response = ask(world, ids=[world[3]])
    rid = response.json()['assistant_message']['id']
    with Session(world[2]) as db, db.begin():
        for mid in (response.json()['user_message']['id'], rid):
            message = db.get(Message, UUID(mid))
            original = {**message.execution_context, 'version': 1}
            original.pop('attachment_ids')
            message.execution_context = original
    assert world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id'] == rid
    model = FakeModels()
    world[0].portal.call(execute, world, rid, model, search)
    previous = world[0].get('/api/v1/runs/' + rid).json()
    assert previous['run_state'] == 'succeeded' and previous['execution_context'] == original
    with Session(world[2]) as db, db.begin():
        db.get(Message, UUID(rid)).run_state = 'failed'
    retry = world[0].post(f'/api/v1/runs/{rid}/retry', json={'request_id': str(uuid4())})
    assert retry.status_code == 202
    assert retry.json()['assistant_message']['execution_context'] == original
    world[0].portal.call(execute, world, retry.json()['assistant_message']['id'], FakeModels(), search)
    assert world[0].get('/api/v1/runs/' + retry.json()['assistant_message']['id']).json()['run_state'] == 'succeeded'


def test_plain_bracketed_numbers_are_text_without_current_sources(world, monkeypatch):
    guard_retrieval(monkeypatch)
    _, _, response = ask(world)
    rid = response.json()['assistant_message']['id']
    world[0].portal.call(execute, world, rid, PlainModel('年份[2026]，数组[1]，这里只是普通文本。'), retrieval.search)
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded' and '[2026]' in message['content']
    assert message['knowledge_references'] == []


def test_plain_stop_during_model_stream_preserves_partial_answer_and_heartbeat(world):
    client = world[0]
    world[4].qa_heartbeat_seconds = 0.1
    _, _, response = ask(world)
    rid = UUID(response.json()['assistant_message']['id'])
    captured = []

    class WaitingModel(PlainModel):
        async def stream(self, messages):
            captured.append(messages)
            yield '已生成的部分回答。'
            await asyncio.sleep(0.3)
            async with client.app.state.session_factory() as db:
                await service.stop_run(db, rid)
            yield '这个迟到内容不能保存。'

    model = WaitingModel()
    client.portal.call(execute, world, str(rid), model, Mock(side_effect=AssertionError('No retrieval')))
    message = client.get('/api/v1/runs/' + str(rid)).json()
    assert captured and message['run_state'] == 'cancelled'
    assert message['content'] == '已生成的部分回答。'
    assert message['error']['code'] == 'user_cancelled'
    with Session(world[2]) as db:
        rows = db.scalars(select(RunEvent).where(RunEvent.run_id == rid).order_by(RunEvent.seq)).all()
        terminal = [row for row in rows if row.event_type == 'run_finished']
        assert len(terminal) == 1 and terminal[0].data['run_state'] == 'cancelled'
        assert rows[-1].event_type == 'run_finished'


@pytest.mark.parametrize('output,code', [('', 'empty_answer')])
def test_plain_failed_run_has_no_current_evidence_and_can_retry(world, output, code):
    client = world[0]
    _, _, response = ask(world)
    old = response.json()['assistant_message']
    client.portal.call(execute, world, old['id'], PlainModel(output), Mock(side_effect=AssertionError('No retrieval')))
    failed = client.get('/api/v1/runs/' + old['id']).json()
    assert failed['run_state'] == 'failed' and failed['error']['code'] == code
    assert failed['knowledge_references'] == []
    retry = client.post(f'/api/v1/runs/{old["id"]}/retry', json={'request_id': str(uuid4())})
    assert retry.status_code == 202
    new = retry.json()['assistant_message']
    assert new['execution_context'] == old['execution_context']
    client.portal.call(execute, world, new['id'], PlainModel('重试成功'), Mock(side_effect=AssertionError('No retrieval')))
    assert client.get('/api/v1/runs/' + new['id']).json()['run_state'] == 'succeeded'


def test_plain_history_uses_only_recent_twelve_successful_turns(world):
    client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    stamp = service.now() - timedelta(minutes=30)
    with Session(world[2]) as db, db.begin():
        # 15 succeeded turns 0..14 plus one failed (turn 8): the loader should
        # keep the most recent 12 succeeded turns and drop both the oldest
        # succeeded turns and the failed answer.
        for i in range(15):
            user = Message(id=uuid4(), session_id=UUID(sid), request_id=uuid4(), role='user',
                           content=f'历史问题{i}', created_at=stamp + timedelta(minutes=i))
            db.add(user)
            db.flush()
            db.add(Message(session_id=UUID(sid), request_id=user.request_id, role='assistant',
                user_message_id=user.id, content=f'历史答案{i}', run_state='failed' if i == 8 else 'succeeded',
                created_at=user.created_at + timedelta(seconds=1)))
    _, _, response = ask(world, sid)
    rid = response.json()['assistant_message']['id']
    model = PlainModel('收到。')
    client.portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('No retrieval')))
    prompt = str(model.prompts)
    for i in (2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14):
        assert f"content='历史问题{i}'" in prompt and f"content='历史答案{i}'" in prompt
    for i in (0, 1, 8):
        assert f"content='历史问题{i}'" not in prompt and f"content='历史答案{i}'" not in prompt
    assert client.get('/api/v1/runs/' + rid).json()['run_state'] == 'succeeded'
