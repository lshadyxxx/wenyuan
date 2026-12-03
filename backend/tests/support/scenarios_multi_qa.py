from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from sqlalchemy.orm import Session
from app.modules.conversations.models import Message, QASession
from app.modules.knowledge_bases.models import KnowledgeBase
from support.qa import world, ready, execute, FakeModels
from support.multi_qa import indexed, ask


def joint_scope_ranking_provenance_and_switch_keeps_history(world, tmp_path):
    _, first, store, _ = ready(world, tmp_path)
    client = world[0]
    b = client.post('/api/v1/knowledge-bases', json={'name': '2026退货规则'}).json()['id']
    c = client.post('/api/v1/knowledge-bases', json={'name': '禁止跨入的知识库'}).json()['id']
    second, second_store = indexed(world, tmp_path, b, '2026年新订单退货期限为十四天；旧订单仍以旧条款为准。')
    store.rows.update(second_store.rows)
    sid = client.post('/api/v1/sessions', json={}).json()['id']; calls = []
    def search(settings, query, vector, ids, limit):
        calls.append((ids, limit))
        return [[{'id': row['id'], 'entity': row} for row in store.rows.values()], []]
    model = FakeModels(); model.output = '旧资料为七天，新订单条款为十四天，应核对适用日期。[1][2]'
    response = ask(world, sid, [b, world[3], b]); assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    world[0].portal.call(execute, world, rid, model, search)
    message = client.get('/api/v1/runs/' + rid).json(); refs = message['knowledge_references']
    assert message['run_state'] == 'succeeded', message
    assert {ref['knowledge_base_id'] for ref in refs} == {world[3], b}
    assert calls == [(sorted([world[3], b]), 300)]
    assert '2026退货规则' in str(model.prompts) and '资料冲突时指出来源' in str(model.prompts)
    assert {r['revision_id'] for r in refs} == {first['revision_id'], second['revision_id']}
    previous = message
    response = ask(world, sid, [c]); rid = response.json()['assistant_message']['id']
    no_evidence = FakeModels(); world[0].portal.call(execute, world, rid, no_evidence, search)
    assert no_evidence.generated == 0
    assert client.get('/api/v1/runs/' + rid).json()['knowledge_references'] == []
    assert client.get('/api/v1/runs/' + previous['id']).json() == previous
    rows = client.get('/api/v1/sessions/' + sid + '/messages').json()['items']
    assert rows[0]['execution_context']['knowledge_base_ids'] == sorted([world[3], b])
    assert rows[-1]['execution_context']['knowledge_base_ids'] == [c]


def scope_is_set_for_idempotence_and_rejects_every_invalid_member(world, tmp_path):
    ready(world, tmp_path); client = world[0]
    b = client.post('/api/v1/knowledge-bases', json={'name': '第二个库'}).json()['id']
    sid = client.post('/api/v1/sessions', json={}).json()['id']; request = str(uuid4())
    response = ask(world, sid, [world[3], b, world[3]], request=request)
    assert response.status_code == 202
    replay = ask(world, sid, [b, world[3]], request=request)
    assert replay.status_code == 202
    for role in ('user_message', 'assistant_message'):
        assert replay.json()[role]['id'] == response.json()[role]['id']
        assert replay.json()[role]['execution_context'] == response.json()[role]['execution_context']
    assert ask(world, sid, [b], request=request).json()['code'] == 'request_conflict'
    plain_sid = client.post('/api/v1/sessions', json={}).json()['id']
    plain = ask(world, plain_sid, [])
    assert plain.status_code == 202, plain.text
    assert plain.json()['assistant_message']['execution_context']['mode'] == 'plain'
    assert plain.json()['assistant_message']['execution_context']['knowledge_base_ids'] == []
    for ids in ([world[3], str(uuid4())], [world[3], b]):
        other = client.post('/api/v1/sessions', json={}).json()['id']
        if b in ids:
            with Session(world[2]) as db, db.begin(): db.get(KnowledgeBase, UUID(b)).workspace_id = uuid4()
        result = ask(world, other, ids)
        assert result.status_code in (404, 422)
        assert client.get('/api/v1/sessions/' + other + '/messages').json()['items'] == []
    assert ask(world, sid, [str(uuid4())] * 101).status_code == 422


