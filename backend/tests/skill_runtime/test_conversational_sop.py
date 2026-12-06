import asyncio
import json
from uuid import UUID, uuid4
from datetime import timedelta
from sqlalchemy.orm import Session
from sqlalchemy import select
from support.indexing import world
from support.skill_tasks import setup, TaskModel
from support.qa import execute


def start(world, sid, payload, search):
    response = world[0].post(f'/api/v1/sessions/{sid}/questions',json={**payload,'request_id':str(uuid4())})
    assert response.status_code == 202, response.text
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel(),search), loop_factory=asyncio.SelectorEventLoop)
    message = world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state'] == 'succeeded',message
    return world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['active_task']


def command(world, task, action, *, command_id=None):
    listing = world[0].get('/api/v1/sessions/'+task['session_id']+'/skill-tasks').json()
    body = dict(command_id=command_id or str(uuid4()),source_session_id=task['session_id'],
        expected_version=task['version'],expected_selection_revision=listing['selection_revision'],action=action)
    return world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=body),body


def test_pause_resume_transfer_preserves_identity_expiry_and_old_history(world,tmp_path):
    sid,payload,search,_ = setup(world,tmp_path)
    task = start(world,sid,payload,search)
    response,_ = command(world,task,'pause')
    assert response.status_code == 202,response.text
    paused = response.json()['task']
    assert paused['status']=='paused'
    assert paused['parameters']==task['parameters']
    response,body = command(world,paused,'transfer_to_new_session')
    assert response.status_code==202,response.text
    moved = response.json()['task']
    assert moved['id']==task['id'] and moved['session_id']!=sid
    assert moved['expires_at']==task['expires_at']
    assert moved['interaction']['payload']==task['interaction']['payload']
    again=world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=body)
    assert again.status_code==202,again.text
    assert again.json()['target_session_id']==moved['session_id']
    assert world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['items']==[]
    assert world[0].get('/api/v1/sessions/'+moved['session_id']+'/messages').status_code==200
    stale=world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond',json=dict(
        request_id=str(uuid4()),source_session_id=sid,expected_version=task['version'],
        interaction_id=task['interaction']['id'],action='submit',values={'price':20}))
    assert stale.status_code==409,stale.text
    assert stale.json()['code']=='task_transferred'


def test_disabled_skill_blocks_paused_resume_and_transfer(world, tmp_path):
    sid, payload, search, _ = setup(world, tmp_path)
    task = start(world, sid, payload, search)
    response, _ = command(world, task, 'pause')
    paused = response.json()['task']
    client = world[0]
    switch = f"/api/v1/capabilities/{task['skill_id']}/enabled"
    assert client.put(switch, json={'enabled': False}).status_code == 200
    for action in ('resume', 'transfer_to_new_session'):
        denied, _ = command(world, paused, action)
        assert denied.status_code == 409 and denied.json()['code'] == 'skill_disabled'
    assert client.get(f"/api/v1/skill-tasks/{task['id']}").json()['status'] == 'paused'
    assert client.put(switch, json={'enabled': True}).status_code == 200
    resumed, _ = command(world, paused, 'resume')
    assert resumed.status_code == 202, resumed.text


def test_five_task_capacity_and_expiry_release(world,tmp_path):
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.skill_runtime.tasks import now
    sid,payload,search,_ = setup(world,tmp_path)
    first=start(world,sid,payload,search)
    with Session(world[2]) as db,db.begin():
        row=db.get(SkillTask,UUID(first['id']))
        for _ in range(4):
            db.add(SkillTask(id=uuid4(),session_id=row.session_id,origin_session_id=row.session_id,
                principal_id=row.principal_id,skill_id=row.skill_id,skill_sha256=row.skill_sha256,
                status='paused',version=1,parameters={},field_sources={},scope=[],expires_at=row.expires_at,runtime={}))
    response=world[0].post(f'/api/v1/sessions/{sid}/questions',json={**payload,'request_id':str(uuid4())})
    asyncio.run(execute(world,response.json()['assistant_message']['id'],TaskModel(),search), loop_factory=asyncio.SelectorEventLoop)
    listing=world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()
    assert len(listing['items'])==5
    with Session(world[2]) as db,db.begin():
        row=db.get(SkillTask,UUID(first['id'])); row.expires_at=now()-timedelta(seconds=1)
    assert len(world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['items'])==4


