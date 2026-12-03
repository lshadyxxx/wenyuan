"""PostgreSQL races and migration use disposable schemas only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime,timedelta
from uuid import UUID
from sqlalchemy import select,update
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk
from app.modules.indexing.models import ChunkIndex
from app.modules.tasks.models import TaskStep, TaskOutbox
from app.modules.tasks.durable import claim_step,Dispatcher
from app.modules.indexing.runner import IndexRunner
from support.generations_postgres import world
from support.chat35_migration_baseline import migration_baseline
from support.indexing import confirmed,configured,Embedding,Store,run,state
from support.review import reviewed,check,confirmation

def test_two_confirmations_create_one_index_and_outbox(world,tmp_path):
    _,_,chunk=reviewed(world);configured(world,tmp_path)
    payload=confirmation(check(world,chunk),True);url='/api/v1/chunks/'+chunk['id']+'/confirm'
    with ThreadPoolExecutor(max_workers=2)as pool:responses=list(pool.map(lambda _:world[0].post(url,json=payload),range(2)))
    assert [r.status_code for r in responses]==[200,200]
    with Session(world[2])as session:
        indexes=session.scalars(select(ChunkIndex)).all();assert len(indexes)==1
        assert len(session.scalars(select(TaskOutbox).where(TaskOutbox.step_id==indexes[0].step_id)).all())==1

def test_expired_worker_cannot_activate_after_recovery(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path)
    with Session(world[2])as session,session.begin():session.execute(update(TaskOutbox).where(TaskOutbox.step_id==sid).values(published_at=datetime.now(UTC)))
    epoch=claim_step(world[2],sid,'dead',60)
    with Session(world[2])as session,session.begin():session.get(TaskStep,sid).lease_until=datetime.now(UTC)-timedelta(seconds=1)
    d=Dispatcher(world[4],None)
    try:d.recover()
    finally:d.close()
    e,v=Embedding(),Store();IndexRunner(world[2],world[4],e,v).run(sid,'dead',epoch)
    assert e.calls==0 and not state(world,chunk)['searchable']
    run(world,sid,e,v);assert state(world,chunk)['searchable']
    assert world[0].get('/api/v1/tasks/'+doc['task']['id']).json()['status']=='awaiting_review'

def test_delete_during_milvus_write_revokes_late_activation(world,tmp_path):
    doc,chunk,sid=confirmed(world,tmp_path);v=Store()
    def remove():assert world[0].delete('/api/v1/documents/'+doc['id']).status_code==204
    v.after_write=remove;run(world,sid,Embedding(),v)
    with Session(world[2])as session:
        assert session.get(Chunk,UUID(chunk['id'])).active_revision_id is None
        assert session.scalar(select(ChunkIndex)).status=='cancelled'

def test_migration_preserves_body_confirmed_and_disabled(migration_baseline):
    old = migration_baseline('0007_chunk_review', enabled=False, confirmed=True)
    old.upgrade_preserving_records()
    with old.client() as client:
        response = client.get('/api/v1/chunks/' + str(old.ids['child']))
        assert response.status_code == 200, response.text
        current = response.json()
        assert current['id'] == str(old.ids['child'])
        assert current['content'] == '退货规则：商品签收后七天内可申请退货。'
        assert current['confirmed_revision_id'] == current['revision_id'] == str(old.ids['child_revision'])
        assert not current['enabled'] and not current['searchable']
