import asyncio
from datetime import UTC, datetime, timedelta
import json
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.capabilities.models import CapabilityEntry
from app.modules.conversations.models import QASession
from app.modules.qa.service import REORDER_QUANTITY_REPLY
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.skill_runtime.models import SkillTask
from skill_runtime.test_demo_hub_mcp import demo_hub
from skill_runtime.test_reorder_review_bindings import ROOT, calc_args, reorder_calls
from support.indexing import Embedding, Store, run, world
from support.qa import FakeModels, confirmed, execute
from support.skill_tasks import TaskModel

DISCLAIMER = '当前能力仅提供终审建议，不执行审批、驳回或生成合同。'
SOP = (ROOT / 'test-data/skill-flows/reorder-review-sop.md').read_bytes().decode('utf-8')


@pytest.fixture
def flow(world, tmp_path, monkeypatch, demo_hub):
    defaults_url = f'/api/v1/knowledge-bases/{world[3]}/processing-defaults'
    defaults = world[0].get(defaults_url).json()
    response = world[0].patch(defaults_url, json=dict(expected_config_version=defaults['config_version'],
        overrides=dict(parent_child_enabled=False, strategy='legacy', chunk_size=2048, chunk_overlap=0)))
    assert response.status_code == 200, response.text
    _, _, step = confirmed(world, tmp_path, SOP)
    store = Store()
    run(world, step, Embedding(), store)
    settings = world[4]
    settings.qa_routing_policy = 'foundation_v1'
    settings.qa_chat_budget_admission = 'bounded'
    settings.qa_compaction_enabled = False
    settings.chat_model_base_url = 'https://chat.test/v1'
    settings.chat_model_name = 'test-chat'
    settings.chat_model_api_key = 'controlled-flow-token'
    settings.qa_executor_enabled = True

    def search(settings, query, vector, ids, limit):
        return [[{'id': row['id'], 'entity': row} for row in store.rows.values()], []]

    calls = []

    async def dispatch(self, server_id, name, args, *, before_dispatch=None):
        assert server_id == 'demo-hub'
        if before_dispatch:
            await before_dispatch()
        calls.append((name, args))
        return getattr(demo_hub, name)(**args), False

    monkeypatch.setattr(McpConnections, 'call', dispatch)
    with Session(world[2]) as db, db.begin():
        skill = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'reorder-final-review'))
        skill_id = str(skill.id)
        for name in skill.manifest['tools']:
            # Scanned MCP tools keep the server-declared title at the manifest top level.
            manifest = {'inputSchema': {'type': 'object'}} | ({'title': '查询翻单'} if name == 'demo-hub.pur_list_reorders' else {})
            db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id=name.split('.', 1)[0],
                access='read', status='registered', manifest=manifest))

    client = world[0]
    sid = client.post('/api/v1/sessions', json={}).json()['id']

    def submit(question, model, *, expected_state='succeeded', **overrides):
        payload = dict(request_id=str(uuid4()), skill_id=skill_id, skill_selection='default',
            question=question, knowledge_base_ids=[world[3]]) | overrides
        return finish(client.post(f'/api/v1/sessions/{sid}/questions', json=payload), model, expected_state=expected_state)

    def finish(response, model, *, expected_state='succeeded'):
        assert response.status_code == 202, response.text
        rid = response.json()['assistant_message']['id']
        asyncio.run(execute(world, rid, model, search), loop_factory=asyncio.SelectorEventLoop)
        message = client.get('/api/v1/runs/' + rid).json()
        assert message['run_state'] == expected_state, message
        return message

    return client, submit, finish, calls


class ReorderModel(TaskModel):
    def __init__(self, patch, rounds, answer='', intent='start'):
        super().__init__(patch, tool_calls=rounds)
        self.patch, self.answer, self.intent = patch, answer, intent

    async def invoke(self, messages, **kwargs):
        data = json.loads(messages[-1].content)
        if data.get('purpose') == 'skill_intent':
            return json.dumps({'intent': self.intent})
        if 'schema' in data:
            return json.dumps(self.patch)
        assert '翻单终审结论、风险、数量与合同行只使用 calc.reorder_review 输出' in messages[0].content
        return self.answer


def batch(*calls):
    return AIMessage(content='', tool_calls=[dict(name=name, args=args, id=str(uuid4()), type='tool_call')
        for name, args in calls])