def session_and_message_keyset_pagination_and_workspace_filter(world, tmp_path):
    ready(world, tmp_path); client = world[0]
    stamp = datetime(2026, 10, 25, tzinfo=UTC)
    principal = UUID(client.get('/api/v1/auth/me').json()['account']['id'])
    with Session(world[2]) as db, db.begin():
        for i in range(105): db.add(QASession(id=UUID(int=i + 1), principal_id=principal, title='历史' + str(i), created_at=stamp, updated_at=stamp))
        db.add(QASession(title='其它空间不可见', principal_id=principal, workspace_id=uuid4()))
        db.add(QASession(title='已删除不可见', principal_id=principal, deleted_at=stamp))
    seen, cursor = [], None
    while True:
        page = client.get('/api/v1/sessions', params={'limit': 30, **({'cursor': cursor} if cursor else {})}).json()
        seen.extend(row['id'] for row in page['items']); cursor = page['next_cursor']
        if not cursor: break
    assert len(seen) == len(set(seen)) == 105
    assert client.get('/api/v1/sessions?cursor=invalid').status_code == 422
    assert client.get('/api/v1/sessions?limit=101').status_code == 422
    sid = seen[0]
    with Session(world[2]) as db, db.begin():
        for i in range(105): db.add(Message(id=UUID(int=i + 1), session_id=UUID(sid), request_id=uuid4(), role='user', content=str(i), created_at=stamp))
    page = client.get('/api/v1/sessions/' + sid + '/messages?order=desc&limit=50').json()
    assert [row['content'] for row in page['items']] == [str(i) for i in range(55, 105)]
    previous = client.get('/api/v1/sessions/' + sid + '/messages', params={'order': 'desc', 'limit':50, 'cursor':page['next_cursor']}).json()
    assert [row['content'] for row in previous['items']] == [str(i) for i in range(5,55)]
    last = client.get('/api/v1/sessions/' + sid + '/messages', params={'order': 'desc', 'cursor':previous['next_cursor']}).json()
    assert len(last['items']) == 5 and last['next_cursor'] is None
    assert client.get('/api/v1/sessions/' + sid + '/messages?order=wrong').status_code == 422
    assert client.get('/api/v1/sessions/' + sid + '/messages?cursor=invalid').status_code == 422


def history_recent_twelve_successes_is_not_current_evidence(world, tmp_path):
    _, _, _, search = ready(world, tmp_path); client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    other_kb = client.post('/api/v1/knowledge-bases', json={'name': '旧范围'}).json()['id']
    stamp = datetime.now(UTC) - timedelta(hours=1)
    with Session(world[2]) as db, db.begin():
        for i, status in enumerate(['succeeded'] * 8 + ['failed', 'cancelled', 'interrupted']):
            user = Message(id=uuid4(), session_id=UUID(sid), request_id=uuid4(), role='user', content='历史问题' + str(i),
                           created_at=stamp + timedelta(seconds=i * 2))
            db.add(user); db.flush()
            db.add(Message(session_id=UUID(sid), request_id=user.request_id, role='assistant', user_message_id=user.id,
                           content='历史回答' + str(i) + '[99]', run_state=status, created_at=stamp + timedelta(seconds=i * 2 + 1),
                           execution_context={'knowledge_base_ids': [other_kb]}, knowledge_references=[{'ref_no': 99, 'actual_text': '旧范围秘密证据'}]))
    class HistoryModels(FakeModels):
        async def rewrite(self, query, history):
            self.history = history
            return query
    result = ask(world, sid, [world[3]]); rid = result.json()['assistant_message']['id']
    model = HistoryModels(); world[0].portal.call(execute, world, rid, model, search)
    # Only succeeded turns count toward the loaded window; here all 8 succeeded
    # turns (0..7) enter the 12-turn window, the 3 non-succeeded answers do not.
    assert model.history == [('历史问题' + str(i), '历史回答' + str(i) + '[99]') for i in range(0, 8)]
    assert '旧范围秘密证据' not in str(model.prompts)
    assert '[99]' not in model.prompts[0][-1].content
    result = client.get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded'
    assert {ref['knowledge_base_id'] for ref in result['knowledge_references']} == {world[3]}
