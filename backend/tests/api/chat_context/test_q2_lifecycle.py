"""Scope/attempt races through actual submit and executor, with controlled providers."""
import asyncio
from datetime import timedelta
import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.modules.attachments import service as attachments
from app.modules.attachments.contracts import AttachmentCollection
from app.modules.attachments.models import Attachment, AttachmentGeneration
from app.modules.conversations.models import Message
from app.modules.documents.models import Document
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.qa import service
from app.modules.qa.executor import Execution, Executor
from app.modules.qa.models import RunEvent
from app.modules.tasks.models import TaskStep
from api.chat_context.context_support import uploaded, submit, parse_attachment
from support.qa import FakeModels, execute
from unit.chat_attachments.attachment_support import parsed


def test_shared_deadline_progress_envelope_heartbeat_and_no_hidden_documents(world):
    world[4].attachment_wait_timeout_seconds=.36
    world[4].qa_heartbeat_seconds=.1
    sid,items=uploaded(world,files=[('one.txt',b'one'),('two.txt',b'two'),('three.txt',b'three')],ready=False)
    rid,_=submit(world,sid=sid,attachments=items)
    async def check():
        executor=Executor(world[0].app.state.session_factory,world[4])
        _,epoch=await executor.claim()
        async with executor.factory() as db:
            before=(await db.get(Message,UUID(rid))).lease_until
        execution=Execution(executor.factory,world[4],UUID(rid),executor.owner,epoch,models=FakeModels())
        started=time.monotonic()
        await execution.run()
        elapsed=time.monotonic()-started
        assert .30 < elapsed < 1.5,elapsed
        async with executor.factory() as db:
            rows=(await db.scalars(select(RunEvent).where(RunEvent.run_id==UUID(rid),RunEvent.event_type=='attachment_parsing').order_by(RunEvent.seq))).all()
            assert len(rows)>=2 and rows[0].data['waiting'] and not rows[-1].data['waiting']
            expected={'attachment_ids','ready_ids','skipped','waiting','timeout_seconds'}
            assert all(set(row.data)==expected for row in rows)
            assert rows[-1].created_at < (await db.get(Message,UUID(rid))).updated_at
            assert len(rows[-1].data['skipped'])==3
        # Every completed heartbeat extends the lease without touching parsing tasks.
        # Check explicit heartbeat separately while pending below.
    world[0].portal.call(check)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['diagnostics']['attachment_parsing']['waiting'] is False
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(Document))==0
        assert db.scalar(select(func.count()).select_from(KnowledgeBase))==1
        assert all(row.status=='pending' for row in db.scalars(select(TaskStep)))


def test_submit_and_answer_retry_freeze_old_attempt_despite_new_current(world,monkeypatch):
    sid,items=uploaded(world,ready=False)
    item=items[0]
    parse_attachment(world,item['id'],output=parsed('OLD retained evidence',partial=True),monkeypatch=monkeypatch)
    rid,payload=submit(world,sid=sid,attachments=items)
    stopped=world[0].post(f'/api/v1/runs/{rid}/stop').json()
    response=world[0].post(f'/api/v1/sessions/{sid}/attachments/{item["id"]}/retry',
        json={'request_id':str(uuid4()),'expected_attempt_id':item['attempt_id']})
    assert response.status_code==202,response.text
    parse_attachment(world,item['id'],output=parsed('NEW current evidence'),monkeypatch=monkeypatch)
    request={'request_id':str(uuid4())}
    retry=world[0].post(f'/api/v1/runs/{rid}/retry',json=request)
    assert retry.status_code==202,retry.text
    new=retry.json()['assistant_message']
    assert new['execution_context']['attachment_selections']==stopped['execution_context']['attachment_selections']
    assert world[0].post(f'/api/v1/runs/{rid}/retry',json=request).json()['assistant_message']['id']==new['id']
    model=FakeModels()
    world[0].portal.call(execute,world,new['id'],model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+new['id']).json()
    assert result['run_state']=='succeeded',result
    ref=result['source_references'][0]
    assert ref['actual_text']=='OLD retained evidence' and ref['generation_id']==item['generation_id']
    assert 'NEW current evidence' not in str(model.prompts)
    source=world[0].get(f'/api/v1/sessions/{sid}/attachments/{item["id"]}/source',
        params={'version':ref['source_hash'],'attempt_id':ref['attempt_id'],'generation_id':ref['generation_id']})
    assert source.status_code==200 and source.json()['units'][0]['text']=='OLD retained evidence'
    other=world[0].post('/api/v1/sessions',json={}).json()['id']
    assert world[0].get(f'/api/v1/sessions/{other}/attachments/{item["id"]}/source',
        params={'version':ref['source_hash'],'attempt_id':ref['attempt_id'],'generation_id':ref['generation_id']}).status_code==404
    # Request conflicts happen before changed scope/config or expiration checks.
    conflict=world[0].post(f'/api/v1/sessions/{sid}/questions',json={**payload,'attachment_ids':[str(uuid4())]})
    assert conflict.status_code==409 and conflict.json()['code']=='request_conflict'


