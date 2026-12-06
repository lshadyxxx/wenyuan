import asyncio
import pytest
from uuid import UUID,uuid4
from langchain_core.messages import AIMessage
from sqlalchemy.orm import Session
from support.indexing import world
from support.skill_tasks import setup,TaskModel
from support.qa import execute
from skill_runtime.test_source_bindings import fixture


@pytest.mark.parametrize('change_price',[False,True])
def test_unscoped_rules_pause_before_calculation_and_confirm_restores_same_data(world,tmp_path,monkeypatch,change_price):
    from app.modules.skill_runtime.graph import SkillExecution
    from app.modules.skill_runtime.mcp_client import McpConnections
    from app.modules.skill_runtime.models import SkillTask
    args,inputs,steps,refs=fixture()
    inputs['price']=19.99
    sid,payload,search,_=setup(world,tmp_path);payload['question']+='，售价19.99'
    calls=[]
    async def remote(self,server,name,arguments, **kwargs):
        calls.append(name)
        return next(s['result'] for s in steps if s['tool']=='demo-erp.'+name),False
    original=SkillExecution.act
    async def evidence(self):
        self.references=refs
        return await original(self)
    monkeypatch.setattr(McpConnections,'call',remote);monkeypatch.setattr(SkillExecution,'act',evidence)
    tool_calls=[dict(name=s['tool'].replace('.','__').replace('-','_'),args={'sku':'LAMP-001'},id=s['id'],type='tool_call') for s in steps]
    tool_calls.append(dict(name='calc__profit',args=args,id='calc',type='tool_call'))
    model=TaskModel(inputs,tool_calls=[AIMessage(content='',tool_calls=tool_calls)])
    rid=world[0].post('/api/v1/sessions/'+sid+'/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,model,search))
    task=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['active_task']
    assert task['interaction']['kind']=='confirm' and task['interaction']['payload']['scope_evidence'], task
    assert not any(s['kind']=='calc' for s in world[0].get('/api/v1/runs/'+rid).json()['turn_context']['skill_trace']['steps'])
    reply=dict(request_id=str(uuid4()),expected_version=task['version'],interaction_id=task['interaction']['id'],action='confirm')
    if change_price:reply.update(action='submit',values={'price':21})
    response=world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond',json=reply)
    assert response.status_code==202,response.text
    rid=response.json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel(),search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='succeeded',message['error']
    if change_price:
        current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
        assert current['parameters']['price']==21
        assert not any(s['kind']=='calc' and s['status']=='ran' for s in message['turn_context']['skill_trace']['steps'])
        with Session(world[2]) as db:
            assert not db.get(SkillTask,UUID(task['id'])).runtime.get('confirmed_source_scope')
        return
    calc=[s for s in message['turn_context']['skill_trace']['steps'] if s['kind']=='calc']
    assert len(calc)==1 and calc[0]['status']=='ran'
    assert calc[0]['result']['outputs']['profit']=='7.09'
    assert not calc[0]['source_binding']['issues'] and not calc[0]['source_binding']['scope_confirmation']
    assert len(calls)==4
    with Session(world[2]) as db:
        assert db.get(SkillTask,UUID(task['id'])).runtime['confirmed_source_scope']
