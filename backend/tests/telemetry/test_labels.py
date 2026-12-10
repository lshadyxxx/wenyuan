"""Trace binding and purpose labels on real QA and Skill runs with controlled models.

``support.telemetry.Traced`` routes each fixture model through the production
span capture, so the spans below come from the same path as ``Models``.
"""
import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.models.chat import Models
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityEntry
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.skill_runtime.models import SkillTask
from app.modules.telemetry.context import TraceScope, UNLABELED, bind_trace, span_purpose
from app.modules.telemetry.models import TraceSpan
from qa_routing.planning_fixtures import concept
from support.indexing import world  # noqa: F401
from support.qa import FakeModels, create_question, execute, ready
from support.qa_models import bound_review, execute_planned
from support.skill_tasks import TaskModel, setup as skill_setup
from support.telemetry import Traced


def spans(world, trace_id=None):
    with Session(world[2]) as db:
        query = select(TraceSpan).order_by(TraceSpan.started_at)
        if trace_id is not None:
            query = query.where(TraceSpan.trace_id == UUID(str(trace_id)))
        return db.scalars(query).all()


def admin_id(world):
    with Session(world[2]) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


class PlannedReview(FakeModels):
    """Invalid first plan (repair), one review, semantic verify, streamed answer."""

    def __init__(self, question):
        super().__init__()
        self.question, self.plans = question, 0

    async def invoke(self, messages, **kwargs):
        # The repair attempt appends a system note after the user payload.
        data = json.loads(next(m['content'] for m in messages if m['role'] == 'user'))
        if 'input' in data:
            return bound_review(messages)
        self.plans += 1
        if self.plans == 1:
            return 'not a plan'
        proposal = concept()
        proposal['tasks'][0].update(standalone_question=self.question, target=self.question, constraints=[])
        return json.dumps(proposal)

    async def verify(self, messages, **kwargs):
        data = json.loads(messages[-1]['content'])
        return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'],
            tasks=[dict(task_id=task['task_id'], verdicts=[dict(index=claim['index'], verdict='entailed',
                reason='fixture') for claim in task['claims']]) for task in data['tasks']]))


