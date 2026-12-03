"""Persistent QA public contract with isolated DB and fake model/vector providers."""
from support.qa import FakeModels, ready, create_question, execute
import asyncio
from datetime import timedelta
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkRevision
from app.modules.indexing.models import ChunkIndex
from app.modules.conversations.models import Message
from app.modules.qa.models import RunEvent
from app.modules.qa.executor import Execution, Executor, LostLease
from app.modules.qa.retrieval import budget, fuse, joint_budget
from app.modules.qa.service import now
from support.indexing import world, confirmed, run, Embedding, Store, state


def test_grounded_stream_and_history_persist(world, tmp_path):
    doc, chunk, store, search = ready(world, tmp_path)
    sid, payload, response = create_question(world)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']; models = FakeModels()
    asyncio.run(execute(world, rid, models, search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded', message
    refs = message['knowledge_references']
    assert refs[0]['actual_text'] == chunk['content']
    assert refs[0]['revision_id'] == chunk['revision_id']
    assert models.generated == 1 and chunk['content'] in str(models.prompts)
    stream = world[0].get(f'/api/v1/runs/{rid}/events')
    assert stream.status_code == 200
    assert 'event: answer_delta' in stream.text and 'event: run_finished' in stream.text
    assert stream.text.index('event: references') < stream.text.index('event: answer_delta')
    assert 'SECRET' not in stream.text
    replay = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert replay.json()['assistant_message']['id'] == rid
    assert models.generated == 1
    assert world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items'][-1]['content'] == models.output
    with Session(world[2]) as db:
        events = db.scalars(select(RunEvent).where(RunEvent.run_id == UUID(rid)).order_by(RunEvent.seq)).all()
        assert [e.seq for e in events] == list(range(1, message['last_seq'] + 1))
        assert events[-1].data['run_state'] == 'succeeded'


def test_request_id_conflict_busy_and_missing_config(world, tmp_path):
    ready(world, tmp_path)
    sid, payload, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    assert create_question(world, sid=sid)[2].json()['code'] == 'session_busy'
    changed = {**payload, 'question': '不同问题'}
    assert world[0].post(f'/api/v1/sessions/{sid}/questions', json=changed).json()['code'] == 'request_conflict'
    world[4].chat_model_api_key = ''
    # Lost HTTP response may be retried even after configuration becomes unavailable.
    assert world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id'] == rid
    assert create_question(world)[2].status_code == 503


@pytest.mark.parametrize('change', ['disabled', 'tampered_text', 'other_scope', 'no_hits'])
def test_no_eligible_evidence_is_success_without_chat_generation(world, tmp_path, change):
    _, chunk, store, search = ready(world, tmp_path)
    if change == 'disabled':
        world[0].patch('/api/v1/chunks/' + chunk['id'] + '/enabled', json={'enabled': False, 'expected_toggle_version': 1})
    if change == 'tampered_text':
        next(iter(store.rows.values()))['text'] = 'untrusted vector body'
    if change == 'other_scope':
        other = world[0].post('/api/v1/knowledge-bases', json={'name': '其他知识库'}).json()['id']
    if change == 'no_hits':
        store.rows.clear()
    _, _, response = create_question(world, kb=other if change == 'other_scope' else None)
    rid = response.json()['assistant_message']['id']; models = FakeModels()
    asyncio.run(execute(world, rid, models, search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded' and not message['knowledge_references']
    assert '没有' in message['content'] and models.generated == 0


def test_freeze_rechecks_disable_then_keeps_immutable_history(world, tmp_path, monkeypatch):
    _, chunk, store, search = ready(world, tmp_path)
    original = Execution.build_context
    async def disable(self, state):
        result = await original(self, state)
        async with self.factory() as db, db.begin():
            row = await db.get(Chunk, UUID(chunk['id'])); row.enabled = False
        return result
    monkeypatch.setattr(Execution, 'build_context', disable)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    assert not world[0].get('/api/v1/runs/' + rid).json()['knowledge_references']


def test_changes_after_freeze_affect_next_question_not_saved_evidence(world, tmp_path):
    _, chunk, store, search = ready(world, tmp_path)
    class ChangeDuringAnswer(FakeModels):
        async def stream(self, messages):
            with Session(world[2]) as db, db.begin():
                row = db.get(Chunk, UUID(chunk['id'])); row.enabled = False
            async for part in super().stream(messages): yield part
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, ChangeDuringAnswer(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded'
    assert message['knowledge_references'][0]['actual_text'] == chunk['content']


@pytest.mark.parametrize('output,code', [('没有引用', 'missing_citations'), ('不存在的证据[99]', 'invalid_citations'), ('', 'empty_answer')])
def test_bad_citations_and_empty_answer_fail_truthfully(world, tmp_path, output, code):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    model = FakeModels(); model.output = output
    asyncio.run(execute(world, rid, model, search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'failed' and message['error']['code'] == code, message


def test_retrieval_error_and_config_drift_not_no_evidence(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    model = FakeModels(); model.fail = True
    asyncio.run(execute(world, rid, model, search))
    assert world[0].get('/api/v1/runs/' + rid).json()['error']['code'] == 'retrieval_unavailable'
    _, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    world[4].chat_model_name = 'changed'
    asyncio.run(execute(world, rid, FakeModels(), search))
    message = world[0].get('/api/v1/runs/' + rid).json()
    assert message['error']['code'] == 'qa_configuration_changed' and 'SECRET' not in str(message)


def test_lease_expiry_fences_late_writer_and_does_not_regenerate(world, tmp_path):
    ready(world, tmp_path)
    _, _, response = create_question(world); rid = UUID(response.json()['assistant_message']['id'])
    factory = world[0].app.state.session_factory
    async def check():
        first = Executor(factory, world[4]); _, epoch = await first.claim()
        with Session(world[2]) as db, db.begin():
            message = db.get(Message, rid); message.lease_until = now() - timedelta(seconds=1)
        assert await Executor(factory, world[4]).claim() is None
        late = Execution(factory, world[4], rid, first.owner, epoch, models=FakeModels())
        with pytest.raises(LostLease): await late.write('answer_delta', {'delta': 'late'})
    asyncio.run(check())
    message = world[0].get('/api/v1/runs/' + str(rid)).json()
    assert message['run_state'] == 'interrupted' and not message['content']


def test_message_pagination_and_event_cursor_validation(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    sid, _, response = create_question(world); rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    page = world[0].get(f'/api/v1/sessions/{sid}/messages?limit=1').json()
    assert page['next_cursor'] and len(page['items']) == 1
    second = world[0].get(f'/api/v1/sessions/{sid}/messages', params={'cursor': page['next_cursor']}).json()
    assert second['items'][0]['id'] == rid and second['next_cursor'] is None
    assert world[0].get(f'/api/v1/sessions/{sid}/messages?cursor=invalid').status_code == 422
    assert world[0].get(f'/api/v1/runs/{rid}/events', headers={'Last-Event-ID': str(uuid4()) + ':1'}).status_code == 422
    snapshot = world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:999')
    assert 'event: snapshot' in snapshot.text and 'succeeded' in snapshot.text
    with Session(world[2]) as db, db.begin():
        db.execute(RunEvent.__table__.delete().where(RunEvent.run_id == UUID(rid)))
    assert 'event: snapshot' in world[0].get(f'/api/v1/runs/{rid}/events').text


def test_question_validation_and_workspace_isolation(world, tmp_path):
    ready(world, tmp_path)
    assert create_question(world, question='   ')[2].status_code == 422
    sid, payload, _ = create_question(world)
    assert world[0].post(f'/api/v1/sessions/{sid}/questions', json={**payload, 'request_id':str(uuid4()), 'knowledge_base_ids': [world[3], str(uuid4())]}).status_code == 404
    from app.modules.conversations.models import QASession
    with Session(world[2]) as db, db.begin():
        db.get(QASession, UUID(sid)).workspace_id = uuid4()
    assert world[0].get(f'/api/v1/sessions/{sid}').status_code == 404


def test_rrf_and_whole_body_budget(world):
    assert fuse([[{'id': 'a'}, {'id': 'a'}, {'id': 'b'}], [{'id': 'b'}]])[0]['id'] == 'b'
    records = [dict(id='1', text='大' * 4000, chunk_id='1', parent_id=None), dict(id='2', text='小正文', chunk_id='2', parent_id=None)]
    chosen, history, skipped = budget(records, [], '问题', world[4])
    assert [r['id'] for r in chosen] == ['2'] and skipped == 1


def test_joint_budget_preserves_upstream_rerank_order(world):
    references = [
        dict(index_id='rerank-first', actual_text='这是核心业务定义。', filename='definition.md',
             knowledge_base_name='运营规则', document_name='definition.md'),
        dict(index_id='lexical-first', actual_text='ACOS ACOS ACOS 的广告成本占比。', filename='acos.md',
             knowledge_base_name='运营规则', document_name='acos.md'),
    ]
    chosen, _, skipped = joint_budget(references, [], 'ACOS', world[4], mode='knowledge_base')
    assert [item['index_id'] for item in chosen] == ['rerank-first', 'lexical-first']
    assert skipped == []


def test_parent_expansion_uses_only_eligible_children_and_keeps_hit_anchor(world, tmp_path):
    from app.modules.qa import retrieval
    from support.review import check, confirmation
    doc, first, step = confirmed(world, tmp_path, '配送规则：订单满一百美元免运费，退货需要保留原包装及购买凭证。' * 100)
    store = Store(); run(world, step, Embedding(), store)
    page = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks?limit=100').json()
    siblings = [row for row in page['items'] if row['parent_id'] == first['parent_id']]
    assert first['parent_id'] and len(siblings) >= 4
    for row in siblings[1:3]:
        response = world[0].post('/api/v1/chunks/' + row['id'] + '/confirm', json=confirmation(check(world, row), True))
        assert response.status_code == 200, response.text
        with Session(world[2]) as db:
            step = db.scalar(select(ChunkIndex.step_id).where(ChunkIndex.chunk_id == UUID(row['id'])))
        run(world, step, Embedding(), store)
    disabled = siblings[2]
    assert world[0].patch('/api/v1/chunks/' + disabled['id'] + '/enabled', json={'enabled': False, 'expected_toggle_version': 1}).status_code == 200
    with Session(world[2]) as db, db.begin():
        parent = db.get(Chunk, UUID(first['parent_id']))
        db.get(ChunkRevision, parent.draft_revision_id).content = '父正文不能直接提供给回答模型。'
        anchor = db.scalar(select(ChunkIndex).where(ChunkIndex.chunk_id == UUID(siblings[1]['id'])))
        hit = next(row for row in store.rows.values() if row['id'] == str(anchor.id))
    async def verify():
        async with world[0].app.state.session_factory() as db:
            records = await retrieval.qualify(db, [{'id': hit['id'], 'entity': hit, 'rrf': 1}], [world[3]], world[4])
            expanded = await retrieval.expand(db, records, [world[3]], world[4])
            assert expanded[0]['chunk_id'] == siblings[1]['id']
            assert {row['chunk_id'] for row in expanded} == {first['id'], siblings[1]['id']}
            refs = retrieval.group_references(await retrieval.freeze(db, expanded, [world[3]], world[4]), expanded)
            assert len(refs) == 1 and len(refs[0]['segments']) == 2
            assert refs[0]['actual_text'] == '\n\n'.join(row['content'] for row in siblings[:2])
            assert '父正文不能' not in refs[0]['actual_text']
    asyncio.run(verify())
