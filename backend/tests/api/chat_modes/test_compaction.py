"""Long-session compaction: derived summary, audited, never evidence."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.conversations.models import Message
from app.modules.qa import service
from app.modules.qa.models import ConversationSummary
from support.qa import FakeModels, execute


class SummaryModel(FakeModels):
    def __init__(self, summary='更早对话摘要：用户名叫小王，关注退货期限。', output='收到。'):
        super().__init__()
        self.summary, self.output = summary, output
        self.summary_calls = []

    async def invoke(self, messages, *, max_output_tokens=None):
        self.summary_calls.append(messages)
        return SimpleNamespace(content=self.summary)

    async def rewrite(self, *args):
        raise AssertionError('Plain must not rewrite')


class FailingModel(SummaryModel):
    async def invoke(self, messages, *, max_output_tokens=None):
        self.summary_calls.append(messages)
        raise RuntimeError('provider down')


def seed(world, turns, sid=None, size=0):
    client = world[0]
    sid = sid or client.post('/api/v1/sessions', json={}).json()['id']
    stamp = service.now() - timedelta(minutes=60)
    with Session(world[2]) as db, db.begin():
        for index in range(turns):
            user = Message(id=uuid4(), session_id=UUID(sid), request_id=uuid4(), role='user',
                content=f'历史问题{index}', created_at=stamp + timedelta(minutes=index))
            db.add(user)
            db.flush()
            db.add(Message(session_id=UUID(sid), request_id=user.request_id, role='assistant',
                user_message_id=user.id, content=f'历史答案{index}' + '长' * size, run_state='succeeded',
                created_at=user.created_at + timedelta(seconds=1)))
    return sid


def ask_and_run(world, sid, model, question='我现在该做什么'):
    client = world[0]
    response = client.post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': question, 'knowledge_base_ids': []})
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    client.portal.call(execute, world, rid, model, Mock(side_effect=AssertionError('no retrieval')))
    return client.get('/api/v1/runs/' + rid).json()


def active_rows(world):
    with Session(world[2]) as db:
        return db.scalars(select(ConversationSummary).where(ConversationSummary.status == 'active')).all()


def test_disabled_compaction_keeps_existing_twelve_round_prompt(world):
    world[4].qa_compaction_enabled = False
    sid = seed(world, 20)
    model = SummaryModel()
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    assert model.summary_calls == []
    assert '更早对话压缩摘要' not in str(model.prompts)
    assert active_rows(world) == []


def test_below_trigger_does_not_call_the_model(world):
    sid = seed(world, 14)  # two rounds older than the twelve-round window
    model = SummaryModel()
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    assert model.summary_calls == []
    assert run['diagnostics']['history_compaction']['reason'] == 'below_trigger'


def test_older_rounds_are_summarized_once_and_never_cited(world):
    sid = seed(world, 20)  # eight rounds older than the window
    model = SummaryModel()
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    assert len(model.summary_calls) == 1
    prompt = str(model.prompts)
    assert '【更早对话压缩摘要｜派生文本】' in prompt
    assert '更早对话摘要：用户名叫小王' in prompt
    # The summary is not retrieval evidence and cannot become a citation.
    assert run['source_references'] == [] and run['knowledge_references'] == []
    rows = active_rows(world)
    assert len(rows) == 1 and rows[0].covered_count == 8 and rows[0].generation == 1
    audit = run['turn_context']['coverage']['history_summary']
    assert audit['summary_id'] == str(rows[0].id) and audit['covered_rounds'] == 8
    stream = world[0].get(f"/api/v1/runs/{run['id']}/events").text
    assert 'event: history_compaction' in stream
    assert '"status": "started"' in stream and '"status": "updated"' in stream
    assert '"covered_rounds": 8' in stream


def test_provider_failure_falls_back_without_placeholder(world):
    sid = seed(world, 20)
    model = FailingModel()
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    assert '【更早对话压缩摘要｜派生文本】' not in str(model.prompts)
    assert active_rows(world) == []
    assert run['diagnostics']['history_compaction']['status'] == 'failed'
    assert run['diagnostics']['history_compaction']['reason'] in ('RuntimeError', 'provider down')
    stream = world[0].get(f"/api/v1/runs/{run['id']}/events").text
    assert 'event: history_compaction' in stream
    assert '"status": "started"' in stream and '"status": "failed"' in stream
    assert '"reason": "RuntimeError"' in stream


def test_edited_covered_answer_invalidates_and_rebuilds(world):
    sid = seed(world, 20)
    first = ask_and_run(world, sid, SummaryModel('第一代摘要'))
    assert first['run_state'] == 'succeeded'
    old = active_rows(world)[0]
    covered_user = UUID(old.covered_rounds[0]['user_id'])
    with Session(world[2]) as db, db.begin():
        answer = db.scalar(select(Message).where(Message.user_message_id == covered_user,
            Message.role == 'assistant'))
        answer.content = '历史答案已被改写'
    model = SummaryModel('重建后的摘要')
    second = ask_and_run(world, sid, model)
    assert second['run_state'] == 'succeeded'
    with Session(world[2]) as db:
        rows = db.scalars(select(ConversationSummary).order_by(ConversationSummary.created_at)).all()
        statuses = [row.status for row in rows]
        assert 'invalidated' in statuses
        active = next(row for row in rows if row.status == 'active')
        assert active.summary == '重建后的摘要' and active.generation == 1


def test_generation_cap_rebuilds_from_the_earliest_covered_round(world):
    world[4].qa_compaction_max_generation = 1
    world[4].qa_compaction_trigger_rounds = 1
    sid = seed(world, 20)
    first = ask_and_run(world, sid, SummaryModel('第一代摘要'))
    assert first['run_state'] == 'succeeded'
    second = ask_and_run(world, sid, SummaryModel('重建摘要'))
    assert second['run_state'] == 'succeeded'
    assert second['diagnostics']['history_compaction']['rebuilt'] == 'generation_limit'
    with Session(world[2]) as db:
        rows = db.scalars(select(ConversationSummary).order_by(ConversationSummary.created_at)).all()
        assert any(row.status == 'invalidated' and row.invalidation_reason == 'generation_limit' for row in rows)
        active = [row for row in rows if row.status == 'active']
        assert len(active) == 1 and active[0].generation in (1, 2)


def test_capacity_pressure_compacts_recent_window(world):
    world[4].qa_compaction_capacity_ratio = 0.5
    world[4].qa_compaction_target_ratio = 0.4
    sid = seed(world, 12, size=1500)
    model = SummaryModel('容量触发摘要')
    run = ask_and_run(world, sid, model)
    assert run['run_state'] == 'succeeded'
    audit = run['diagnostics']['history_compaction']
    assert audit['capacity_hit'] is True and audit['calls'] >= 1
    # Pending rounds may exceed one bounded batch, so the run may chunk it.
    assert len(model.summary_calls) == audit['calls']
    rows = active_rows(world)
    assert rows and rows[0].covered_count >= 1
    prompt = str(model.prompts)
    assert '容量触发摘要' in prompt
    # The oldest kept window round was moved into the summary, not sent again.
    assert '历史问题2' not in prompt


def test_explicit_compaction_only_replies_without_answer_model(world):
    sid = seed(world, 10)
    model = SummaryModel('显式压缩摘要')
    run = ask_and_run(world, sid, model, question='帮我压缩一下上下文')
    assert run['run_state'] == 'succeeded'
    assert '已压缩更早的对话' in run['content']
    assert model.generated == 0 and model.summary_calls
    rows = active_rows(world)
    assert rows and rows[0].covered_count == 8


def test_explicit_compaction_mixed_with_a_question_still_answers(world):
    sid = seed(world, 10)
    model = SummaryModel('混合压缩摘要')
    run = ask_and_run(world, sid, model, question='帮我压缩一下上下文，然后告诉我该做什么')
    assert run['run_state'] == 'succeeded'
    assert run['content'] == '收到。' and model.generated == 1
    assert active_rows(world)


def test_compaction_request_without_history_gets_a_clear_reply(world):
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    model = SummaryModel()
    run = ask_and_run(world, sid, model, question='压缩上下文')
    assert run['run_state'] == 'succeeded'
    assert '没有需要压缩' in run['content']
    assert model.generated == 0 and model.summary_calls == []


def test_only_one_active_summary_per_session(world):
    sid = seed(world, 1)
    stamp = service.now()
    with Session(world[2]) as db:
        for index in range(2):
            db.add(ConversationSummary(id=uuid4(), session_id=UUID(sid), status='active', generation=1,
                origin_user_id=uuid4(), origin_answer_id=uuid4(), covered_rounds=[
                    dict(user_id=str(uuid4()), answer_id=str(uuid4()), sha256='0' * 64)],
                covered_hash='0' * 64, covered_count=1, summary=f'摘要{index}',
                prompt_version='conversation_summary_v1', model_name='test',
                estimated_input_bytes=10, created_at=stamp))
        with pytest.raises(IntegrityError):
            db.commit()
