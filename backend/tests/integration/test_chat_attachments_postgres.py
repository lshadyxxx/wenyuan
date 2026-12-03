"""Real PostgreSQL and private MinIO; random DB/bucket, no deployed runtime writes."""
import asyncio
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime,timedelta
from pathlib import Path
from uuid import UUID,uuid4
import pytest
from sqlalchemy import create_engine,select,text,func
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.integrations.minio import MinioObjectStore
from app.modules.attachments import service
from app.modules.attachments.models import Attachment,AttachmentAttempt,AttachmentGeneration,AttachmentArtifact
from app.modules.attachments.lifecycle import cleanup
from app.modules.attachments.runner import AttachmentRunner
from app.modules.tasks.models import TaskOutbox,TaskStep
from app.modules.tasks.durable import claim_step,Dispatcher
from app.modules.conversations.models import Message
from unit.chat_attachments.attachment_support import application,upload,run,parsed


@pytest.fixture
def world():
    if os.environ.get('WENYUAN_TEST_ATTACHMENTS_STORAGE')!='1':
        pytest.skip('WENYUAN_TEST_ATTACHMENTS_STORAGE=1 enables disposable DB/bucket tests')
    base=Settings(_env_file=None)
    name='chat35_a1_'+uuid4().hex
    bucket='chat35-a1-'+uuid4().hex
    admin=create_engine(base.database_url,isolation_level='AUTOCOMMIT')
    with admin.connect() as conn:conn.execute(text(f'CREATE DATABASE "{name}"'))
    url=make_url(base.database_url).set(database=name).render_as_string(hide_password=False)
    engine=create_engine(url)
    settings=Settings(_env_file=None,database_url=url,minio_bucket=bucket,attachment_enabled=True,outbox_dispatch_enabled=False,qa_executor_enabled=False,indexing_enabled=False,parser_retry_limit=0)
    store=MinioObjectStore(settings)
    try:
        proc=subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=Path(__file__).resolve().parents[2],env={**os.environ,'DATABASE_URL':url,'PYTHONPATH':str(Path(__file__).resolve().parents[2])},capture_output=True,text=True)
        assert proc.returncode==0,proc.stderr
        assert store.ready()
        with application(settings,engine,store) as value:yield value
    finally:
        for item in store.client.list_objects(bucket,recursive=True):store.client.remove_object(bucket,item.object_name)
        if store.client.bucket_exists(bucket):store.client.remove_bucket(bucket)
        store.close();engine.dispose()
        with admin.connect() as conn:conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def accepted(world):
    result,_=upload(world)
    assert result.status_code==202,result.text
    item=result.json()['items'][0]
    assert item['attachment'],item
    return item['attachment']


def test_real_storage_concurrent_idempotency_and_claim(world):
    files=[('same.txt',b'concurrent real storage')]
    manifest={'request_id':str(uuid4()),'client_ids':[str(uuid4())]}
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:upload(world,files,manifest)[0],range(3)))
    assert all(r.status_code==202 for r in results),[r.text for r in results]
    assert all(r.json()==results[0].json() for r in results)
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(Attachment))==1
        assert db.scalar(select(func.count()).select_from(TaskOutbox))==1
        step=db.scalar(select(TaskStep)).id
    with ThreadPoolExecutor(max_workers=3) as pool:
        claimed=list(pool.map(lambda i:claim_step(world[2],step,f'claim-{i}',60),range(3)))
    assert sum(c is not None for c in claimed)==1
    item=results[0].json()['items'][0]['attachment']
    owner=f'claim-{next(i for i,c in enumerate(claimed) if c is not None)}'
    AttachmentRunner(world[2],world[4],world[1]).run(step,owner,next(c for c in claimed if c is not None))
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    assert world[0].get(base).json()['parse_status']=='ready'
    assert world[0].get(base+'/original?version='+item['source_hash']).content==files[0][1]
    assert world[1].ready()


def test_real_storage_failure_recovery_hash_expiry_and_frozen_text(world,monkeypatch):
    item=accepted(world)
    engine,store=world[2],world[1]
    with Session(engine) as db:step=db.scalar(select(TaskStep)).id
    first=claim_step(engine,step,'lost-worker',60)
    with Session(engine) as db,db.begin():
        db.get(TaskStep,step).lease_until=datetime.now(UTC)-timedelta(seconds=1)
        event=db.scalar(select(TaskOutbox));event.published_at=datetime.now(UTC)-timedelta(seconds=100)
    dispatcher=Dispatcher(world[4],None)
    try:assert dispatcher.recover()==1
    finally:dispatcher.close()
    second=claim_step(engine,step,'replacement',60)
    assert second>first
    AttachmentRunner(engine,world[4],store).run(step,'lost-worker',first)
    AttachmentRunner(engine,world[4],store).run(step,'replacement',second)
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    assert world[0].get(base).json()['parse_status']=='ready'
    with Session(engine) as db:
        artifact=db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.name=='__context.json'))
        key=artifact.object_key
    from io import BytesIO
    store.put_artifact(key,BytesIO(b'corrupt'),7,'application/json')
    assert world[0].get(base+'/source?version='+item['source_hash']).status_code==409
    with Session(engine) as db,db.begin():
        row=db.get(Attachment,UUID(item['id']));row.expires_at=datetime.now(UTC)-timedelta(seconds=1)
        mid=uuid4();db.add(Message(id=mid,session_id=world[3],request_id=uuid4(),role='user',content='question',attachments=[{'content':'frozen real-storage text'}]))
    assert world[0].get(base+'/original?version='+item['source_hash']).status_code==410
    assert cleanup(engine,store)==1 and cleanup(engine,store)==0
    with Session(engine) as db:assert db.get(Message,mid).attachments==[{'content':'frozen real-storage text'}]
    assert list(store.client.list_objects(store.bucket,recursive=True))==[]

def test_real_storage_partial_retry_history_and_session_scope(world,monkeypatch):
    item=accepted(world)
    run(world,item['id'],output=parsed('retained original evidence',partial=True),monkeypatch=monkeypatch)
    client,store,engine,sid,settings,app=world
    base=f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    old=client.get(base).json()
    assert old['parse_status']=='partially_ready' and not old['coverage']['complete']
    payload={'request_id':str(uuid4()),'expected_attempt_id':old['attempt_id']}
    retried=client.post(base+'/retry',json=payload)
    assert retried.status_code==202,retried.text
    run(world,item['id'],output=parsed('new evidence'),monkeypatch=monkeypatch)
    assert client.post(base+'/retry',json=payload).json()==retried.json()
    source=client.get(base+f'/source?version={item["source_hash"]}&attempt_id={old["attempt_id"]}&generation_id={old["generation_id"]}')
    assert source.status_code==200,source.text
    assert source.json()['units'][0]['text']=='retained original evidence'
    other=client.post('/api/v1/sessions',json={'title':'different session'}).json()['id']
    assert client.get(base.replace(str(sid),other)+'/source?version='+item['source_hash']).status_code==404
    assert client.get(base+'/source?version='+'0'*64).status_code==409
    with Session(engine) as db:assert db.scalar(select(func.count()).select_from(AttachmentGeneration))==2
