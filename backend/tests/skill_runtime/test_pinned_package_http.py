import asyncio
from pathlib import Path
import shutil
from uuid import UUID,uuid4
from sqlalchemy.orm import Session
from support.indexing import world
from support.skill_tasks import setup,TaskModel
from support.qa import execute
from skill_runtime.test_conversational_sop import start
from app.modules.capabilities.models import CapabilityEntry
from app.modules.skill_runtime.loader import load_package


def test_old_task_continues_pinned_version_new_task_uses_upgrade(world,tmp_path):
    sid,payload,search,_=setup(world,tmp_path)
    directory=tmp_path/'new-product-profit'
    shutil.copytree(Path(__file__).resolve().parents[3]/'skills/new-product-profit',directory)
    before=load_package(directory)
    with Session(world[2]) as db,db.begin():
        entry=db.get(CapabilityEntry,UUID(payload['skill_id']));entry.origin_path=str(directory)
    task=start(world,sid,payload,search)
    rule=directory/'references/sop.md'
    rule.write_text(rule.read_text(encoding='utf-8')+chr(10)+'版本升级验收标记。',encoding='utf-8')
    after=load_package(directory)
    with Session(world[2]) as db,db.begin():
        entry=db.get(CapabilityEntry,UUID(payload['skill_id']));entry.content_sha256=after['content_sha256'];entry.manifest=after['manifest']
    response=world[0].post('/api/v1/skill-tasks/'+task['id']+'/respond',json=dict(request_id=str(uuid4()),
        expected_version=task['version'],interaction_id=task['interaction']['id'],action='submit',values={'price':20}))
    assert response.status_code==202,response.text
    rid=response.json()['assistant_message']['id']
    asyncio.run(execute(world,rid,TaskModel(),search))
    message=world[0].get('/api/v1/runs/'+rid).json()
    assert message['run_state']=='succeeded',message['error']
    assert message['turn_context']['skill_trace']['skill']['content_sha256']==before['content_sha256']
    sid2=world[0].post('/api/v1/sessions',json={}).json()['id']
    created=start(world,sid2,{**payload,'request_id':str(uuid4())},search)
    from app.modules.skill_runtime.models import SkillTask
    with Session(world[2]) as db:
        assert db.get(SkillTask,UUID(created['id'])).skill_sha256==after['content_sha256']
    assert 'package_snapshot' not in str(world[0].get('/api/v1/skill-tasks/'+task['id']).json())
