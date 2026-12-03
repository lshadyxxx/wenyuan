"""Fault acceptance on an explicitly selected disposable PostgreSQL schema."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import timedelta
from uuid import UUID,uuid4
import pytest
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from support.generations_postgres import world
from support.skill_tasks import setup,TaskModel
from support.qa import execute
from skill_runtime.test_conversational_sop import start,command


def test_transfer_write_fault_rolls_back_all_ownership_changes(world,tmp_path,monkeypatch):
    from app.modules.skill_runtime import tasks
    from app.modules.skill_runtime.models import SkillTask,SkillCommand
    from app.modules.conversations.models import QASession,Message
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    with Session(world[2]) as db:
        counts=[db.scalar(select(func.count()).select_from(model)) for model in (QASession,Message,SkillCommand)]
    original=tasks.rebind_interaction
    async def fail(db,row):
        await original(db,row)
        await db.flush()
        raise RuntimeError('injected_after_transfer_write')
    monkeypatch.setattr(tasks,'rebind_interaction',fail)
    with pytest.raises(RuntimeError,match='injected_after_transfer_write'):
        command(world,task,'transfer_to_new_session')
    with Session(world[2]) as db:
        current=db.get(SkillTask,UUID(task['id']))
        assert str(current.session_id)==sid and current.version==task['version']
        assert [db.scalar(select(func.count()).select_from(model)) for model in (QASession,Message,SkillCommand)]==counts
    monkeypatch.setattr(tasks,'rebind_interaction',original)
    assert command(world,task,'transfer_to_new_session')[0].status_code==202


@pytest.mark.parametrize('crash_at',['model','tool'])
def test_process_death_retains_unknown_model_charge_and_active_reservation(world,tmp_path,crash_at):
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.tasks import now
    from app.modules.qa.executor import Executor
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    response=world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond',json=dict(request_id=str(uuid4()),
        expected_version=task['version'],interaction_id=task['interaction']['id'],action='submit',values={'price':20}))
    assert response.status_code==202,response.text
    rid=response.json()['assistant_message']['id']
    config=tmp_path/'child-settings.json';config.write_text(world[4].model_dump_json(),encoding='utf-8')
    script=tmp_path/'crash.py'
    script.write_text('''import asyncio,json,os,sys
from app.core.config import Settings
from app.modules.qa.executor import Executor,Execution
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from support.skill_tasks import TaskModel
class Crash(TaskModel):
    async def invoke_tools(self,*args,**kwargs):
        if sys.argv[3]=='model':os._exit(73)
        from langchain_core.messages import AIMessage
        return AIMessage(content='',tool_calls=[dict(name='demo_erp__get_product',args={'sku':'LAMP-001'},id='p',type='tool_call')])
from app.modules.skill_runtime.mcp_client import McpConnections
async def crash_tool(*args,**kwargs):os._exit(73)
McpConnections.call=crash_tool
async def main():
    settings=Settings(_env_file=None,**json.load(open(sys.argv[1],encoding='utf-8')))
    engine=create_async_engine(settings.database_url)
    executor=Executor(async_sessionmaker(engine,expire_on_commit=False),settings)
    claim=await executor.claim()
    assert claim and str(claim[0])==sys.argv[2]
    model=Crash();model.settings=settings
    await Execution(executor.factory,settings,claim[0],executor.owner,claim[1],models=model,search=lambda *args:[[],[]]).run()
asyncio.run(main(),loop_factory=asyncio.SelectorEventLoop)
''',encoding='utf-8')
    backend=Path(__file__).resolve().parents[2]
    result=subprocess.run([sys.executable,str(script),str(config),rid,crash_at],cwd=backend,
        env={**os.environ,'PYTHONPATH':os.pathsep.join((str(backend),str(backend/'tests')))},capture_output=True,text=True,timeout=60)
    assert result.returncode==73,result.stderr
    with Session(world[2]) as db,db.begin():
        row=db.get(SkillTask,UUID(task['id']));before=dict(row.runtime)
        assert len(before['model_dispatches'])==3
        assert before['model_dispatches'][-1]['status']==('unknown' if crash_at=='model' else 'succeeded')
        if crash_at=='tool':
            from app.modules.skill_runtime.models import SkillOperation
            operation=db.scalar(select(SkillOperation).where(SkillOperation.task_id==row.id))
            assert operation.attempts==1 and operation.receipts[0]['status']=='unknown'
            assert before['tool_calls']==1
        assert before['active_reservation_run']==rid
        db.get(Message,UUID(rid)).lease_until=now()-timedelta(seconds=1)
    async def reap():
        assert await Executor(world[0].app.state.session_factory,world[4]).claim() is None
    asyncio.run(reap(),loop_factory=asyncio.SelectorEventLoop)
    with Session(world[2]) as db:
        row=db.get(SkillTask,UUID(task['id']));message=db.get(Message,UUID(rid))
        assert message.run_state=='interrupted' and message.error['code']=='execution_lost'
        assert row.runtime['model_dispatches']==before['model_dispatches']
        assert row.runtime['active_seconds']==before['active_seconds']
        assert row.parameters['price']==20


def test_exact_24_hour_expiry_rejects_resume_without_extending_deadline(world,tmp_path,monkeypatch):
    from datetime import datetime
    from app.modules.skill_runtime import tasks
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    expiry=datetime.fromisoformat(task['expires_at'].replace('Z','+00:00'))
    monkeypatch.setattr(tasks,'now',lambda:expiry-timedelta(microseconds=1))
    before=command(world,task,'pause')[0];assert before.status_code==202,before.text
    task=before.json()['task'];assert datetime.fromisoformat(task['expires_at'].replace('Z','+00:00'))==expiry
    monkeypatch.setattr(tasks,'now',lambda:expiry)
    response=command(world,task,'resume')[0]
    assert response.status_code==409,response.text
    assert response.json()['code'] in ('task_expired','skill_task_expired')


def test_final_report_write_fault_never_publishes_success(world,tmp_path,monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from app.modules.skill_runtime import graph
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.conversations.models import Message
    sid,payload,search,_=setup(world,tmp_path)
    original=graph.event
    def fail(db,message,kind,data):
        if kind=='context' and data.get('skill_trace'):raise SQLAlchemyError('injected_final_save_fault')
        return original(db,message,kind,data)
    monkeypatch.setattr(graph,'event',fail)
    rid=world[0].post('/api/v1/sessions/'+sid+'/questions',json=payload).json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel(),search),loop_factory=asyncio.SelectorEventLoop)
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='failed' and message['error']['code']=='skill_save_failed'
    with Session(world[2]) as db:
        row=db.scalar(select(SkillTask).where(SkillTask.last_run_id==UUID(rid)))
        assert row.parameters['sku']=='LAMP-001' and row.result_run_id is None
        assert not (db.get(Message,UUID(rid)).turn_context or {}).get('skill_trace')
