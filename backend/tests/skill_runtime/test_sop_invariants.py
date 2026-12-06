import asyncio
from uuid import UUID,uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from langchain_core.messages import AIMessage
from support.indexing import world
from support.skill_tasks import setup,TaskModel
from support.qa import execute
from skill_runtime.test_conversational_sop import start,command


def test_three_attempts_survive_changed_model_arguments_and_transfer(world,tmp_path,monkeypatch):
    from app.modules.skill_runtime.mcp_client import McpConnections
    from app.modules.skill_runtime.models import SkillOperation
    sid,payload,search,_=setup(world,tmp_path)
    payload['question']+='，售价20'
    calls=[]
    async def fail(self,server,name,args, **kwargs):
        calls.append(args)
        raise TimeoutError('controlled')
    monkeypatch.setattr(McpConnections,'call',fail)
    def model(sku):
        return TaskModel(dict(sku='LAMP-001',site='demomart-us',price=20),tool_calls=[
            AIMessage(content='',tool_calls=[dict(name='demo_erp__get_product',args={'sku':sku},id=str(uuid4()),type='tool_call')])])
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=payload)
    asyncio.run(execute(world,response.json()['assistant_message']['id'],model('LAMP-001'),search))
    listing=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()
    assert listing['active_task'] is None
    task=listing['items'][0]
    assert task['status']=='ended'
    assert len(calls)==3
    moved=command(world,task,'transfer_to_new_session')[0].json()['task']
    response=world[0].post('/api/v1/sessions/'+moved['session_id']+'/questions',json=dict(request_id=str(uuid4()),
        question='继续当前业务任务',skill_turn=dict(task_id=moved['id'],expected_version=moved['version'])))
    asyncio.run(execute(world,response.json()['assistant_message']['id'],model('invented-new-identifier'),search))
    assert len(calls)==3
    with Session(world[2]) as db:
        assert [op.attempts for op in db.scalars(select(SkillOperation))]==[3]


def test_delete_current_session_fences_queued_execution(world,tmp_path):
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.models import SkillTask
    sid,payload,search,_=setup(world,tmp_path)
    task=start(world,sid,payload,search)
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=dict(request_id=str(uuid4()),
        question='售价20',skill_turn=dict(task_id=task['id'],expected_version=task['version'])))
    assert response.status_code==202
    rid=response.json()['assistant_message']['id']
    assert world[0].delete('/api/v1/sessions/'+sid).status_code in (200,204)
    with Session(world[2]) as db:
        assert db.get(Message,UUID(rid)).run_state=='cancelled'
        assert db.get(SkillTask,UUID(task['id'])).status=='closed'


def test_completion_rejects_calculation_without_required_business_sources():
    from pathlib import Path
    from app.modules.skill_runtime.loader import load_package
    from app.modules.skill_runtime.completion import evaluate
    package=load_package(Path(__file__).resolve().parents[3]/'skills/new-product-profit')
    trace={'steps':[dict(id='C1',kind='calc',tool='calc.profit',status='ran',result={'outputs':{'profit':'1'}})]}
    result=evaluate(package,trace,[],verified=True)
    assert result['outcome']=='partial' and len(result['missing_requirements'])>=4


def test_inflight_command_pause_retains_second_call_and_resumes_without_repeating_first(world,tmp_path,monkeypatch):
    from app.modules.skill_runtime.mcp_client import McpConnections
    from app.modules.skill_runtime.models import SkillTask
    sid,payload,search,_=setup(world,tmp_path)
    payload['question']+='，售价20'
    calls=[]
    async def remote(self,server,name,args, **kwargs):
        calls.append(name)
        if len(calls)==1:
            task=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['active_task']
            response,_=command(world,task,'pause')
            assert response.status_code==202,response.text
            assert response.json()['status']=='pending'
        return {'records':[{'sku':'LAMP-001'}],'data_label':'demo','as_of':'2026-11-13'},False
    monkeypatch.setattr(McpConnections,'call',remote)
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=payload)
    rid=response.json()['assistant_message']['id']
    model=TaskModel(dict(sku='LAMP-001',site='demomart-us',price=20),tool_calls=[AIMessage(content='',tool_calls=[
        dict(name='demo_erp__get_product',args={'sku':'LAMP-001'},id='p',type='tool_call'),
        dict(name='demo_erp__get_purchase_cost',args={'sku':'LAMP-001'},id='c',type='tool_call')])])
    asyncio.run(execute(world,rid,model,search))
    assert calls==['get_product']
    task=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['items'][0]
    assert task['status']=='paused'
    assert command(world,task,'resume')[0].status_code==202
    from app.modules.qa.executor import Executor,Execution
    async def dispatch():
        executor=Executor(world[0].app.state.session_factory,world[4])
        claim=await executor.claim()
        assert claim
        model=TaskModel();model.settings=world[4]
        await Execution(executor.factory,world[4],claim[0],executor.owner,claim[1],models=model,search=search).run()
    asyncio.run(dispatch())
    assert calls==['get_product','get_purchase_cost']