def run_calls(reorder_id, sku, *, selected=False, no_quote=False):
    calls = [(f'demo_hub__{name}', args) for name, args in reorder_calls(reorder_id, sku)]
    if selected:
        calls = calls[1:]
    if no_quote:
        calls = calls[:-1]
    return batch(*calls, ('kb__search', {'query': '翻单终审 SOP 数量差异阈值和低毛利阈值'}))


def trace(message):
    return message['turn_context']['skill_trace']


def calculation(message):
    step, = [step for step in trace(message)['steps'] if step['kind'] == 'calc']
    assert step['status'] == 'ran', (step['result'], step['source_binding']['issues'])
    assert not step['source_binding']['issues'] and not step['source_binding']['scope_confirmation']
    return step['result']


@pytest.mark.parametrize('reorder_id,sku,word,verdict,days', [
    ('RO-2604', 'SHELF-B5-OAK', '建议通过', 'approve', 28),
    ('RO-2603', 'STOOL-F2-WHT', '建议驳回', 'reject', 25),
])
def test_reorder_review_complete(flow, demo_hub, reorder_id, sku, word, verdict, days):
    _, submit, _, _ = flow
    args = calc_args(demo_hub, reorder_id, sku)
    message = submit(f'评估 {reorder_id} 的翻单', ReorderModel({'reorder_keyword': reorder_id}, [
        run_calls(reorder_id, sku), batch(('calc__reorder_review', args))],
        f'{reorder_id} {word}。[E1][C1] 演示数据。规则见 [K1]。'))
    result = calculation(message)
    assert trace(message)['completion']['outcome'] == 'complete', trace(message)['completion']
    assert message['result_context']['skill_task']['status'] == 'ended'
    assert message['content'].startswith(DISCLAIMER)
    assert result['outputs']['verdict'] == verdict
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    assert result['outputs']['contract_line']['delivery_date'] == (today + timedelta(days=days)).isoformat()
    assert message['knowledge_references'][0]['actual_text'] == SOP


def test_missing_quote_returns_partial_without_calculating(flow):
    _, submit, _, _ = flow
    message = submit('评估 RO-2605 的翻单', ReorderModel({'reorder_keyword': 'RO-2605'}, [
        run_calls('RO-2605', 'DESK-L1-BLK', no_quote=True)], 'RO-2605 未查到工厂报价，无法核算。[E1][E5]'))
    completion = trace(message)['completion']
    assert completion['outcome'] == 'partial'
    assert message['result_context']['skill_task']['status'] == 'ended'
    assert '缺少有效计算结果' in completion['missing_requirements']
    assert not any(step['kind'] == 'calc' for step in trace(message)['steps'])


def select_sofa(flow, demo_hub, *, attempt_historical=False):
    client, submit, finish, _ = flow
    candidates = ['RO-2601', 'RO-2602']

    def selection(identities):
        return batch(('user__request', dict(kind='select', question='请选择待终审翻单', field='reorder_keyword',
            options=[dict(id=identity, label=identity, source_ref='E1') for identity in identities])))

    rounds = [batch(('demo_hub__pur_list_reorders', {'keyword': 'SOFA-M3'}))]
    if attempt_historical:
        rounds.append(selection([*candidates, 'RO-2606']))
    message = submit('评估 SOFA-M3 的翻单', ReorderModel({'reorder_keyword': 'SOFA-M3'}, [*rounds, selection(candidates)]))
    task = message['result_context']['skill_task']
    assert task['status'] == 'waiting'
    assert task['interaction']['kind'] == 'select'
    assert [row['id'] for row in task['interaction']['payload']['options']] == candidates
    assert [row['description'] for row in task['interaction']['payload']['options']] == [
        'SOFA-M3-GRY · 三人位布艺沙发（灰） · 450 件 · Amazon,Wayfair',
        'SOFA-M3-BEI · 三人位布艺沙发（米） · 1200 件 · Amazon']
    assert len(trace(message)['steps']) == 1
    assert [step['label'] for step in message['result_context']['agent_steps']] == ['查询翻单']
    args = calc_args(demo_hub, 'RO-2601', 'SOFA-M3-GRY')
    response = client.post(f"/api/v1/skill-tasks/{task['id']}/respond", json=dict(request_id=str(uuid4()),
        expected_version=task['version'], interaction_id=task['interaction']['id'], action='select', option_id='RO-2601'))
    complete = finish(response, ReorderModel({}, [run_calls('RO-2601', 'SOFA-M3-GRY', selected=True),
        batch(('calc__reorder_review', args))], 'RO-2601 建议通过。[E1][C1]'))
    assert trace(complete)['completion']['outcome'] == 'complete', trace(complete)['completion']
    assert complete['result_context']['skill_task']['id'] == task['id']
    assert complete['result_context']['skill_task']['parameters']['reorder_keyword'] == 'RO-2601'
    assert calculation(complete)['outputs']['decision_quantity'] == 400
    return task['id']


