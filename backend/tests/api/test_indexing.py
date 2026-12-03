"""Index seam tests: real business API, persisted tasks, fake external providers."""
from support.indexing import Embedding, Store, configured, confirmed, run, state
from app.worker.delivery import CeleryPublisher
from datetime import UTC, datetime
from uuid import UUID, uuid4
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkConfirmation
from app.modules.indexing.models import ChunkIndex
from app.modules.tasks.models import TaskOutbox, TaskStep
from app.modules.documents.models import Document
from app.modules.indexing.policy import input_tokens
from app.modules.indexing.runner import IndexRunner
from app.modules.indexing.service import backfill, eligible_records
from app.modules.tasks.durable import claim_step, Dispatcher
from support.review import world, reviewed, check, confirmation, save


def test_confirmation_transaction_and_duplicate_delivery(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path)
    payload=confirmation(check(world,chunk),True)
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=payload).status_code==200
    with Session(world[2])as session:
        assert len(session.scalars(select(ChunkIndex)).all())==1
        assert len(session.scalars(select(TaskOutbox).where(TaskOutbox.step_id==sid)).all())==1
    e,v=Embedding(),Store();epoch=run(world,sid,e,v)
    assert state(world,chunk)['status']=='ready' and state(world,chunk)['searchable']
    assert claim_step(world[2],sid,'late-duplicate',60)is None
    IndexRunner(world[2],world[4],e,v).run(sid,'index-test',epoch)
    assert e.calls==1 and v.writes==1
    summary=world[0].get('/api/v1/documents/'+doc['id']+'/indexing').json()
    assert summary['ready']==summary['searchable']==1
    assert world[0].get('/api/v1/tasks/'+doc['task']['id']+'/timeline').status_code==200

def test_write_success_verify_failure_retains_vector_and_old_active(world,tmp_path):
    _,chunk,sid=confirmed(world,tmp_path);e,v=Embedding(),Store();run(world,sid,e,v)
    old=state(world,chunk)['active_revision_id']
    new=save(world,chunk,'新版运费政策已经变更，修改规则需要重新审核并索引。').json()['chunk']
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,new),True)).status_code==200
    with Session(world[2])as session:sid=session.scalar(select(ChunkIndex.step_id).where(ChunkIndex.revision_id==UUID(new['revision_id'])))
    v.fail=True;run(world,sid,e,v)
    current=state(world,chunk)
    assert current['status']=='retry_wait' and current['active_revision_id']==old and current['searchable']
    assert e.calls==2
    v.fail=False;run(world,sid,e,v)
    assert e.calls==2 and state(world,chunk)['active_revision_id']==new['revision_id']

def test_new_draft_does_not_revoke_confirmation_and_disable_is_independent(world,tmp_path):
    _,chunk,sid=confirmed(world,tmp_path)
    new=save(world,chunk,'这是尚未确认的新草稿，不能撤销上一个确认目标的索引。').json()['chunk']
    assert world[0].patch('/api/v1/chunks/'+chunk['id']+'/enabled',json={'enabled':False,'expected_toggle_version':1}).status_code==200
    run(world,sid,Embedding(),Store())
    s=state(world,chunk);assert s['status']=='ready' and not s['searchable'] and not s['enabled']
    assert s['active_revision_id']==chunk['revision_id']!=new['revision_id']
    assert world[0].patch('/api/v1/chunks/'+chunk['id']+'/enabled',json={'enabled':True,'expected_toggle_version':2}).status_code==200
    assert state(world,chunk)['searchable']

def test_later_confirmation_fences_delayed_old_worker(world,tmp_path):
    _,chunk,sid=confirmed(world,tmp_path);e,v=Embedding(),Store()
    def change_target():
        new=save(world,chunk,'已经确认更新的运费政策，旧的任务不能在之后切换生效版本。').json()['chunk']
        assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,new),True)).status_code==200
    v.after_write=change_target
    run(world,sid,e,v)
    with Session(world[2])as session:
        item=session.scalar(select(ChunkIndex).where(ChunkIndex.step_id==sid))
        assert item.status=='cancelled' and session.get(Chunk,item.chunk_id).active_index_id is None

def test_config_change_fences_jobs_and_pg_postfilter_rejects_unselected_or_deleted(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path);run(world,sid,Embedding(),Store())
    with Session(world[2])as session:
        i=session.scalar(select(ChunkIndex));d=session.get(Document,UUID(doc['id']))
        assert eligible_records(session,[i.id],[d.knowledge_base_id],world[4])
        assert not eligible_records(session,[i.id],[uuid4()],world[4])
        world[4].embedding_model_name='other-model'
        assert not eligible_records(session,[i.id],[d.knowledge_base_id],world[4])
    assert state(world,chunk)['status']=='configuration_changed'
    assert world[0].delete('/api/v1/documents/'+doc['id']).status_code==204
    assert world[0].get('/api/v1/chunks/'+chunk['id']+'/indexing').status_code==404

def test_failed_retry_is_explicit_idempotent_and_keeps_successful_embedding(world,tmp_path):
    _,chunk,sid=confirmed(world,tmp_path);e,v=Embedding(),Store();v.fail=True
    for _ in range(4):run(world,sid,e,v)
    s=state(world,chunk);assert s['status']=='failed' and s['can_retry'] and e.calls==1
    url='/api/v1/chunks/'+chunk['id']+'/indexing/retry'
    assert world[0].post(url,json={'index_id':str(uuid4())}).status_code==409
    assert world[0].post(url,json={'index_id':s['index_id']}).status_code==200
    assert world[0].post(url,json={'index_id':s['index_id']}).status_code==409
    v.fail=False;run(world,sid,e,v)
    assert state(world,chunk)['searchable'] and e.calls==1

