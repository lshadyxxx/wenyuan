"""Q2 real PG transaction evidence in a disposable database, controlled model only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import time
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.attachments.models import Attachment
from app.modules.conversations.models import Message
from app.modules.qa import service, turn_context
from app.modules.qa.executor import Execution, Executor, LostLease
from api.chat_context.context_support import application, uploaded, submit, parse_attachment
from app.modules.qa.models import RunEvent
from support.qa import FakeModels, ready, execute


@pytest.fixture
def world(monkeypatch):
    if os.environ.get('WENYUAN_TEST_POSTGRES')!='1':
        pytest.skip('WENYUAN_TEST_POSTGRES=1 enables disposable PostgreSQL context tests')
    base=Settings()
    url=make_url(os.environ.get('WENYUAN_CHAT_CONTEXT_POSTGRES_URL',base.database_url))
    name='chat35_q2_'+uuid4().hex
    admin=create_engine(url,isolation_level='AUTOCOMMIT',connect_args={'connect_timeout':3})
    with admin.connect() as conn:conn.execute(text(f'CREATE DATABASE "{name}"'))
    scoped=url.set(database=name).render_as_string(hide_password=False)
    engine=create_engine(scoped)
    settings=Settings(_env_file=None,database_url=scoped,attachment_enabled=True,attachment_wait_timeout_seconds=.1,
        qa_executor_enabled=False,outbox_dispatch_enabled=False,indexing_enabled=False,parser_retry_limit=0,
        chat_model_base_url='https://controlled.invalid/v1',chat_model_name='controlled',chat_model_api_key='test',
        mineru_base_url='https://fixture.invalid',mineru_api_key='test',redis_url='redis://127.0.0.1:1/0')
    try:
        backend=Path(__file__).resolve().parents[2]
        result=subprocess.run([sys.executable,'-m','alembic','upgrade','head'],cwd=backend,
            env={**os.environ,'DATABASE_URL':scoped,'PYTHONPATH':str(backend)},capture_output=True,text=True)
        assert result.returncode==0,result.stderr
        with application(settings,engine) as value:
            monkeypatch.setattr('app.integrations.minio.MinioObjectStore',lambda _:value[1])
            yield value
    finally:
        engine.dispose()
        with admin.connect() as conn:conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


class AuditModel(FakeModels):
    def __init__(self,world,rid,plain=False):
        super().__init__()
        self.world,self.rid=world,UUID(rid)
        if plain:self.output='Hello.'
    async def stream(self,messages):
        with Session(self.world[2]) as db:
            record=db.get(Message,self.rid).turn_context
            assert record['state']=='frozen'
            assert record['prompt_messages']==turn_context.logical_messages(messages)
            assert record['coverage']['prompt_messages_sha256']==turn_context.messages_hash(record['prompt_messages'])
        async for part in super().stream(messages):yield part


@pytest.mark.parametrize('mode',['plain','knowledge_base','attachment','combined'])
def test_pg_four_modes_exact_committed_model_messages(world,tmp_path,mode):
    has_kb=mode in ('knowledge_base','combined')
    has_file=mode in ('attachment','combined')
    if has_kb:_,_,_,search=ready(world,tmp_path)
    else:search=Mock(side_effect=AssertionError('no search'))
    sid,items=uploaded(world) if has_file else (None,[])
    rid,_=submit(world,sid=sid,attachments=items,kbs=[world[3]] if has_kb else [])
    model=AuditModel(world,rid,plain=mode=='plain')
    if not has_kb:
        for name in ('embed','rewrite','rerank'):setattr(model,name,Mock(side_effect=AssertionError('no '+name)))
    world[0].portal.call(execute,world,rid,model,search)
    result=world[0].get('/api/v1/runs/'+rid).json()
    assert result['run_state']=='succeeded',result
    assert result['turn_context']['included']==result['source_references']
    assert len(result['source_references'])==int(has_kb)+int(has_file)
    assert world[0].get(f'/api/v1/runs/{rid}/context').json()==result['turn_context']
    if not has_kb:
        search.assert_not_called()
        for name in ('embed','rewrite','rerank'):getattr(model,name).assert_not_called()


def test_pg_identical_submit_and_retry_are_serialized_and_keep_frozen_selection(world):
    sid,items=uploaded(world)
    rid,payload=submit(world,sid=sid,attachments=items)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:world[0].post(f'/api/v1/sessions/{sid}/questions',json=payload),range(2)))
    assert [result.status_code for result in results]==[202,202]
    assert all(result.json()['assistant_message']['id']==rid for result in results)
    old=world[0].post(f'/api/v1/runs/{rid}/stop').json()
    request={'request_id':str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:world[0].post(f'/api/v1/runs/{rid}/retry',json=request),range(2)))
    assert [result.status_code for result in results]==[202,202]
    assert results[0].json()==results[1].json()
    new=results[0].json()['assistant_message']
    assert new['execution_context']['attachment_selections']==old['execution_context']['attachment_selections']
    world[0].portal.call(execute,world,new['id'],AuditModel(world,new['id']),Mock(side_effect=AssertionError('no KB')))
    assert world[0].get('/api/v1/runs/'+new['id']).json()['run_state']=='succeeded'
    with Session(world[2]) as db:
        assert len(db.scalars(select(Message).where(Message.role=='user')).all())==1


def test_pg_wait_cancel_lease_fence_and_attachment_task_untouched(world):
    from app.modules.tasks.models import TaskStep
    sid, items = uploaded(world, ready=False)
    world[4].attachment_wait_timeout_seconds = 60
    world[4].qa_heartbeat_seconds = .1
    rid, _ = submit(world, sid=sid, attachments=items)

    async def run_and_stop():
        executor = Executor(world[0].app.state.session_factory, world[4])
        _, epoch = await executor.claim()
        async with executor.factory() as db:
            before = (await db.get(Message, UUID(rid))).lease_until
        task = asyncio.create_task(Execution(executor.factory, world[4], UUID(rid), executor.owner, epoch, models=FakeModels()).run())
        try:
            deadline = time.monotonic() + 2
            while True:
                async with executor.factory() as db:
                    message = await db.get(Message, UUID(rid))
                    renewed = message.lease_until > before
                    waiting = message.diagnostics.get('attachment_parsing', {}).get('waiting')
                if renewed and waiting:
                    break
                assert time.monotonic() < deadline, 'heartbeat and collection did not start'
                await asyncio.sleep(.02)
            async with executor.factory() as db:
                await service.stop_run(db, UUID(rid))
            await asyncio.wait_for(task, 2)
            late = Execution(executor.factory, world[4], UUID(rid), executor.owner, epoch, models=FakeModels())
            with pytest.raises(LostLease):
                await late.write('answer_delta', {'delta': 'late forbidden'})
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert executor.factory.kw['bind'].sync_engine.pool.checkedout() == 0

    world[0].portal.call(run_and_stop)
    stopped = world[0].get('/api/v1/runs/' + rid).json()
    assert stopped['run_state'] == 'cancelled' and stopped['source_references'] == []
    with Session(world[2]) as db:
        assert db.scalar(select(TaskStep)).status == 'pending'
        assert db.get(Attachment, UUID(items[0]['id'])).parse_status == 'queued'
    parse_attachment(world, items[0]['id'])
    assert world[0].get('/api/v1/runs/' + rid).json() == stopped
    with Session(world[2]) as db:
        assert db.get(Attachment, UUID(items[0]['id'])).parse_status == 'ready'
        events = list(db.scalars(select(RunEvent).where(RunEvent.run_id == UUID(rid)).order_by(RunEvent.seq)))
        assert [row.seq for row in events] == list(range(1, len(events) + 1))
        assert events[-1].event_type == 'run_finished'
        assert events[-1].data['run_state'] == 'cancelled'
        assert db.get(Message, UUID(rid)).last_seq == events[-1].seq