def test_select_pending_reorder_then_resume(flow, demo_hub):
    select_sofa(flow, demo_hub, attempt_historical=True)


@pytest.mark.parametrize('action', ['select', 'confirm'])
def test_waiting_reorder_can_save_partial_result_after_tool_allowance_is_used(flow, world, action):
    client, submit, finish, calls = flow
    interaction = dict(kind=action, question='请确认翻单')
    if action == 'select':
        interaction.update(field='reorder_keyword', options=[dict(id=value, label=value, source_ref='E1')
            for value in ('RO-2601', 'RO-2602')])
    keyword = 'SOFA-M3' if action == 'select' else 'RO-2601'
    initial = submit(f'评估 {keyword} 的翻单', ReorderModel({'reorder_keyword': keyword}, [
        batch(('demo_hub__pur_list_reorders', {'keyword': keyword})),
        batch(('user__request', interaction))]))
    task = initial['result_context']['skill_task']
    assert task['status'] == 'waiting'
    with Session(world[2]) as db, db.begin():
        row = db.get(SkillTask, UUID(task['id']))
        row.runtime = {**row.runtime, 'tool_calls': row.runtime['limits']['tool_calls']}
    model = ReorderModel({}, [batch(('demo_hub__wms_get_stock_turnover', {'sku': 'SOFA-M3-GRY'}))],
        '已有翻单记录。[E1]')
    reply = dict(request_id=str(uuid4()), expected_version=task['version'],
        interaction_id=task['interaction']['id'], action=action)
    if action == 'select':
        reply['option_id'] = 'RO-2601'
    response = client.post(f"/api/v1/skill-tasks/{task['id']}/respond", json=reply)
    result = finish(response, model)
    assert trace(result)['completion']['outcome'] == 'partial'
    assert '本翻单任务的累计额度已用完（工具调用次数）' in result['content']
    assert result['result_context']['skill_task']['parameters']['reorder_keyword'] == 'RO-2601'
    assert model.tool_rounds == 0 and len(calls) == 1


def test_six_completed_evaluations_in_one_session(flow, demo_hub):
    client, submit, _, _ = flow
    reorder_id, sku = 'RO-2604', 'SHELF-B5-OAK'
    ids = []
    for _ in range(6):
        message = submit(f'评估 {reorder_id} 的翻单', ReorderModel({'reorder_keyword': reorder_id}, [
            run_calls(reorder_id, sku), batch(('calc__reorder_review', calc_args(demo_hub, reorder_id, sku)))],
            f'{reorder_id} 建议通过。[E1][C1]'), skill_selection='explicit')
        assert message['run_state'] == 'succeeded'
        assert trace(message)['completion']['outcome'] == 'complete'
        assert calculation(message)['outputs']['verdict'] == 'approve'
        ids.append(message['result_context']['skill_task']['id'])
    assert len(set(ids)) == 6
    listing = client.get(f"/api/v1/sessions/{message['session_id']}/skill-tasks").json()
    assert len(listing['items']) == 5
    assert [task['id'] for task in listing['items']] == ids[1:]
    assert all(task['status'] == 'ended' for task in listing['items'])
    assert listing['active_task'] is None