def test_stale_resume_reads_new_data_before_presenting_difference_confirmation(world,tmp_path,monkeypatch):
    from datetime import timedelta
    from app.modules.skill_runtime.mcp_client import McpConnections
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.skill_runtime.tasks import now
    from skill_runtime.test_execution import profit_args
    sid,payload,search,_=setup(world,tmp_path);payload['question']+='，售价20'
    value={'cost':'18.50'}
    async def remote(self,server,name,args, **kwargs):
        return {'records':[{'sku':'LAMP-001','purchase_cost':value['cost']}],'data_label':'demo','as_of':'2026-11-13'},False
    monkeypatch.setattr(McpConnections,'call',remote)
    def model(calc=False):
        calls=[AIMessage(content='',tool_calls=[dict(name='demo_erp__get_purchase_cost',args={'sku':'LAMP-001'},id='c',type='tool_call')])]
        if calc:calls.append(AIMessage(content='',tool_calls=[dict(name='calc__profit',args=profit_args(),id='calc',type='tool_call')]))
        return TaskModel(dict(sku='LAMP-001',site='demomart-us',price=20),tool_calls=calls)
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=payload)
    asyncio.run(execute(world,response.json()['assistant_message']['id'],model(),search))
    listing=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()
    assert listing['active_task'] is None
    task=listing['items'][0]
    assert task['status']=='ended'
    with Session(world[2]) as db,db.begin():
        row=db.get(SkillTask,UUID(task['id']));row.runtime={**row.runtime,'data_saved_at':(now()-timedelta(minutes=16)).isoformat()}
    value['cost']='21.00'
    response,_=command(world,task,'resume');assert response.status_code==202
    from app.modules.qa.executor import Executor,Execution
    async def run():
        executor=Executor(world[0].app.state.session_factory,world[4]);claim=await executor.claim();assert claim
        models=model(True);models.settings=world[4]
        await Execution(executor.factory,world[4],claim[0],executor.owner,claim[1],models=models,search=search).run()
    asyncio.run(run())
    current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert current['interaction']['kind']=='confirm',current
    diff=current['interaction']['payload']['differences'][0]
    assert diff['before']['records'][0]['purchase_cost']=='18.50'
    assert diff['after']['records'][0]['purchase_cost']=='21.00'


def test_command_replay_rechecks_account_grant_and_owner_can_close_placeholder(world,tmp_path):
    from app.modules.accounts.models import Account
    from app.modules.accounts.passwords import hash_password
    from app.modules.capabilities.models import CapabilityGrant
    from support.accounts import PASSWORD
    sid,payload,search,_=setup(world,tmp_path)
    with Session(world[2]) as db,db.begin():
        admin=db.scalar(select(Account).where(Account.role=='admin'))
        owner=Account(id=uuid4(),username='command-owner',password_hash=hash_password(PASSWORD),role='member',enabled=True,must_change_password=False)
        other=Account(id=uuid4(),username='command-other',password_hash=hash_password(PASSWORD),role='member',enabled=True,must_change_password=False)
        db.add_all([owner,other]);db.flush();owner_id=owner.id
        db.add(CapabilityGrant(account_id=owner.id,entry_id=UUID(payload['skill_id']),granted_by=admin.id))
    def login(name):
        world[0].cookies.clear();r=world[0].post('/api/v1/auth/login',json=dict(username=name,password=PASSWORD))
        world[0].headers['X-CSRF-Token']=r.json()['csrf_token']
    login('command-owner');sid=world[0].post('/api/v1/sessions',json={}).json()['id']
    task=start(world,sid,payload,search);response,body=command(world,task,'pause');cid=response.json()['command_id']
    login('command-other')
    assert world[0].get('/api/v1/skill-task-commands/'+cid).status_code==404
    assert world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=body).status_code==404
    login('command-owner')
    with Session(world[2]) as db,db.begin():db.delete(db.get(CapabilityGrant,(owner_id,UUID(payload['skill_id']))))
    replay=world[0].get('/api/v1/skill-task-commands/'+cid).json()
    assert replay['task'] is None and replay['target_session_id'] is None
    placeholder=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['items'][0]
    assert placeholder['parameters']=={} and placeholder['permitted_actions']==['close']
    assert command(world,placeholder,'close')[0].status_code==202


def test_delete_origin_keeps_transferred_task_but_refreshes_stale_dependencies(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path)
    task=start(world,sid,payload,search)
    moved=command(world,task,'transfer_to_new_session')[0].json()['task']
    assert world[0].delete('/api/v1/sessions/'+sid).status_code in (200,204)
    current=world[0].get('/api/v1/skill-tasks/'+task['id'])
    assert current.status_code==200 and current.json()['status']=='waiting'
    response,_=command(world,current.json(),'resume')
    assert response.status_code==202 and response.json()['task']['interaction'] is None
    assert response.json()['task']['id']==moved['id']


