"""Reuse real HTTP behaviors against a disposable PostgreSQL schema."""
from support.generations_postgres import world
from skill_runtime.test_conversational_sop import (
    test_pause_resume_transfer_preserves_identity_expiry_and_old_history,
    test_five_task_capacity_and_expiry_release,
    test_field_consult_and_unclear_do_not_consume_pending_request,
    test_command_version_and_cross_account_guards,
)
from skill_runtime.test_task_dock_lifecycle import (
    test_execution_ends_and_detaches_even_without_complete_business_result,
    test_full_dock_evicts_earliest_ended_and_preserves_history,
    test_five_unfinished_tasks_cannot_be_evicted,
)


def test_concurrent_transfer_and_duplicate_delivery(world,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4
    from support.skill_tasks import setup
    from skill_runtime.test_conversational_sop import start,command
    sid,payload,search,_=setup(world,tmp_path)
    task=start(world,sid,payload,search)
    task=command(world,task,'pause')[0].json()['task']
    revision=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['selection_revision']
    body=dict(command_id=str(uuid4()),source_session_id=sid,expected_version=task['version'],
        expected_selection_revision=revision,action='transfer_to_new_session')
    gate=Barrier(2)
    def post(value):
        gate.wait(timeout=10)
        return world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=value)
    with ThreadPoolExecutor(2) as pool:
        futures=[pool.submit(post,dict(body)),pool.submit(post,dict(body))]
        responses=[f.result(timeout=20) for f in futures]
    assert [r.status_code for r in responses]==[202,202],[(r.status_code,r.text) for r in responses]
    assert responses[0].json()['target_session_id']==responses[1].json()['target_session_id']
    assert responses[0].json()['task']['expires_at']==task['expires_at']


def test_concurrent_distinct_commands_have_one_winner(world,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4
    from support.skill_tasks import setup
    from skill_runtime.test_conversational_sop import start
    sid,payload,search,_=setup(world,tmp_path)
    task=start(world,sid,payload,search)
    revision=world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['selection_revision']
    gate=Barrier(2)
    def post(action):
        gate.wait(timeout=10)
        return world[0].post('/api/v1/skill-tasks/'+task['id']+'/commands',json=dict(command_id=str(uuid4()),
            source_session_id=sid,expected_version=task['version'],expected_selection_revision=revision,action=action))
    with ThreadPoolExecutor(2) as pool:
        results=[pool.submit(post,'pause'),pool.submit(post,'transfer_to_new_session')]
        statuses=sorted(f.result(timeout=20).status_code for f in results)
    assert statuses==[202,409]


def test_postgres_fifth_slot_race_cannot_create_six_tasks(world,tmp_path):
    import asyncio
    from uuid import UUID,uuid4
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.skill_runtime import tasks
    from app.modules.capabilities.models import CapabilityEntry
    from app.core.errors import ApiError
    from support.skill_tasks import setup
    from skill_runtime.test_conversational_sop import start
    sid,payload,search,_=setup(world,tmp_path);first=start(world,sid,payload,search)
    with Session(world[2]) as db,db.begin():
        row=db.get(SkillTask,UUID(first['id']));row.status='paused'
        for _ in range(3):db.add(SkillTask(id=uuid4(),session_id=row.session_id,principal_id=row.principal_id,
            skill_id=row.skill_id,skill_sha256=row.skill_sha256,status='paused',version=1,parameters={},field_sources={},scope=[],runtime={},expires_at=row.expires_at))
        runs=[Message(id=uuid4(),request_id=uuid4(),session_id=row.session_id,role='assistant',
            execution_context={'principal_id':str(row.principal_id)}) for _ in range(2)]
        db.add_all(runs);run_ids=[r.id for r in runs]
    async def scenario():
        async def create(rid):
            try:
                async with world[0].app.state.session_factory() as db,db.begin():
                    run=await db.get(Message,rid);entry=await db.get(CapabilityEntry,UUID(payload['skill_id']))
                    task=await tasks.new_task(db,run,entry,[]);task.status='paused'
                return 'created'
            except ApiError as error:return error.code
        return await asyncio.gather(*(create(rid) for rid in run_ids))
    assert sorted(asyncio.run(scenario(),loop_factory=asyncio.SelectorEventLoop))==['capacity_reached','created']
    assert len(world[0].get('/api/v1/sessions/'+sid+'/skill-tasks').json()['items'])==5


def test_postgres_two_creations_evict_ended_card_only_once(world, tmp_path):
    import asyncio
    from uuid import UUID, uuid4
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.modules.conversations.models import Message
    from app.modules.skill_runtime.models import SkillTask
    from app.modules.skill_runtime import tasks
    from app.modules.capabilities.models import CapabilityEntry
    from app.core.errors import ApiError
    from support.skill_tasks import setup
    from skill_runtime.test_conversational_sop import start
    sid, payload, search, _ = setup(world, tmp_path)
    first = start(world, sid, payload, search)
    with Session(world[2]) as db, db.begin():
        row = db.get(SkillTask, UUID(first['id']))
        row.status = 'paused'
        ended_id = uuid4()
        for identifier in [ended_id, uuid4(), uuid4(), uuid4()]:
            db.add(SkillTask(id=identifier, session_id=row.session_id, principal_id=row.principal_id,
                skill_id=row.skill_id, skill_sha256=row.skill_sha256,
                status='ended' if identifier == ended_id else 'paused', version=1,
                parameters={}, field_sources={}, scope=[], runtime={}, expires_at=row.expires_at,
                ended_at=tasks.now() if identifier == ended_id else None))
        runs = [Message(id=uuid4(), request_id=uuid4(), session_id=row.session_id, role='assistant',
            execution_context={'principal_id':str(row.principal_id)}) for _ in range(2)]
        db.add_all(runs)
        run_ids = [run.id for run in runs]
    async def scenario():
        async def create(rid):
            try:
                async with world[0].app.state.session_factory() as db, db.begin():
                    run = await db.get(Message, rid)
                    entry = await db.get(CapabilityEntry, UUID(payload['skill_id']))
                    task = await tasks.new_task(db, run, entry, [])
                    task.status = 'paused'
                return 'created'
            except ApiError as error:
                return error.code
        return await asyncio.gather(*(create(rid) for rid in run_ids))
    assert sorted(asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)) == ['capacity_reached', 'created']
    items = world[0].get('/api/v1/sessions/' + sid + '/skill-tasks').json()['items']
    assert len(items) == 5 and str(ended_id) not in {item['id'] for item in items}
    with Session(world[2]) as db:
        rows = db.scalars(select(SkillTask).where(SkillTask.session_id == UUID(sid))).all()
        assert len(rows) == 6 and sum(row.dock_hidden_at is not None for row in rows) == 1
