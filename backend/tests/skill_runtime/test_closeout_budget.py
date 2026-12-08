import asyncio
from uuid import UUID, uuid4
from sqlalchemy.orm import Session
from support.indexing import world
from support.skill_tasks import setup, TaskModel
from support.qa import execute
from skill_runtime.test_conversational_sop import start, command
from app.modules.skill_runtime.models import SkillTask


def test_all_business_model_stages_share_budget_after_transfer(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path)
    world[4].skill_max_model_calls=3
    task=start(world,sid,payload,search)
    with Session(world[2]) as db:
        ledger=db.get(SkillTask,UUID(task['id'])).runtime['model_dispatches']
        assert len(ledger)==2 and {r['phase'] for r in ledger}=={'skill_intent','inputs'}
    moved=command(world,task,'transfer_to_new_session')[0].json()['task']
    response=world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond',json=dict(request_id=str(uuid4()),
        source_session_id=moved['session_id'],expected_version=moved['version'],interaction_id=moved['interaction']['id'],
        action='submit',values={'price':20}))
    rid=response.json()['assistant_message']['id'];model=TaskModel()
    asyncio.run(execute(world,rid,model,search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='succeeded', message['error']
    assert message['turn_context']['skill_trace']['completion']['outcome']=='blocked'
    assert message['result_context']['task_results'][0]['error']['code']=='skill_model_budget_exhausted'
    assert '当前任务的累计额度已用完（模型调用次数）' in message['content']
    assert '请确认已选择「新品利润核算」，再重新发起评估，原任务和历史结果保留' in message['content']
    with Session(world[2]) as db:
        row=db.get(SkillTask,UUID(task['id']))
        assert len(row.runtime['model_dispatches'])==3
        assert row.runtime['model_call_limit']==3
        assert row.parameters['price']==20


def test_consult_has_own_budget_without_consuming_task_allowance(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path);task=start(world,sid,payload,search)
    with Session(world[2]) as db:before=dict(db.get(SkillTask,UUID(task['id'])).runtime)
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=dict(request_id=str(uuid4()),
        question='这个技能怎么用',skill_turn=dict(task_id=task['id'],expected_version=task['version'])))
    rid=response.json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel(),search))
    with Session(world[2]) as db:
        from app.modules.conversations.models import Message
        assert db.get(SkillTask,UUID(task['id'])).runtime==before
        ledger=db.get(Message,UUID(rid)).execution_context['model_dispatches']
        assert [r['phase'] for r in ledger]==['skill_intent','skill_consult']


def test_exhausted_task_keeps_pending_form_after_semantic_continue(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path);world[4].skill_max_model_calls=2
    task=start(world,sid,payload,search)
    response=world[0].post('/api/v1/sessions/'+sid+'/questions',json=dict(request_id=str(uuid4()),
        question='售价20，继续核算',skill_turn=dict(task_id=task['id'],expected_version=task['version'])))
    rid=response.json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel({'price':20}),search))
    current=world[0].get('/api/v1/skill-tasks/'+task['id']).json()
    assert current['version']==task['version'] and current['interaction']==task['interaction']
    with Session(world[2]) as db:
        assert len(db.get(SkillTask,UUID(task['id'])).runtime['model_dispatches'])==2