def test_expired_original_keeps_snapshot_and_history_but_never_claims_reread(world):
    sid,items=uploaded(world)
    rid,_=submit(world,sid=sid,attachments=items)
    world[0].portal.call(execute,world,rid,FakeModels(),Mock(side_effect=AssertionError('no KB')))
    old=world[0].get('/api/v1/runs/'+rid).json()
    with Session(world[2]) as db,db.begin():
        db.get(Attachment,UUID(items[0]['id'])).expires_at=service.now()-timedelta(seconds=1)
    assert world[0].get(f'/api/v1/sessions/{sid}/attachments/{items[0]["id"]}/source',params={'version':items[0]['source_hash']}).status_code==410
    fresh=world[0].post(f'/api/v1/sessions/{sid}/questions',json={'request_id':str(uuid4()),'question':'read','attachment_ids':[items[0]['id']]})
    assert fresh.status_code==410
    new,_=submit(world,sid=sid,question='请重新读原文件并总结整份内容')
    model=FakeModels()
    world[0].portal.call(execute,world,new,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+new).json()
    assert result['run_state']=='succeeded' and model.generated==0
    assert '未重新读取' in result['content'] and '重新上传' in result['content']
    assert world[0].get('/api/v1/runs/'+rid).json()==old
    assert world[0].get('/api/v1/runs/'+rid+'/context').json()['included'][0]['actual_text']==old['source_references'][0]['actual_text']


@pytest.mark.parametrize('status',['partially_ready','no_text_content','expired','failed'])
def test_status_changes_after_submit_are_honest(world,status,monkeypatch):
    sid,items=uploaded(world,ready=False)
    rid,_=submit(world,sid=sid,attachments=items)
    if status=='partially_ready':
        parse_attachment(world,items[0]['id'],output=parsed('visible partial',partial=True),monkeypatch=monkeypatch)
    elif status=='no_text_content':
        parse_attachment(world,items[0]['id'],output=parsed('',empty=True),monkeypatch=monkeypatch)
    else:
        with Session(world[2]) as db,db.begin():
            item=db.get(Attachment,UUID(items[0]['id']))
            if status=='expired':item.expires_at=service.now()-timedelta(seconds=1)
            else:
                item.parse_status='failed'
                db.get(AttachmentGeneration,item.current_generation_id).status='failed'
    model=FakeModels()
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    if status=='partially_ready':
        assert model.generated==1 and '只取得或采用部分内容' in result['content']
        assert not result['turn_context']['coverage']['complete']
    else:
        assert model.generated==0 and '没有取得' in result['content']
        if status=='no_text_content':assert '已完成识别，未发现可提取文字' in result['content']


def test_caller_caps_deadline_at_sixty_and_rejects_returned_identity_change(world,monkeypatch):
    sid,items=uploaded(world)
    rid,_=submit(world,sid=sid,attachments=items)
    world[4].attachment_wait_timeout_seconds=100
    real_collect=attachments.collect_attachment_context
    captured=[]
    async def forged(**kwargs):
        captured.append(kwargs['deadline']-time.monotonic())
        result=await real_collect(**kwargs)
        result.candidates[0].generation_id=uuid4()
        return result
    monkeypatch.setattr(attachments,'collect_attachment_context',forged)
    model=FakeModels()
    world[0].portal.call(execute,world,rid,model,Mock(side_effect=AssertionError('no KB')))
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert len(captured)==1 and 59<captured[0]<=60
    assert result['run_state']=='failed' and result['error']['code']=='attachment_identity_changed'
    assert model.generated==0 and result['turn_context']['state']=='pending'