def test_field_consult_and_unclear_do_not_consume_pending_request(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path)
    before=start(world,sid,payload,search)
    class Model(TaskModel):
        async def invoke(self,messages,**kwargs):
            data=json.loads(messages[-1].content)
            if data.get('purpose')=='skill_intent':return json.dumps({'intent':'field_help'})
            if data.get('purpose')=='skill_consult':return '售价是拟销售单价，当前表单会保留。'
            return await super().invoke(messages,**kwargs)
    response=world[0].post(f'/api/v1/sessions/{sid}/questions',json=dict(request_id=str(uuid4()),
        question='填这个金额有什么作用？',skill_turn=dict(task_id=before['id'],expected_version=before['version'])))
    assert response.status_code==202,response.text
    assert world[0].get('/api/v1/skill-tasks/'+before['id']).json()['version']==before['version']
    model=Model();asyncio.run(execute(world,response.json()['assistant_message']['id'],model,search), loop_factory=asyncio.SelectorEventLoop)
    after=world[0].get('/api/v1/skill-tasks/'+before['id']).json()
    for field in ('version','parameters','interaction','expires_at','status'):assert after[field]==before[field],field
    assert model.tool_rounds==0


def test_resource_selection_is_purpose_specific_and_hash_sensitive(tmp_path):
    from pathlib import Path
    import shutil
    from app.modules.skill_runtime.loader import load_package,resources_for
    root=tmp_path/'new-product-profit'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/new-product-profit',root)
    package=load_package(root)
    assert 'references/sop.md' not in resources_for(package,'consult')
    assert 'references/glossary.md' in resources_for(package,'consult')
    assert 'references/sop.md' in resources_for(package,'act')
    (root/'references/sop.md').write_text('changed business rules',encoding='utf-8')
    assert load_package(root)['content_sha256']!=package['content_sha256']


def test_inflight_pause_saves_checkpoint_and_does_not_call_next_tool(world,tmp_path,monkeypatch):
    from langchain_core.messages import AIMessage
    from app.modules.skill_runtime.models import SkillTask, SkillOperation
    from app.modules.skill_runtime.mcp_client import McpConnections
    sid,payload,search,_=setup(world,tmp_path)
    payload['question']+='，售价20'
    response=world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload)
    calls=[]
    async def remote(connection, server_id,name,args, **kwargs):
        calls.append(name)
        with Session(world[2]) as db,db.begin():
            task=db.scalar(select(SkillTask).where(SkillTask.session_id==UUID(sid)))
            task.status='pausing'
        return {'records':[{'sku':'LAMP-001'}]},False
    monkeypatch.setattr(McpConnections,'call',remote)
    model=TaskModel(dict(sku='LAMP-001',site='demomart-us',price=20),tool_calls=[
        AIMessage(content='',tool_calls=[dict(name='demo_erp__get_product',args={'sku':'LAMP-001'},id='one',type='tool_call')]),
        AIMessage(content='',tool_calls=[dict(name='demo_erp__get_purchase_cost',args={'sku':'LAMP-001'},id='two',type='tool_call')])])
    asyncio.run(execute(world,response.json()['assistant_message']['id'],model,search), loop_factory=asyncio.SelectorEventLoop)
    tasks=world[0].get(f'/api/v1/sessions/{sid}/skill-tasks').json()['items']
    assert tasks[0]['status']=='paused',tasks
    assert calls==['get_product']
    with Session(world[2]) as db:
        task=db.get(SkillTask,UUID(tasks[0]['id']))
        assert task.runtime['resume_run_id']==response.json()['assistant_message']['id']
        assert db.scalar(select(SkillOperation)).attempts==1


def test_command_version_and_cross_account_guards(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path)
    task=start(world,sid,payload,search)
    response,body=command(world,task,'pause')
    assert response.status_code==202
    stale={**body,'command_id':str(uuid4()),'action':'close'}
    response=world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=stale)
    assert response.status_code==409
    conflict={**body,'action':'close'}
    assert world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=conflict).status_code==409