def test_chat_revision_recalculates_selected_reorder(flow, demo_hub):
    task_id = select_sofa(flow, demo_hub)
    _, submit, _, _ = flow
    args = calc_args(demo_hub, 'RO-2601', 'SOFA-M3-GRY') | {'approved_quantity': 300}
    message = submit('按 300 件通过', ReorderModel({'approved_quantity': 300}, [
        run_calls('RO-2601', 'SOFA-M3-GRY'), batch(('calc__reorder_review', args))],
        'RO-2601 建议通过。终审数量 300 件。[E1][C1]', intent='update'), skill_id=None)
    assert trace(message)['completion']['outcome'] == 'complete', trace(message)['completion']
    task = message['result_context']['skill_task']
    assert task['id'] == task_id
    assert task['status'] == 'ended'
    assert task['parameters'] == {'reorder_keyword': 'RO-2601', 'approved_quantity': 300}
    result = calculation(message)
    assert result['inputs']['reorder_id'] == 'RO-2601'
    assert result['outputs']['decision_quantity'] == 300
    assert result['outputs']['decision_quantity_source'] == 'approved'


def test_reorder_revision_can_recalculate_after_prior_model_rounds(flow, demo_hub, world):
    world[4].skill_max_steps = 8
    task_id = select_sofa(flow, demo_hub, attempt_historical=True)
    _, submit, _, _ = flow
    lookups = run_calls('RO-2601', 'SOFA-M3-GRY').tool_calls
    lookup_rounds = [AIMessage(content='', tool_calls=lookups[i:i + 2]) for i in range(0, len(lookups), 2)]
    args = calc_args(demo_hub, 'RO-2601', 'SOFA-M3-GRY') | {'approved_quantity': 300}
    message = submit('按 300 件通过', ReorderModel({'approved_quantity': 300}, [
        *lookup_rounds, batch(('calc__reorder_review', args))],
        'RO-2601 建议通过。终审数量 300 件。[E1][C1]', intent='update'), skill_id=None)
    assert message['result_context']['skill_task']['id'] == task_id
    assert trace(message)['completion']['outcome'] == 'complete', trace(message)['completion']
    assert calculation(message)['outputs']['decision_quantity'] == 300
    with Session(world[2]) as db:
        runtime = db.get(SkillTask, UUID(task_id)).runtime
        assert len({entry['run_id'] for entry in runtime['model_dispatches']}) == 3
        assert runtime['tool_calls'] > len(lookups)


@pytest.mark.parametrize('reply,matched', [
    ('按 300 件通过', True),
    ('拟通过数量：300 件', True),
    ('拟通过数量 300', True),
    ('终审数量改为 300', True),
    ('300 件', True),
    ('按 300 件评估', True),
    ('按 300 件重新评估', True),
    ('300 件是什么意思', False),
    ('RO-2601 按 300 件通过吗', False),
    ('按 300 件驳回', False),
])
def test_reorder_quantity_reply_requires_the_whole_message(reply, matched):
    assert bool(REORDER_QUANTITY_REPLY.fullmatch(reply)) is matched


@pytest.mark.parametrize('guard', ['newer_answer', 'same_skill', 'different_skill', 'archived'])
def test_quantity_reply_checks_latest_result_skill_and_dock(flow, demo_hub, world, guard):
    task_id = select_sofa(flow, demo_hub)
    client, submit, _, _ = flow
    with Session(world[2]) as db:
        task = db.get(SkillTask, UUID(task_id))
        skill_id, session_id = str(task.skill_id), task.session_id
        other = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
        other_id = str(other.id)
        if guard == 'different_skill':
            for name in other.manifest['tools']:
                db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id=name.split('.', 1)[0],
                    access='read', status='registered', manifest={'inputSchema': {'type': 'object'}}))
            db.commit()
    if guard == 'newer_answer':
        plain = submit('你好', FakeModels(), skill_id=None, skill_selection='explicit', knowledge_base_ids=[])
        assert plain['result_context'].get('skill_task') is None
    if guard == 'archived':
        with Session(world[2]) as db, db.begin():
            task = db.get(SkillTask, UUID(task_id))
            task.dock_hidden_at = datetime.now(UTC)
            assert db.get(QASession, session_id).last_request_state['skill_task_id'] == task_id

    if guard == 'different_skill':
        run = submit('按 300 件通过', TaskModel(patch={'price': 300}),
            skill_selection='explicit', skill_id=other_id)
        selected = run['result_context']['skill_task']
        assert selected['skill_id'] == other_id and selected['id'] != task_id
    else:
        is_revision = guard == 'same_skill'
        model = ReorderModel({'approved_quantity': 300}, [], intent='update' if is_revision else 'start')
        run = submit('拟通过数量：300 件', model, skill_id=skill_id,
            skill_selection='explicit' if is_revision else 'default')
        selected = run['result_context']['skill_task']
        assert (selected['id'] == task_id) is is_revision
        assert selected['parameters']['approved_quantity'] == 300
        if is_revision:
            assert selected['parameters']['reorder_keyword'] == 'RO-2601'
    if guard != 'same_skill':
        assert client.get(f'/api/v1/skill-tasks/{task_id}').json()['parameters'] == {'reorder_keyword': 'RO-2601'}


