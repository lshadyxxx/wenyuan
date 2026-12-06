import asyncio
from uuid import uuid4
from support.indexing import world
from support.qa import execute
from support.skill_tasks import setup, TaskModel


def test_missing_parameters_survive_reload_as_a_versioned_task(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    run = world[0].get('/api/v1/runs/'+rid).json()
    assert run['result_context'].get('skill_task'), run['result_context']
    task_id = run['result_context']['skill_task']['id']
    task = world[0].get('/api/v1/skill-tasks/'+task_id).json()
    assert task['status'] == 'waiting'
    assert task['parameters'] == {'sku':'LAMP-001', 'site':'demomart-us'}
    assert task['interaction']['kind'] == 'inputs'
    assert 'price' in task['interaction']['payload']['fields']
    reloaded = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert reloaded['active_task']['id'] == task_id


def test_disabled_skill_blocks_new_and_waiting_turns_without_consuming_form(world, tmp_path):
    client = world[0]
    sid, payload, search, _ = setup(world, tmp_path)
    url = f'/api/v1/sessions/{sid}/questions'
    rid = client.post(url, json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    task = client.get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    switch = f"/api/v1/capabilities/{task['skill_id']}/enabled"
    assert client.put(switch, json={'enabled': False}).status_code == 200
    denied = client.post(url, json={**payload, 'request_id': str(uuid4())})
    assert denied.status_code == 409 and denied.json()['code'] == 'skill_disabled'
    reply = dict(request_id=str(uuid4()), expected_version=task['version'],
        interaction_id=task['interaction']['id'], action='submit', values={'price': 19.99})
    reply_url = f"/api/v1/skill-tasks/{task['id']}/respond"
    denied = client.post(reply_url, json=reply)
    assert denied.status_code == 409 and denied.json()['code'] == 'skill_disabled'
    current = client.get(f"/api/v1/skill-tasks/{task['id']}").json()
    assert current['interaction']['id'] == reply['interaction_id']
    assert client.put(switch, json={'enabled': True}).status_code == 200
    assert client.post(reply_url, json=reply).status_code == 202


def test_parameter_reply_merges_once_and_rejects_stale_task_version(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    reply = dict(request_id=str(uuid4()), expected_version=task['version'],
        interaction_id=task['interaction']['id'], action='submit', values={'price':19.99})
    url = '/api/v1/skill-tasks/'+task['id']+'/respond'
    first = world[0].post(url, json=reply)
    assert first.status_code == 202, first.text
    duplicate = world[0].post(url, json=reply)
    assert duplicate.status_code == 202, duplicate.text
    assert first.json()['assistant_message']['id'] == duplicate.json()['assistant_message']['id']
    assert first.json()['assistant_message']['execution_context']['knowledge_base_ids'] == []
    new_rid = first.json()['assistant_message']['id']
    asyncio.run(execute(world, new_rid, TaskModel({'price':19.99}), search), loop_factory=asyncio.SelectorEventLoop)
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters'] == {'sku':'LAMP-001', 'site':'demomart-us', 'price':19.99}
    assert updated['field_sources']['sku']['source_run_id'] == rid
    assert updated['field_sources']['price']['source_run_id'] == new_rid
    stale = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='改为 24.99', skill_turn=dict(
            task_id=task['id'], expected_version=task['version'], action='continue')))
    assert stale.status_code == 409, stale.text


def test_skill_can_require_confirmation_before_any_business_tools(world, tmp_path):
    from pathlib import Path
    import shutil
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.modules.capabilities.models import CapabilityEntry
    from app.modules.skill_runtime.loader import load_package
    sid, payload, search, ids = setup(world, tmp_path)
    package_dir = tmp_path/'new-product-profit'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/new-product-profit', package_dir)
    with (package_dir/'wenyuan.yaml').open('a', encoding='utf-8') as config:
        config.write('\ninteraction:\n  confirm_inputs: [price]\n')
    package = load_package(package_dir)
    with Session(world[2]) as db, db.begin():
        skill = db.scalar(select(CapabilityEntry).where(CapabilityEntry.name == 'new-product-profit'))
        skill.origin_path, skill.manifest, skill.content_sha256 = str(package_dir), package['manifest'], package['content_sha256']
    payload['question'] += '，售价19.99'
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    model = TaskModel({'sku':'LAMP-001', 'site':'demomart-us', 'price':19.99})
    asyncio.run(execute(world, rid, model, search), loop_factory=asyncio.SelectorEventLoop)
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    assert task['interaction']['kind'] == 'confirm', task
    assert model.tool_rounds == 0
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=dict(
        request_id=str(uuid4()), expected_version=task['version'],
        interaction_id=task['interaction']['id'], action='confirm'))
    assert response.status_code == 202, response.text
    model = TaskModel({'price':500})
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search), loop_factory=asyncio.SelectorEventLoop)
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters']['price'] == 19.99
    assert updated['interaction'] is None
    assert model.tool_rounds == 1