def test_foundation_qa_run_labels_every_call_and_binds_run_and_account(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = '退货规则是什么？'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']
    run_async(execute_planned(world, rid, Traced(PlannedReview(question)), search))
    run = world[0].get('/api/v1/runs/' + rid).json()
    assert run['run_state'] == 'succeeded', run
    rows = spans(world, rid)
    purposes = [row.purpose for row in rows]
    assert {'plan', 'repair', 'review', 'verify', 'answer'} <= set(purposes), purposes
    assert UNLABELED not in purposes
    assert {(row.trace_id, row.account_id, row.task_id, row.background) for row in rows} == {
        (UUID(rid), admin_id(world), None, False)}
    assert [row.method for row in rows if row.purpose == 'answer'] == ['stream']
    assert all(row.dispatch_id is None for row in rows)


class DeferredStream:
    """A caller-side wrapper whose stream is an async generator, as in qa_routing/run_baseline.py.

    It calls the inner ``stream`` only on the first iteration, after the executor's label block.
    """

    def __init__(self, inner):
        object.__setattr__(self, 'inner', inner)

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __setattr__(self, name, value):
        setattr(self.inner, name, value)

    async def stream(self, messages, **kwargs):
        async for part in self.inner.stream(messages, **kwargs):
            yield part


def test_answer_label_survives_a_wrapper_that_starts_the_stream_late(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    question = '退货规则是什么？'
    _, _, response = create_question(world, question=question)
    rid = response.json()['assistant_message']['id']
    run_async(execute_planned(world, rid, DeferredStream(Traced(PlannedReview(question))), search))
    assert world[0].get('/api/v1/runs/' + rid).json()['run_state'] == 'succeeded'
    rows = spans(world, rid)
    assert [(row.purpose, row.method) for row in rows if row.method == 'stream'] == [('answer', 'stream')]
    assert UNLABELED not in [row.purpose for row in rows]


def test_legacy_qa_rewrite_and_answer_are_labelled(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_compaction_enabled = False

    class Rewriting(FakeModels):
        rewrite = None  # Use the production rewrite_query instead of the fixture shortcut.

        async def invoke(self, messages, **kwargs):
            return AIMessage(content='退货需要什么条件？')

    sid, _, first = create_question(world)
    run_async(execute(world, first.json()['assistant_message']['id'], Traced(Rewriting()), search))
    _, _, second = create_question(world, question='那它呢？', sid=sid)
    rid = second.json()['assistant_message']['id']
    run_async(execute(world, rid, Traced(Rewriting()), search))
    purposes = [row.purpose for row in spans(world, rid)]
    assert purposes == ['rewrite', 'answer'], purposes


class SkillModel(FakeModels):
    """Intent, inputs, two tool rounds and a final composition."""

    def __init__(self):
        super().__init__()
        self.tool_rounds = 0

    async def invoke(self, messages, **kwargs):
        data = json.loads(messages[-1].content)
        if data.get('purpose') == 'skill_intent':
            return '{"intent":"start"}'
        if 'schema' in data:
            return '{"sku":"LAMP-001","site":"demomart-us","price":19.99}'
        return 'LAMP-001 演示数据已整理。'

    async def invoke_tools(self, messages, tools, **kwargs):
        self.tool_rounds += 1
        if self.tool_rounds == 1:
            return AIMessage(content='', tool_calls=[dict(name='demo_erp__get_product',
                args={'sku': 'LAMP-001'}, id='p1', type='tool_call')])
        return AIMessage(content='Collected.')


def test_skill_run_labels_phases_task_and_dispatch_ids(world, tmp_path, monkeypatch):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_compaction_enabled = False
    with Session(world[2]) as db, db.begin():
        skill = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
        skill_id = str(skill.id)
        for name in skill.manifest['tools']:
            db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id='demo-erp',
                access='read', status='registered', manifest={'inputSchema': {'type': 'object'}}))

    async def call(self, server_id, name, args, **kwargs):
        return {'records': [{'record_id': 'LAMP-001', 'record_type': 'product', 'sku': 'LAMP-001'}],
            'data_label': 'demo', 'as_of': '2026-11-11T00:00:00+08:00'}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='核算 LAMP-001，19.99 美元美国站', knowledge_base_ids=[], skill_id=skill_id))
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    run_async(execute(world, rid, Traced(SkillModel()), search))
    run = world[0].get('/api/v1/runs/' + rid).json()
    assert run['run_state'] == 'succeeded', run['error']
    rows = [row for row in spans(world, rid) if row.kind == 'chat']
    purposes = [row.purpose for row in rows]
    assert {'skill_intent', 'skill_inputs', 'skill_act', 'skill_compose'} <= set(purposes), purposes
    assert UNLABELED not in purposes
    with Session(world[2]) as db:
        task = db.scalar(select(SkillTask).where(SkillTask.session_id == UUID(sid)))
        ledger = {row['id'] for row in task.runtime['model_dispatches']}
        message_ledger = {row['id'] for row in db.get(__import__('app.modules.conversations.models',
            fromlist=['Message']).Message, UUID(rid)).execution_context.get('model_dispatches', [])}
    skill_rows = [row for row in rows if row.purpose != 'skill_intent']
    assert all(row.task_id == task.id for row in skill_rows)
    assert {row.dispatch_id for row in skill_rows} <= ledger and all(row.dispatch_id for row in skill_rows)
    # Intent dispatches are reserved on the run before the task exists.
    assert {row.dispatch_id for row in rows if row.purpose == 'skill_intent'} <= message_ledger | ledger
    assert {row.account_id for row in rows} == {admin_id(world)}


def test_skill_consult_is_labelled(world, tmp_path):
    sid, payload, search, _ = skill_setup(world, tmp_path)
    payload['question'] = '这个技能怎么用？'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    run_async(execute(world, rid, Traced(TaskModel()), search))
    purposes = [row.purpose for row in spans(world, rid)]
    assert 'skill_consult' in purposes and UNLABELED not in purposes, purposes


class Sink:
    def __init__(self):
        self.spans = []

    async def write(self, span):
        self.spans.append(span)


class Replies(FakeModels):
    def __init__(self, reply):
        super().__init__()
        self.reply = reply

    async def invoke(self, messages, **kwargs):
        return self.reply


def bound(sink, coroutine):
    async def scenario():
        with bind_trace(TraceScope(trace_id=uuid4(), account_id=uuid4(), sink=sink)):
            return await coroutine()
    return run_async(scenario())


def test_retrieval_agent_prompts_map_to_retrieval_purposes():
    from app.core.config import Settings
    from app.modules.retrieval_agent import prompts
    from app.modules.retrieval_agent.graph import RetrievalNodes
    sink = Sink()
    model = Traced(Replies('{}'))
    model.settings = Settings(_env_file=None)
    request = SimpleNamespace(standalone_question=None, question='问题', deadline=__import__('time').monotonic() + 30)
    nodes = RetrievalNodes(request, SimpleNamespace(settings=model.settings, models=model))

    async def calls():
        with span_purpose('skill_act', 'dispatch-1'):
            for system in (prompts.ANALYZE, prompts.HYDE, prompts.REFINE, prompts.JUDGE):
                await nodes.model(system, {})
    bound(sink, calls)
    assert [(span['purpose'], span['dispatch_id']) for span in sink.spans] == [
        ('retrieval_analyze', 'dispatch-1'), ('retrieval_hyde', 'dispatch-1'),
        ('retrieval_refine', 'dispatch-1'), ('retrieval_judge', 'dispatch-1')]