def test_explicit_plain_consult_does_not_reopen_ended_reorder(flow, demo_hub):
    class PlainModel(FakeModels):
        planned = False

        async def invoke(self, messages, **kwargs):
            message = messages[1]
            payload = json.loads(message['content'] if isinstance(message, dict) else message.content)
            self.planned = 'schema' in payload
            current_ref = next(key for key, source in payload['facts']['source_catalog'].items()
                if source['kind'] == 'current_message')
            reorder_ref = next(key for key, option in payload['facts']['skill_catalog'].items()
                if option['name'] == '翻单终审评估')
            return json.dumps(dict(version=1, tasks=[dict(skill_refs=[reorder_ref],
                task_id='t1', action='recommend', domains=['procurement_supply', 'business_data'],
                target='翻单终审', standalone_question='评估该翻单是否可以按 300 件通过',
                constraints=[], input_refs=[current_ref], depends_on=[],
                conditions=[dict(name='approved_quantity', value=300, raw_text='300', status='explicit',
                    source_refs=[dict(ref_id=current_ref, quote='按 300 件通过')], applies_to=['t1'])],
                evidence=dict(basis='input_bound', allowed_source_refs=[current_ref], coverage='focused',
                    freshness='source_as_of', sections=[], dimensions=[]),
                required_capabilities=['business_connector'], output=dict(format='prose', language='zh-CN', concise=True))]),
                ensure_ascii=False)

    task_id = select_sofa(flow, demo_hub)
    client, submit, _, calls = flow
    before = client.get(f'/api/v1/skill-tasks/{task_id}').json()
    call_count = len(calls)
    model = PlainModel()
    answer = submit('按 300 件通过', model, skill_selection='explicit',
        skill_id=None, knowledge_base_ids=[])
    assert model.planned
    result = answer['result_context']['task_results'][0]
    assert result['outcome'] == 'needs_skill_selection' and result['evidence_keys'] == []
    assert [option['name'] for option in result['skill_options']] == ['翻单终审评估']
    assert result['suggested_question'] == '按 300 件通过'
    assert '可以交给「翻单终审评估」处理' in answer['content'] and '能力尚未交付' not in answer['content']
    assert not answer['execution_context'].get('skill')
    assert not answer['execution_context'].get('skill_pending_turn')
    assert not answer['result_context'].get('skill_task')
    assert client.get(f'/api/v1/skill-tasks/{task_id}').json() == before
    assert len(calls) == call_count


def task_budget_snapshot(world, task_id):
    with Session(world[2]) as db:
        task = db.get(SkillTask, UUID(task_id))
        return task.runtime, task.status, task.version, task.last_run_id, task.result_run_id