def test_default_skill_followup_can_exit_to_ordinary_qa(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search), loop_factory=asyncio.SelectorEventLoop)
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='换个话题，帮我打招呼', skill_id=payload['skill_id'],
        skill_selection='default', skill_turn=dict(task_id=task['id'], expected_version=task['version'])))
    assert response.status_code == 202, response.text
    model = TaskModel(relation='exit')
    # Ordinary planner receives its usual contract after leaving the Skill.
    original = model.invoke
    async def invoke(messages, **kwargs):
        import json
        content = messages[-1].content if hasattr(messages[-1], 'content') else messages[-1]['content']
        data = json.loads(content)
        if 'facts' in data:
            from qa_routing.planning_fixtures import EXAMPLES
            return json.dumps(EXAMPLES[0]['plan'])
        return await original(messages, **kwargs)
    model.invoke = invoke
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search), loop_factory=asyncio.SelectorEventLoop)
    assert model.tool_rounds == 0
    assert world[0].get('/api/v1/skill-tasks/'+task['id']).json()['status'] == 'waiting'
    assert world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']['id'] == task['id']


def test_tool_choice_survives_execution_restart_and_only_accepts_offered_option(world, tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from app.modules.skill_runtime.mcp_client import McpConnections
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] += '，售价19.99'
    async def call(*args, **kwargs):
        return {'records':[{'record_id':'LAMP-001','sku':'LAMP-001'}], 'data_label':'demo'}, False
    monkeypatch.setattr(McpConnections, 'call', call)
    model = TaskModel({'sku':'LAMP-001','site':'demomart-us','price':19.99}, tool_calls=[
        AIMessage(content='', tool_calls=[dict(name='demo_erp__get_product', args={'sku':'LAMP-001'}, id='p1')]),
        AIMessage(content='', tool_calls=[dict(name='user__request', args=dict(kind='select',
            question='请选择商品记录', options=[dict(id='LAMP-001', label='LAMP-001', source_ref='E1')]), id='u1')])])
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, model, search), loop_factory=asyncio.SelectorEventLoop)
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    assert task['interaction']['kind'] == 'select', task
    reply = dict(request_id=str(uuid4()), expected_version=task['version'],
        interaction_id=task['interaction']['id'], action='select', option_id='forged')
    url = '/api/v1/skill-tasks/'+task['id']+'/respond'
    assert world[0].post(url, json=reply).status_code == 422
    reply['option_id'] = 'LAMP-001'
    response = world[0].post(url, json=reply)
    assert response.status_code == 202, response.text
    model = TaskModel()
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search), loop_factory=asyncio.SelectorEventLoop)
    assert model.tool_rounds == 1
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters']['price'] == 19.99
    assert updated['interaction'] is None


def test_chat_correction_inherits_parameters_and_supersedes_pending_form(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='售价改为 24.99', skill_selection='default',
        skill_id=payload['skill_id'], skill_turn=dict(task_id=task['id'], expected_version=task['version'])))
    assert response.status_code == 202, response.text
    asyncio.run(execute(world, response.json()['assistant_message']['id'], TaskModel({'price':24.99}), search))
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters'] == {'sku':'LAMP-001', 'site':'demomart-us', 'price':24.99}
    assert updated['interaction'] is None