def test_multiple_selection_text_and_optional_skip_are_validated(world,tmp_path):
    from app.modules.skill_runtime.models import SkillInteraction
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    iid=UUID(task['interaction']['id']);url='/api/v1/skill-tasks/'+task['id']+'/respond'
    def request(action,**data):return world[0].post(url,json=dict(request_id=str(uuid4()),source_session_id=sid,
        expected_version=task['version'],interaction_id=str(iid),action=action,**data))
    with Session(world[2]) as db,db.begin():
        interaction=db.get(SkillInteraction,iid);interaction.kind='multi_select'
        interaction.payload={'question':'选择记录','options':[{'id':'a','label':'A'},{'id':'b','label':'B'}]}
    assert request('multi_select',option_ids=['forged']).status_code==422
    assert request('skip').status_code==422
    response=request('multi_select',option_ids=['a','b']);assert response.status_code==202
    asyncio.run(execute(world,response.json()['assistant_message']['id'],TaskModel(),search))
    task=world[0].get('/api/v1/skill-tasks/'+task['id']).json();iid=UUID(task['interaction']['id'])
    with Session(world[2]) as db,db.begin():
        interaction=db.get(SkillInteraction,iid);interaction.kind='text';interaction.payload={'question':'可选说明','allow_skip':True}
    assert request('text',text='  ').status_code==422
    assert request('skip').status_code==202


def test_only_verified_identity_fields_distinguish_operation_budgets():
    from app.modules.skill_runtime.operations import verified_subject
    steps=[dict(status='ran',result={'records':[{'supplier_id':'S001','notes':'S002'}]})]
    assert verified_subject({'supplier_id':'S001'},steps)=={'supplier_id':'S001'}
    assert verified_subject({'supplier_id':'S002'},steps)=={}
    assert verified_subject({'supplier_id':'S001'},[{**steps[0],'truncated':True}])=={}


def test_resume_dispatch_rolls_back_rejected_admission_and_can_be_retried(world,tmp_path,monkeypatch):
    from app.core.errors import ApiError
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.models import SkillInteraction,SkillCommand
    from app.modules.skill_runtime.commands import dispatch_resumptions
    from app.modules.qa import service
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    with Session(world[2]) as db,db.begin():
        db.get(SkillInteraction,UUID(task['interaction']['id'])).status='superseded'
    result=command(world,task,'resume')[0].json();marker=uuid4()
    async def fail(db,sid,payload,settings):
        db.add(Message(id=marker,request_id=uuid4(),session_id=sid,role='assistant',content='must rollback'))
        await db.flush()
        raise ApiError(409,'controlled_rejection','controlled')
    original=service.question;monkeypatch.setattr(service,'question',fail)
    asyncio.run(dispatch_resumptions(world[0].app.state.session_factory,world[4]))
    with Session(world[2]) as db:
        assert db.get(Message,marker) is None
        assert db.get(SkillCommand,UUID(result['command_id'])).result['resume_dispatch']=='blocked'
    monkeypatch.setattr(service,'question',original)
    current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    retried=command(world,current,'resume')[0].json()
    asyncio.run(dispatch_resumptions(world[0].app.state.session_factory,world[4]))
    asyncio.run(dispatch_resumptions(world[0].app.state.session_factory,world[4]))
    with Session(world[2]) as db:
        saved=db.get(SkillCommand,UUID(retried['command_id']))
        assert saved.result['resume_dispatch']=='queued'
        assert len(list(db.scalars(select(Message).where(Message.request_id==UUID(saved.result['resume_request_id']),Message.role=='assistant'))))==1


def test_continuous_transfers_preserve_history_and_resolve_current_owner(world,tmp_path):
    from app.modules.conversations.models import Message
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    original_run=task['last_run_id']
    second=command(world,task,'transfer_to_new_session')[0].json()['task']
    third=command(world,second,'transfer_to_new_session')[0].json()['task']
    assert len({sid,second['session_id'],third['session_id']})==3
    current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert current['session_id']==third['session_id'] and current['expires_at']==task['expires_at']
    with Session(world[2]) as db:assert str(db.get(Message,UUID(original_run)).session_id)==sid


def test_deleted_historical_result_explanation_preserves_pending_task(world,tmp_path):
    from app.modules.skill_runtime.models import SkillTask
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    with Session(world[2]) as db,db.begin():db.get(SkillTask,UUID(task['id'])).result_run_id=UUID(task['last_run_id'])
    moved=command(world,task,'transfer_to_new_session')[0].json()['task']
    assert world[0].delete('/api/v1/sessions/'+sid).status_code in (200,204)
    before=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    response=world[0].post('/api/v1/sessions/'+moved['session_id']+'/questions',json=dict(request_id=str(uuid4()),
        question='解释原先的计算结果',skill_turn=dict(task_id=task['id'],expected_version=moved['version'],action='explain')))
    assert response.status_code==202,response.text
    rid=response.json()['assistant_message']['id'];model=TaskModel()
    asyncio.run(execute(world,rid,model,search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='succeeded' and '已不可用' in message['content']
    assert model.tool_rounds==0
    after=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    for field in ('id','version','interaction','parameters','expires_at','status'):assert before[field]==after[field],field