@pytest.mark.parametrize(('resource', 'code'), [
    ('model', 'skill_model_budget_exhausted'),
    ('tools', 'tool_budget_exhausted'),
    ('active', 'skill_active_budget_exhausted'),
])
def test_exhausted_reorder_rejects_quantity_reply_and_preserves_task(flow, demo_hub, world, resource, code):
    task_id = select_sofa(flow, demo_hub)
    client, submit, _, _ = flow
    with Session(world[2]) as db, db.begin():
        task = db.get(SkillTask, UUID(task_id))
        session_id, skill_id = str(task.session_id), str(task.skill_id)
        state = dict(task.runtime)
        if resource == 'model':
            state['model_call_limit'] = len(state['model_dispatches'])
        elif resource == 'tools':
            state['limits'] = {**state['limits'], 'tool_calls': state['tool_calls']}
        else:
            state['active_seconds'] = state['limits']['active_seconds']
        task.runtime = state
    before = task_budget_snapshot(world, task_id)
    result_url = f'/api/v1/runs/{before[-1]}'
    result_before = client.get(result_url).json()
    response = client.post(f'/api/v1/sessions/{session_id}/questions', json=dict(
        request_id=str(uuid4()), question='按 300 件通过', skill_selection='default'))
    assert response.status_code == 409, response.text
    assert response.json()['code'] == code
    assert '本翻单任务的累计额度已用完' in response.json()['message']
    assert '请确认已选择「翻单终审评估」，再发送『评估 RO-2601 翻单』重新评估' in response.json()['message']
    assert task_budget_snapshot(world, task_id) == before

    # A fresh original request with the default selector and the selected Skill.
    if resource == 'model':
        settings = world[4]
        settings.skill_max_tool_calls = 24
        settings.skill_max_model_calls = 60
        settings.skill_total_timeout_seconds = 190
        fresh = submit('评估 SOFA-M3 的翻单', ReorderModel({'reorder_keyword': 'SOFA-M3'}, [
            batch(('demo_hub__pur_list_reorders', {'keyword': 'SOFA-M3'}))]), skill_id=skill_id)
        fresh_id = fresh['result_context']['skill_task']['id']
        assert fresh_id != task_id
        fresh_runtime = task_budget_snapshot(world, fresh_id)[0]
        assert fresh_runtime['limits'] == dict(tool_calls=24, model_rounds=settings.skill_max_steps, active_seconds=190)
        assert fresh_runtime['model_call_limit'] == 60
        assert task_budget_snapshot(world, task_id) == before
        assert client.get(result_url).json() == result_before


def test_repeated_same_quantity_revisions_each_retrieve_business_rules(flow, demo_hub, world):
    settings = world[4]
    settings.skill_max_tool_calls = 32
    settings.skill_max_model_calls = 96
    settings.skill_total_timeout_seconds = 300
    task_id = select_sofa(flow, demo_hub)
    _, submit, _, _ = flow
    for quantity in (300, 300, 300, 300):
        args = calc_args(demo_hub, 'RO-2601', 'SOFA-M3-GRY') | {'approved_quantity': quantity}
        model = ReorderModel({'approved_quantity': quantity}, [run_calls('RO-2601', 'SOFA-M3-GRY'),
            batch(('calc__reorder_review', args))], f'RO-2601 建议通过。终审数量 {quantity} 件。[E1][C1]', intent='unclear')
        message = submit(f'按 {quantity} 件通过', model, skill_id=None)
        assert message['result_context']['skill_task']['id'] == task_id
        assert trace(message)['completion']['outcome'] == 'complete', trace(message)['completion']
        assert calculation(message)['outputs']['decision_quantity'] == quantity
        kb_step = next(step for step in trace(message)['steps'] if step['tool'] == 'kb.search')
        assert kb_step['status'] == 'ran'


@pytest.mark.parametrize('prior_success', [False, True])
def test_rule_retrieval_blocks_fourth_consecutive_failure(flow, world, monkeypatch, prior_success):
    from app.modules.capabilities.registry import CapabilityRegistry
    from app.modules.skill_runtime.errors import tool_error

    world[4].skill_max_tool_calls = 32
    _, submit, _, _ = flow
    original = CapabilityRegistry.invoke
    calls = []

    async def invoke(registry, db, **kwargs):
        entry = await db.get(CapabilityEntry, kwargs['entry_id'])
        if entry.name != 'kb.search':
            return await original(registry, db, **kwargs)
        calls.append(entry.name)
        if prior_success and len(calls) == 1:
            return await original(registry, db, **kwargs)
        return dict(status='failed', content={'error': tool_error('tool_failed')},
            result_ref='', result_sha256='', attempt_history=[])

    monkeypatch.setattr(CapabilityRegistry, 'invoke', invoke)
    task_id = None
    for number in range(4 + prior_success):
        question = '评估 RO-2601 的翻单' if number == 0 else '按 300 件通过'
        patch = {'reorder_keyword': 'RO-2601'} if number == 0 else {'approved_quantity': 300}
        model = ReorderModel(patch, [batch(('demo_hub__pur_list_reorders', {'keyword': 'RO-2601'}),
            ('kb__search', {'query': '翻单终审 SOP 数量差异阈值和低毛利阈值'}))], intent='start' if number == 0 else 'update')
        overrides = {'skill_id': None} if number else {}
        message = submit(question, model, **overrides)
        current = message['result_context']['skill_task']['id']
        assert task_id in (None, current)
        task_id = current
        step = next(step for step in trace(message)['steps'] if step['tool'] == 'kb.search')
        if number == 3 + prior_success:
            assert step['result']['error']['code'] == 'tool_budget_exhausted'
            assert '累计额度已用完' not in step['result']['error']['message']
            assert '累计额度已用完' not in message['content']
        elif number or not prior_success:
            assert step['result']['error']['code'] == 'tool_failed'
        else:
            assert step['status'] == 'ran'
    assert len(calls) == 3 + prior_success