def test_unsupported_model_parameters_never_become_task_state(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel({'sku':'LAMP-001', 'site':'demomart-us', 'price':999}), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    assert 'price' not in task['parameters']
    assert task['interaction']['kind'] == 'inputs'


def test_object_change_invalidates_dependent_price_and_null_clears_a_field(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] += '，售价19.99，目标毛利率20%'
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(dict(sku='LAMP-001', site='demomart-us', price=19.99, target_margin=.2)), search))
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert listing['active_task'] is None
    task = listing['items'][0]
    assert task['status'] == 'ended'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='换成 PILLOW-002，清空 target_margin',
        skill_turn=dict(task_id=task['id'], expected_version=task['version'], action='continue')))
    assert response.status_code == 202, response.text
    asyncio.run(execute(world, response.json()['assistant_message']['id'], TaskModel({'sku':'PILLOW-002', 'target_margin':None}), search))
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters'] == {'sku':'PILLOW-002', 'site':'demomart-us'}
    assert updated['field_sources']['price']['status'] == 'cleared'
    assert updated['interaction']['payload']['fields'] == ['price']


def test_cancel_ends_waiting_task_without_model_calls(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=dict(
        request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'], action='cancel'))
    assert response.status_code == 202, response.text
    model = TaskModel()
    async def forbidden(*args, **kwargs):
        raise AssertionError('cancel must not call a model')
    model.invoke = forbidden
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search))
    run = world[0].get('/api/v1/runs/'+response.json()['assistant_message']['id']).json()
    assert run['run_state'] == 'succeeded', run['error']
    assert '已结束' in run['content']
    assert world[0].get('/api/v1/skill-tasks/'+task['id']).json()['status'] == 'closed'


def test_failed_resume_can_be_stopped_and_retried_with_new_task_version(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=dict(
        request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'],
        action='submit', values={'price':19.99}))
    next_id = response.json()['assistant_message']['id']
    assert world[0].post('/api/v1/runs/'+next_id+'/stop').status_code == 200
    retry = world[0].post('/api/v1/runs/'+next_id+'/retry', json=dict(request_id=str(uuid4())))
    assert retry.status_code == 202, retry.text
    final_id = retry.json()['assistant_message']['id']
    asyncio.run(execute(world, final_id, TaskModel(), search))
    run = world[0].get('/api/v1/runs/'+final_id).json()
    assert run['run_state'] == 'succeeded', run['error']
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['version'] == 3
    assert updated['parameters']['price'] == 19.99
    assert updated['last_run_id'] == final_id


def test_unclear_turn_preserves_pending_form_and_task_version(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(
        request_id=str(uuid4()), question='再看这个', skill_turn=dict(task_id=task['id'], expected_version=task['version'])))
    model = TaskModel(relation='unclear')
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search))
    current = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert current['interaction'] == task['interaction']
    assert current['version'] == task['version']
    assert model.tool_rounds == 0


def test_expired_interaction_cannot_be_read_or_consumed(world, tmp_path):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import update
    from sqlalchemy.orm import Session
    from app.modules.skill_runtime.models import SkillInteraction
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    with Session(world[2]) as db, db.begin():
        db.execute(update(SkillInteraction).values(expires_at=datetime.now(UTC)-timedelta(seconds=1)))
    assert world[0].get('/api/v1/skill-tasks/'+task['id']).json()['interaction'] is None
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=dict(
        request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'],
        action='submit', values={'price':19.99}))
    assert response.status_code == 409


def test_configuration_change_while_waiting_rejects_resume_but_allows_cancel(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    world[4].mcp_servers = [{'id':'changed', 'transport':'stdio', 'command':'changed'}]
    body = dict(request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'],
        action='submit', values={'price':19.99})
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=body)
    assert response.status_code == 409, response.text
    assert response.json()['code'] == 'skill_context_changed'
    body.update(action='cancel', values={})
    response = world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond', json=body)
    assert response.status_code == 202, response.text


def test_granted_member_can_reply_and_other_account_cannot_read_task(world, tmp_path):
    from uuid import UUID
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.modules.accounts.models import Account
    from app.modules.accounts.passwords import hash_password
    from app.modules.capabilities.models import CapabilityGrant
    from support.accounts import PASSWORD
    sid, payload, search, _ = setup(world, tmp_path)
    with Session(world[2]) as db, db.begin():
        admin = db.scalar(select(Account).where(Account.role == 'admin'))
        members = [Account(id=uuid4(), username=name, password_hash=hash_password(PASSWORD),
            role='member', enabled=True, must_change_password=False) for name in ('task-owner', 'task-other')]
        db.add_all(members)
        db.flush()
        owner_id = members[0].id
        db.add(CapabilityGrant(account_id=owner_id, entry_id=UUID(payload['skill_id']), granted_by=admin.id))
    def login(name):
        world[0].cookies.clear()
        response = world[0].post('/api/v1/auth/login', json=dict(username=name, password=PASSWORD))
        world[0].headers['X-CSRF-Token'] = response.json()['csrf_token']
    login('task-owner')
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    url = '/api/v1/skill-tasks/'+task['id']
    assert world[0].get(url).status_code == 200
    login('task-other')
    assert world[0].get(url).status_code == 404
    login('task-owner')
    body = dict(request_id=str(uuid4()), expected_version=task['version'], interaction_id=task['interaction']['id'],
        action='submit', values={'price':19.99})
    assert world[0].post(url+'/respond', json=body).status_code == 202