def test_skill_relation_is_labelled():
    from app.core.config import Settings
    from app.modules.skill_runtime.routing import relation
    sink = Sink()
    model = Traced(Replies('{"relation":"continue"}'))
    model.settings = Settings(_env_file=None)
    execution = SimpleNamespace(models=model, settings=model.settings,
        run_deadline=__import__('time').monotonic() + 30)

    async def call():
        return await relation(execution, {'question': '继续'}, {}, [])
    assert bound(sink, call)['relation'] == 'continue'
    assert [span['purpose'] for span in sink.spans] == ['skill_relation']


@pytest.mark.parametrize('phase,purpose', [('inputs', 'skill_inputs'), ('act', 'skill_act'),
    ('compose', 'skill_compose'), ('repair', 'skill_repair'), ('skill_intent', 'skill_intent'),
    ('skill_consult', 'skill_consult')])
def test_budgeted_phase_maps_to_purpose(phase, purpose):
    from app.modules.skill_runtime.model_budget import BudgetedModels
    from app.modules.telemetry.context import current_label
    budgeted = BudgetedModels.__new__(BudgetedModels)
    budgeted.phase = phase
    with budgeted.label('dispatch-9'):
        assert current_label() == (purpose, 'dispatch-9')
    with span_purpose('retrieval_hyde'), budgeted.label('dispatch-9'):
        assert current_label() == ('retrieval_hyde', 'dispatch-9')


def configure(world):
    settings = world[4]
    settings.chat_model_base_url = 'https://chat.test/v1'
    settings.chat_model_name = 'test-chat'
    settings.chat_model_api_key = 'test-only'
    settings.qa_executor_enabled = True


def test_compaction_is_labelled(world):
    from datetime import timedelta
    from unittest.mock import Mock
    from app.modules.conversations.models import Message
    from app.modules.qa import service

    class Summary(FakeModels):
        rewrite = None

        async def invoke(self, messages, **kwargs):
            return SimpleNamespace(content='更早对话摘要：用户关注退货期限。')

    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    stamp = service.now() - timedelta(minutes=60)
    with Session(world[2]) as db, db.begin():
        for index in range(20):  # eight rounds older than the twelve-round window
            user = Message(id=uuid4(), session_id=UUID(sid), request_id=uuid4(), role='user',
                content=f'历史问题{index}', created_at=stamp + timedelta(minutes=index))
            db.add(user)
            db.flush()
            db.add(Message(session_id=UUID(sid), request_id=user.request_id, role='assistant',
                user_message_id=user.id, content=f'历史答案{index}', run_state='succeeded',
                created_at=user.created_at + timedelta(seconds=1)))
    configure(world)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': '我现在该做什么', 'knowledge_base_ids': []})
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    run_async(execute(world, rid, Traced(Summary()), Mock(side_effect=AssertionError('no retrieval'))))
    assert [row.purpose for row in spans(world, rid)] == ['compaction', 'answer']


def test_memory_extraction_span_carries_the_triggering_run(world, monkeypatch):
    from app.modules.memory import capture_runtime
    from app.modules.memory.jobs import process_memory_job
    from app.modules.memory.models import MemoryJob

    configure(world)
    current = world[0].get('/api/v1/memory/settings').json()
    assert world[0].patch('/api/v1/memory/settings', json={'enabled': True,
        'expected_generation': current['consent_generation']}).status_code == 200
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json={
        'request_id': str(uuid4()), 'question': '请记住：我的姓名是林舟', 'knowledge_base_ids': []})
    assert response.status_code == 202, response.text
    rid = UUID(response.json()['assistant_message']['id'])
    with Session(world[2]) as db:
        job = db.scalar(select(MemoryJob).where(MemoryJob.kind == 'capture'))
        assert job.trace_id == rid
        job_id, owner = job.id, job.owner_id

    class SyncChat:
        max_tokens = 256

        def invoke(self, messages, **options):
            return AIMessage(content='{}', response_metadata=dict(token_usage=dict(
                prompt_tokens=40, completion_tokens=5, total_tokens=45)))

    def extract(settings, *, models, **kwargs):
        models.invoke_sync([{'role': 'user', 'content': 'x'}])
        raise RuntimeError('stop after the traced call')
    monkeypatch.setattr(Models, '_private_chat', lambda self: SyncChat())
    monkeypatch.setattr(capture_runtime, 'extract_operations', extract)
    process_memory_job(world[4], job_id)
    [row] = [row for row in spans(world) if row.purpose == 'memory_extract']
    assert (row.trace_id, row.account_id, row.background, row.method, row.input_tokens) == (
        rid, owner, True, 'invoke_sync', 40)