def test_reorder_quantity_reply_reports_exhausted_tool_allowance(flow, demo_hub, world):
    task_id = select_sofa(flow, demo_hub)
    _, submit, _, _ = flow
    with Session(world[2]) as db, db.begin():
        task = db.get(SkillTask, UUID(task_id))
        limit = task.runtime['tool_calls'] + 1
        task.runtime = {**task.runtime, 'limits': {**task.runtime['limits'], 'tool_calls': limit}}
    args = calc_args(demo_hub, 'RO-2601', 'SOFA-M3-GRY') | {'approved_quantity': 300}
    model = ReorderModel({'approved_quantity': 300}, [run_calls('RO-2601', 'SOFA-M3-GRY'),
        batch(('calc__reorder_review', args))], '翻单记录已查到。[E1]', intent='update')
    run = submit('按 300 件通过', model, skill_id=None)
    assert trace(run)['completion']['outcome'] == 'partial'
    assert '本翻单任务的累计额度已用完' in run['content']
    assert '请确认已选择「翻单终审评估」' in run['content'] and '历史结果保留' in run['content']
    assert task_budget_snapshot(world, task_id)[0]['tool_calls'] == limit
    assert model.tool_rounds == 1


@pytest.mark.parametrize('cumulative', [True, False])
def test_reorder_revision_distinguishes_task_time_from_run_timeout(flow, demo_hub, world, monkeypatch, cumulative):
    import time
    from types import SimpleNamespace
    from app.modules.skill_runtime import graph, operations

    task_id = select_sofa(flow, demo_hub)
    _, submit, _, _ = flow
    clock = SimpleNamespace(offset=0)
    monkeypatch.setattr(graph, 'time', SimpleNamespace(monotonic=lambda: time.monotonic() + clock.offset))
    invoke = operations.invoke

    async def use_remaining_time(runtime, tool, args, **kwargs):
        result = await invoke(runtime, tool, args, **kwargs)
        if cumulative:
            clock.offset = runtime.limits['active_seconds'] - runtime.active_base + 1
        return result

    monkeypatch.setattr(operations, 'invoke', use_remaining_time)

    class Model(ReorderModel):
        async def invoke_tools(self, messages, tools, **kwargs):
            if self.tool_rounds:
                # The individual call times out with task time still available.
                raise TimeoutError
            return await super().invoke_tools(messages, tools, **kwargs)

    model = Model({'approved_quantity': 300}, [batch(('demo_hub__pur_list_reorders', {'keyword': 'RO-2601'}))],
        intent='update')
    run = submit('按 300 件通过', model, skill_id=None, expected_state='succeeded' if cumulative else 'failed')
    if cumulative:
        assert trace(run)['completion']['outcome'] == 'partial'
        assert '本翻单任务的累计额度已用完（运行时长）' in run['content']
        assert '请确认已选择「翻单终审评估」' in run['content'] and '历史结果保留' in run['content']
        assert model.tool_rounds == 1
    else:
        assert run['error']['code'] == 'answer_timeout'
        assert '累计额度已用完' not in run['error']['message']


def test_connection_failure_reports_gap_without_business_numbers(flow, monkeypatch):
    _, submit, _, _ = flow

    async def unavailable(*args, **kwargs):
        raise ConnectionError('controlled offline service')

    monkeypatch.setattr(McpConnections, 'call', unavailable)
    message = submit('评估 RO-2604 的翻单', ReorderModel({'reorder_keyword': 'RO-2604'}, [
        batch(('demo_hub__pur_list_reorders', {'keyword': 'RO-2604'}))]))
    context = message['result_context']
    result = context['task_results'][0]
    assert result['outcome'] == 'capability_gap'
    assert result['error']['code'] == 'connector_unavailable'
    assert context['external_sources'] == []
    assert trace(message)['completion']['outcome'] == 'blocked'
    assert '连接' in message['content']
    assert all(value not in message['content'] for value in ('RO-2604', '58400', '365.00', '160 件'))