def test_switch_prompt_preserves_task_until_explicit_skill_selection(world, tmp_path):
    import json
    sid, payload, search, ids = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='换成比价', skill_turn=dict(task_id=task['id'], expected_version=task['version'])))
    model=TaskModel(relation='switch')
    asyncio.run(execute(world,response.json()['assistant_message']['id'],model,search))
    current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert current['interaction']==task['interaction']
    assert current['version']==task['version']
    response=world[0].post(f'/api/v1/sessions/{sid}/questions',json=dict(request_id=str(uuid4()),
        question='折叠台灯采购2000件比价',skill_id=ids['supplier-quote-compare'],skill_selection='explicit'))
    asyncio.run(execute(world,response.json()['assistant_message']['id'],TaskModel(dict(item_keyword='折叠台灯',quantity=2000)),search))
    listing=world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert listing['active_task'] is None
    current=next(item for item in listing['items'] if item['skill_id']==ids['supplier-quote-compare'])
    assert current['status']=='ended'
    assert current['skill_id']==ids['supplier-quote-compare']
    assert current['parameters']==dict(item_keyword='折叠台灯',quantity=2000)
    assert world[0].get('/api/v1/skill-tasks/'+task['id']).json()['status']=='paused'


def test_chat_confirmation_consumes_frozen_request_without_reextracting_inputs(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    payload['question'] += '，售价19.99'
    first = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload)
    rid = first.json()['assistant_message']['id']
    # A changed selected range uses the same application-owned confirmation path.
    asyncio.run(execute(world, rid, TaskModel(dict(sku='LAMP-001', site='demomart-us', price=19.99)), search))
    listing = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert listing['active_task'] is None
    task = listing['items'][0]
    assert task['status'] == 'ended'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='继续核算', knowledge_base_ids=[world[3]],
        skill_turn=dict(task_id=task['id'], expected_version=task['version'], action='continue')))
    asyncio.run(execute(world, response.json()['assistant_message']['id'], TaskModel(), search))
    waiting = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert waiting['interaction']['kind'] == 'confirm'
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='确认', knowledge_base_ids=[world[3]],
        skill_turn=dict(task_id=task['id'], expected_version=waiting['version'])))
    assert response.status_code == 202, response.text
    model = TaskModel(dict(price=999))
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search))
    updated = world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert updated['parameters']['price'] == 19.99
    assert updated['interaction'] is None


def test_explicit_historical_result_uses_saved_version_without_business_tools(world, tmp_path):
    from sqlalchemy.orm import Session
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.models import SkillTask
    from uuid import UUID
    sid, payload, search, _ = setup(world, tmp_path)
    rid = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world, rid, TaskModel(), search))
    task = world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']
    with Session(world[2]) as db, db.begin():
        original = db.get(Message, UUID(rid))
        original.content = '冻结版本的结果。'
        db.get(SkillTask, UUID(task['id'])).result_run_id = UUID(rid)
    response = world[0].post(f'/api/v1/sessions/{sid}/questions', json=dict(request_id=str(uuid4()),
        question='解释第一版结果', skill_turn=dict(task_id=task['id'], expected_version=task['version'],
            action='explain', result_run_id=rid)))
    assert response.status_code == 202, response.text
    model = TaskModel()
    async def forbidden(*args, **kwargs):
        raise AssertionError('explicit snapshot explanation must not call models')
    model.invoke = forbidden
    asyncio.run(execute(world, response.json()['assistant_message']['id'], model, search))
    final = world[0].get('/api/v1/runs/'+response.json()['assistant_message']['id']).json()
    assert final['run_state'] == 'succeeded', final['error']
    assert '冻结版本的结果' in final['content']
    assert model.tool_rounds == 0
    assert final['result_context']['historical_reference_links'] == [dict(run_id=rid)]