def test_unknown_tokenizer_and_exact_limit_block_before_confirm(world,tmp_path):
    _,_,chunk=reviewed(world);s=configured(world,tmp_path)
    count=input_tokens(chunk['content'],s)
    s.embedding_model_max_tokens=count-1
    row=check(world,chunk);assert row['check']['blocker_count']==1
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(row,True)).status_code==422
    s.embedding_model_max_tokens=count;s.embedding_tokenizer_sha256='0'*64
    assert any(i['code']=='index_configuration' for i in check(world,chunk)['check']['checks'])

def test_backfill_is_idempotent_and_never_silently_approves_legacy_reports(world,tmp_path):
    _,_,chunk=reviewed(world)
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,chunk),True)).status_code==200
    configured(world,tmp_path)
    assert backfill(world[2],world[4])==0
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,chunk),True)).status_code==200
    with Session(world[2])as session,session.begin():
        i=session.scalar(select(ChunkIndex));sid=i.step_id
        session.execute(TaskOutbox.__table__.delete().where(TaskOutbox.step_id==sid));session.delete(i);session.flush();session.delete(session.get(TaskStep,sid))
    assert backfill(world[2],world[4])==1 and backfill(world[2],world[4])==0

def test_dispatch_uses_index_task_without_overwriting_parser_state(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path)
    class Broker:
        calls=[]
        def send_task(self,name,**kwargs):self.calls.append(name)
    broker=Broker();d=Dispatcher(world[4],CeleryPublisher(broker))
    try:d.tick()
    finally:d.close()
    assert 'wenyuan.index_chunk'in broker.calls
    assert world[0].get('/api/v1/tasks/'+doc['task']['id']).json()['status']=='awaiting_review'


def test_document_review_summary_tracks_current_draft_without_revoking_old_index(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path)
    url='/api/v1/documents/'+doc['id']+'/indexing'
    summary=world[0].get(url).json()
    assert summary['confirmed']==1 and summary['pending_review']==0
    run(world,sid,Embedding(),Store())
    summary=world[0].get(url).json()
    assert summary['pending_review']==0 and summary['ready']==summary['searchable']==1
    new=save(world,chunk,'最新运费政策仍待审核，旧版继续供用户检索。').json()['chunk']
    summary=world[0].get(url).json()
    assert summary['pending_review']==1 and summary['confirmed']==summary['ready']==summary['searchable']==1
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,new),True)).status_code==200
    summary=world[0].get(url).json()
    assert summary['pending_review']==0 and summary['pending']==1 and summary['ready']==0
    assert world[0].get('/api/v1/tasks/'+doc['task']['id']).json()['status']=='awaiting_review'


def test_crash_after_vector_write_replays_same_identity_without_reembedding(world,tmp_path,monkeypatch):
    from contextlib import contextmanager
    _,chunk,sid=confirmed(world,tmp_path);e,v=Embedding(),Store()
    runner=IndexRunner(world[2],world[4],e,v);original=runner.locked;crashed=False
    @contextmanager
    def crash_once(*args):
        nonlocal crashed
        if v.writes and not crashed:
            crashed=True;raise RuntimeError('simulated transaction failure')
        with original(*args)as value:yield value
    monkeypatch.setattr(runner,'locked',crash_once)
    with Session(world[2])as session,session.begin():
        session.execute(update(TaskOutbox).where(TaskOutbox.step_id==sid).values(published_at=datetime.now(UTC)))
    epoch=claim_step(world[2],sid,'crash',60);runner.run(sid,'crash',epoch)
    assert not state(world,chunk)['searchable'] and e.calls==1 and len(v.rows)==1
    run(world,sid,e,v)
    assert state(world,chunk)['searchable'] and e.calls==1 and len(v.rows)==1 and v.writes==2

def test_partial_document_keeps_success_and_reports_failure_separately(world,tmp_path):
    doc,first,sid=confirmed(world,tmp_path,text='配送规则：订单满一百美元免运费。'*160)
    page=world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json();second=page['items'][1]
    assert world[0].post('/api/v1/chunks/'+second['id']+'/confirm',json=confirmation(check(world,second),True)).status_code==200
    e,v=Embedding(),Store();run(world,sid,e,v)
    with Session(world[2])as session:other=session.scalar(select(ChunkIndex.step_id).where(ChunkIndex.chunk_id==UUID(second['id'])))
    v.fail=True
    for _ in range(4):run(world,other,e,v)
    summary=world[0].get('/api/v1/documents/'+doc['id']+'/indexing').json()
    assert summary['status']=='partial' and summary['ready']==summary['failed']==summary['searchable']==1


def test_reverting_configuration_requires_new_confirmation_target(world,tmp_path):
    _,chunk,sid=confirmed(world,tmp_path)
    settings=world[4];original=settings.embedding_model_base_url
    for endpoint in ['https://second-model.test/v1',original]:
        settings.embedding_model_base_url=endpoint
        response=world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,chunk),True))
        assert response.status_code==200,response.text
    with Session(world[2])as session:
        approvals=session.scalars(select(ChunkConfirmation).order_by(ChunkConfirmation.version)).all()
        assert [a.version for a in approvals]==[1,2,3]
        assert len(session.scalars(select(ChunkIndex)).all())==3
    e,v=Embedding(),Store();run(world,sid,e,v)
    assert not state(world,chunk)['searchable']
    with Session(world[2])as session:
        assert session.scalar(select(ChunkIndex).where(ChunkIndex.step_id==sid)).status=='cancelled'
