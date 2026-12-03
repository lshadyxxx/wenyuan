"""Actual apply/PG/source lifecycle. Candidates here are deterministic inputs."""
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import Message
from app.modules.memory import evidence, policy, repository
from app.modules.memory.capture import apply_extraction
from app.modules.memory.contracts import ExtractedOperation
from app.modules.memory.models import MemoryJob, MemoryRevision, MemorySource, MemorySubject
from support.generations_postgres import world  # noqa: F401
from support.memory import ask, capture_job, configure_qa, enable_memory, run_async


def setup(world):
    configure_qa(world[4])
    enable_memory(world[0])
    with Session(world[2]) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def apply(world, text, values, action='create', *, conditions=None, prior=None):
    if prior is not None:
        sid,job_id=prior
    else:
        sid, response = ask(world[0],text)
        job_id = capture_job(world[2], UUID(response['user_message']['id']))
    operation = ExtractedOperation(attribute='profile.skill',scope='global',
        action=action,update_kind=action if action in ('add_value','remove_value') else 'new',
        value={'values':values},conditions=conditions or [],quote=text,server_unit_id='u001',
        field_evidence=[dict(path='/value/values/'+str(i),unit_id='u001',quote=v)
                        for i,v in enumerate(values)] + [dict(path='/conditions/'+str(i),
                            unit_id='u001',quote=v) for i,v in enumerate(conditions or [])])
    with Session(world[2]) as db, db.begin():
        job=db.get(MemoryJob,job_id);source=db.get(MemorySource,job.source_id)
        message=db.get(Message,source.message_id);subject=db.get(MemorySubject,job.owner_id)
        result=apply_extraction(db,settings=world[4],job=job,source=source,message=message,
            subject=subject,session_topic_id=None,operations=[operation],extracted_text=text,
            input_units=evidence.make_units(text,world[4]))
        job.status='succeeded'
    return sid, result


def current(world, owner):
    async def read():
        async with world[0].app.state.session_factory() as db:
            return await repository.eligible_items(db,owner,topic_ids=[])
    return run_async(read())


@pytest.mark.parametrize('withdraw', ['base','addition','removal'])
def test_set_fields_and_removal_action_keep_independent_source_dependencies(world,withdraw):
    owner=setup(world)
    base,r=apply(world,'我日常使用 Bash 和 PowerShell。',['Bash','PowerShell'])
    assert r['applied']==1,r
    addition,r=apply(world,'我的常用工具还新增 zsh。',['zsh'],'add_value')
    assert r['applied']==1,r
    removal,r=apply(world,'我不再使用 Bash。',['Bash'],'remove_value')
    assert r['applied']==1,r
    rows=current(world,owner)
    assert len(rows)==1 and rows[0]['value']['values']==['PowerShell','zsh'],rows
    sid={'base':base,'addition':addition,'removal':removal}[withdraw]
    assert world[0].delete('/api/v1/sessions/'+sid).status_code==204
    assert current(world,owner)==[]  # Never silently omit a value or revive Bash.


def test_alternative_complete_source_preserves_retained_fields_but_not_removal_action(world):
    owner=setup(world)
    base,_=apply(world,'我日常使用 Bash 和 PowerShell。',['Bash','PowerShell'])
    alternative,_=apply(world,'我的常用工具是 Bash 和 PowerShell。',['Bash','PowerShell'])
    removal,r=apply(world,'我不再使用 Bash。',['Bash'],'remove_value')
    assert r['applied']==1,r
    assert world[0].delete('/api/v1/sessions/'+base).status_code==204
    assert current(world,owner)[0]['value']['values']==['PowerShell']
    assert world[0].delete('/api/v1/sessions/'+removal).status_code==204
    assert current(world,owner)==[]


def test_removing_last_value_keeps_proven_empty_set_and_revokes_with_action_source(world):
    owner=setup(world)
    _,_=apply(world,'我日常使用 Bash。',['Bash'])
    removal,r=apply(world,'我不再使用 Bash。',['Bash'],'remove_value')
    assert r['applied']==1,r
    assert current(world,owner)[0]['value']['values']==[]
    assert world[0].delete('/api/v1/sessions/'+removal).status_code==204
    assert current(world,owner)==[]


def test_same_source_two_deltas_keep_all_fields_and_duplicate_is_noop(world):
    owner=setup(world)
    apply(world,'我日常使用 Bash。',['Bash'])
    text='我的常用工具还新增 PowerShell 和 zsh。'
    sid,response=ask(world[0],text)
    job_id=capture_job(world[2],UUID(response['user_message']['id']))
    _,first=apply(world,text,['PowerShell'],'add_value',prior=(sid,job_id))
    _,second=apply(world,text,['zsh'],'add_value',prior=(sid,job_id))
    assert first['applied']==second['applied']==1
    assert current(world,owner)[0]['value']['values']==['Bash','PowerShell','zsh']
    _,duplicate=apply(world,text,['zsh'],'add_value',prior=(sid,job_id))
    assert duplicate['applied']==0 and duplicate['outcomes'][0]['status']=='unchanged'
    with Session(world[2]) as db:
        assert len(db.scalars(select(MemoryRevision)).all())==3


def test_stale_delta_and_deleted_item_replay_cannot_recreate_set(world):
    owner=setup(world)
    apply(world,'我日常使用 Bash。',['Bash'])
    old_text='我的常用工具还新增 PowerShell。'
    old_sid,response=ask(world[0],old_text)
    old_job=capture_job(world[2],UUID(response['user_message']['id']))
    apply(world,'我的常用工具还新增 zsh。',['zsh'],'add_value')
    _,stale=apply(world,old_text,['PowerShell'],'add_value',prior=(old_sid,old_job))
    assert stale['applied']==0 and stale['outcomes'][0]['reason']=='stale_source'
    item=world[0].get('/api/v1/memory/items?status=active').json()['items'][0]
    deleted=world[0].delete('/api/v1/memory/items/'+item['id']+'?expected_version='+str(item['version']))
    assert deleted.status_code==200
    _,replay=apply(world,old_text,['PowerShell'],'add_value',prior=(old_sid,old_job))
    assert replay['applied']==0 and replay['outcomes'][0]['reason']=='deleted_source_blocked'
    assert current(world,owner)==[]
