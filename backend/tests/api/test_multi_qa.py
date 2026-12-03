"""Multi-KB scope, joint ranking, history and bounded public pagination."""
from support import scenarios_multi_qa as scenarios
from support.multi_qa import ask
from datetime import UTC, datetime
from uuid import UUID
from sqlalchemy.orm import Session
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.qa.executor import Execution
from support.qa import world, ready, execute, FakeModels


def test_joint_scope_ranking_provenance_and_switch_keeps_history(world, tmp_path):
    scenarios.joint_scope_ranking_provenance_and_switch_keeps_history(world, tmp_path)


def test_scope_is_set_for_idempotence_and_rejects_every_invalid_member(world, tmp_path):
    scenarios.scope_is_set_for_idempotence_and_rejects_every_invalid_member(world, tmp_path)


def test_scope_is_revalidated_if_one_selected_kb_disappears_before_freeze(world, tmp_path, monkeypatch):
    _, _, _, search = ready(world, tmp_path); client = world[0]
    b = client.post('/api/v1/knowledge-bases', json={'name': '待删除库'}).json()['id']
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    response = ask(world, sid, [world[3], b]); rid = response.json()['assistant_message']['id']
    original = Execution.build_context
    async def remove(self, state):
        result = await original(self, state)
        with Session(world[2]) as db, db.begin(): db.get(KnowledgeBase, UUID(b)).deleted_at = datetime.now(UTC)
        return result
    monkeypatch.setattr(Execution, 'build_context', remove)
    model = FakeModels(); world[0].portal.call(execute, world, rid, model, search)
    message = client.get('/api/v1/runs/' + rid).json()
    assert message['error']['code'] == 'knowledge_base_unavailable' and model.generated == 0


def test_joint_ranking_does_not_force_a_result_per_kb(world, tmp_path):
    _, _, store, _ = ready(world, tmp_path); client = world[0]
    b = client.post('/api/v1/knowledge-bases', json={'name': '没有匹配内容的库'}).json()['id']
    sid = client.post('/api/v1/sessions', json={}).json()['id']
    calls = []
    def search(settings, query, vector, ids, limit):
        calls.append((ids, limit)); return [[{'id': row['id'], 'entity': row} for row in store.rows.values()], []]
    result = ask(world, sid, [world[3], b]); rid = result.json()['assistant_message']['id']
    world[0].portal.call(execute, world, rid, FakeModels(), search)
    message = client.get('/api/v1/runs/' + rid).json()
    assert message['run_state'] == 'succeeded' and len(message['knowledge_references']) == 1
    assert message['knowledge_references'][0]['knowledge_base_id'] == world[3]
    assert len(calls) == 1 and calls[0][1] == 300


def test_session_and_message_keyset_pagination_and_workspace_filter(world, tmp_path):
    scenarios.session_and_message_keyset_pagination_and_workspace_filter(world, tmp_path)


def test_history_recent_twelve_successes_is_not_current_evidence(world, tmp_path):
    scenarios.history_recent_twelve_successes_is_not_current_evidence(world, tmp_path)


def test_candidate_pool_scales_with_selected_scope_and_caps_at_500(world, tmp_path):
    _, _, _, search = ready(world, tmp_path); client = world[0]
    ids = [world[3]] + [client.post('/api/v1/knowledge-bases', json={'name': '资料库' + str(i)}).json()['id'] for i in range(3)]
    calls = []
    def tracked(settings, query, vector, selected, limit):
        calls.append((selected, limit)); return search(settings, query, vector, selected, limit)
    for count, expected in ((3, 450), (4, 500)):
        sid = client.post('/api/v1/sessions', json={}).json()['id']
        result = ask(world, sid, ids[:count]); rid = result.json()['assistant_message']['id']
        world[0].portal.call(execute, world, rid, FakeModels(), tracked)
        assert calls[-1] == (sorted(ids[:count]), expected)
        assert client.get('/api/v1/runs/' + rid).json()['run_state'] == 'succeeded'
