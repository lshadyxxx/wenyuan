import asyncio
import hashlib
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4
import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.errors import ApiError
from app.modules.attachments import service
from app.modules.attachments.models import Attachment, AttachmentAttempt, AttachmentGeneration, AttachmentArtifact
from app.modules.attachments.runner import AttachmentRunner
from app.modules.tasks.models import TaskStep, TaskOutbox, TaskStage
from app.modules.tasks.durable import claim_step, Dispatcher
from unit.chat_attachments.attachment_support import upload, run, parsed


def selected(world, files=None, **options):
    result, _ = upload(world, files, **options)
    assert result.status_code == 202, result.text
    items = result.json()['items']
    assert all(i['attachment'] for i in items), items
    return [i['attachment'] for i in items]


class Publisher:
    def __init__(self):
        self.sent, self.fail = [], False
    def publish(self, name, step_id, event_id):
        self.sent.append((name, step_id, event_id))
        if self.fail:
            raise OSError('uncertain broker publish')


def test_duplicate_outbox_expired_lease_and_fencing(world):
    item, = selected(world)
    _, store, engine, _, settings, _ = world
    broker = Publisher()
    dispatcher = Dispatcher(settings,broker)
    try:
        broker.fail = True
        assert dispatcher.tick() == 0
        with Session(engine) as db,db.begin():
            event = db.scalar(select(TaskOutbox))
            assert event.published_at is None and event.attempts == 1
            event.available_at=datetime.now(UTC)-timedelta(seconds=1)
        broker.fail = False
        assert dispatcher.tick() == 1
        assert broker.sent[0][:2] == broker.sent[1][:2]
        assert broker.sent[1][0] == 'wenyuan.parse_attachment'
        step_id = UUID(broker.sent[1][1])
        first = claim_step(engine, step_id, 'dead', 60)
        assert first and claim_step(engine, step_id, 'duplicate', 60) is None
        with Session(engine) as db,db.begin():
            db.get(TaskStep,step_id).lease_until=datetime.now(UTC)-timedelta(seconds=1)
        assert dispatcher.recover() == 1
        second = claim_step(engine, step_id, 'replacement', 60)
        assert second > first
        AttachmentRunner(engine,settings,store).run(step_id,'dead',first)
        with Session(engine) as db:
            assert db.get(Attachment,UUID(item['id'])).parse_status=='queued'
        AttachmentRunner(engine,settings,store).run(step_id,'replacement',second)
        with Session(engine) as db:
            assert db.get(Attachment,UUID(item['id'])).parse_status=='ready'
            assert any(row.status=='interrupted' for row in db.scalars(select(TaskStage)))
        assert claim_step(engine,step_id,'late-duplicate',60) is None
    finally:
        dispatcher.close()


def test_same_batch_markdown_resource_bound_with_exact_frozen_url(world,monkeypatch):
    image=BytesIO()
    Image.new('RGB',(80,80),'blue').save(image,format='PNG')
    markdown=b'# Source\n![picture](../pictures/pic.png)\n'
    items=selected(world,[('source.md',markdown),('pic.png',image.getvalue())],manifest={'request_id':str(uuid4()),'client_ids':[str(uuid4()),str(uuid4())],'mineru_mode':'vlm'})
    md=items[0]
    run(world,md['id'])
    client,store,engine,sid,*_=world
    base=f'/api/v1/sessions/{sid}/attachments/{md["id"]}'
    source=client.get(base+'/source?version='+md['source_hash'])
    assert source.status_code==200,source.text
    resource,=source.json()['resources']
    assert resource['state']=='stored' and resource['reference'].startswith('resource://')
    assert resource['sha256']==hashlib.sha256(image.getvalue()).hexdigest()
    assert resource['media_type']=='image/png'
    assert f'attempt_id={md["attempt_id"]}' in resource['url'] and f'generation_id={md["generation_id"]}' in resource['url']
    assert client.get(resource['url']).content==image.getvalue()
    assert client.get(resource['url'].replace(md['generation_id'],str(uuid4()))).status_code==409
    with Session(engine) as db:
        row=db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.kind=='resource'))
        store.objects[row.object_key]=b'changed'
    assert client.get(resource['url']).status_code==409


def test_collect_shared_deadline_ready_content_locator_and_no_lock_during_wait(world,monkeypatch):
    first,second,third=selected(world,[('one.txt',b'one'),('two.txt',b'two'),('three.txt',b'three')])
    run(world,first['id'])
    _,store,_,sid,settings,app=world
    monkeypatch.setattr('app.integrations.minio.MinioObjectStore',lambda _:store)
    events=[]
    async def collect():
        async def cancel():return False
        async def progress(event):
            events.append(event)
            # Waiting holds no session lock or open transaction across callbacks.
            async with app.state.session_factory() as db:
                await service.get_session(db,sid,lock=True)
        return await service.collect_attachment_context(factory=app.state.session_factory, settings=settings, sid=sid, attachment_ids=[UUID(i['id']) for i in [first,second,third]],deadline=time.monotonic()+.25,cancel_check=cancel,on_progress=progress)
    result=asyncio.run(collect(),loop_factory=asyncio.SelectorEventLoop)
    assert result.waited_seconds < .75
    assert len(result.candidates)==1 and len(result.skipped)==2
    candidate=result.candidates[0]
    assert candidate.text=='one' and candidate.source_locations[0]['locator']['kind']=='line'
    assert candidate.content_hash==hashlib.sha256(b'one').hexdigest()
    assert {v.reason for v in result.skipped}=={'attachment_timeout'}
    assert events[0].waiting and not events[-1].waiting


def test_collect_freezes_historical_attempt_and_cancel_only_stops_reader(world,monkeypatch):
    item,=selected(world)
    run(world,item['id'],output=parsed('old immutable text',partial=True),monkeypatch=monkeypatch)
    client,store,engine,sid,settings,app=world
    base=f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    assert client.post(base+'/retry',json={'request_id':str(uuid4()),'expected_attempt_id':item['attempt_id']}).status_code==202
    run(world,item['id'],output=parsed('new current text'),monkeypatch=monkeypatch)
    monkeypatch.setattr('app.integrations.minio.MinioObjectStore',lambda _:store)
    async def collect(cancelled=False):
        async def cancel():return cancelled
        return await service.collect_attachment_context(factory=app.state.session_factory,settings=settings,sid=sid,attachment_ids=[UUID(item['id'])],deadline=time.monotonic()+1,cancel_check=cancel,expected_attempt_ids={UUID(item['id']):UUID(item['attempt_id'])})
    result=asyncio.run(collect(),loop_factory=asyncio.SelectorEventLoop)
    assert result.candidates[0].text=='old immutable text'
    assert str(result.candidates[0].attempt_id)==item['attempt_id']
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(collect(True),loop_factory=asyncio.SelectorEventLoop)
    with Session(engine) as db:
        assert all(s.status=='completed' for s in db.scalars(select(TaskStep)))
        assert db.get(Attachment,UUID(item['id'])).parse_status=='ready'


def test_scope_rejects_failed_empty_expired_and_other_session(world,monkeypatch):
    item,=selected(world)
    _,_,engine,sid,_,app=world
    async def validate():
        async with app.state.session_factory() as db:
            result=await service.validate_attachment_scope(db,sid,[UUID(item['id']),UUID(item['id'])])
            assert len(result)==1
            assert db.in_transaction()
    asyncio.run(validate(),loop_factory=asyncio.SelectorEventLoop)
    for state in ['failed','no_text_content']:
        with Session(engine) as db,db.begin():db.get(Attachment,UUID(item['id'])).parse_status=state
        with pytest.raises(ApiError) as error:asyncio.run(validate(),loop_factory=asyncio.SelectorEventLoop)
        assert error.value.status_code==422
    with Session(engine) as db,db.begin():db.get(Attachment,UUID(item['id'])).expires_at=datetime.now(UTC)-timedelta(seconds=1)
    with pytest.raises(ApiError) as error:asyncio.run(validate(),loop_factory=asyncio.SelectorEventLoop)
    assert error.value.status_code==410


def test_session_delete_fences_parser_and_cleanup_preserves_messages(world):
    item,=selected(world)
    _,store,engine,sid,settings,app=world
    with Session(engine) as db:
        step=db.scalar(select(TaskStep)).id
    epoch=claim_step(engine,step,'old',60)
    async def delete():
        from app.modules.conversations.service import delete_session
        async with app.state.session_factory() as db:await delete_session(db,sid)
    asyncio.run(delete(),loop_factory=asyncio.SelectorEventLoop)
    AttachmentRunner(engine,settings,store).run(step,'old',epoch)
    with Session(engine) as db:
        assert db.get(TaskStep,step).status=='cancelled'
        assert db.get(Attachment,UUID(item['id'])).parse_status=='deleted'
    from app.modules.attachments.lifecycle import cleanup
    assert cleanup(engine,store)==1 and not store.objects
    assert world[0].get(f'/api/v1/sessions/{sid}/attachments').status_code==404

def test_collection_does_not_switch_pending_attempt_after_retry(world,monkeypatch):
    item,=selected(world)
    _,store,engine,sid,settings,app=world
    monkeypatch.setattr('app.integrations.minio.MinioObjectStore',lambda _:store)
    changed=False
    async def collect():
        async def cancel():return False
        async def progress(event):
            nonlocal changed
            if changed:return
            changed=True
            # Commit a failed old attempt and a completed replacement between polls.
            # The submitted read must keep observing the old generation.
            async with app.state.session_factory() as db:
                attachment=await db.get(Attachment,UUID(item['id']))
                old=await db.get(AttachmentGeneration,UUID(item['generation_id']))
                old.status='failed';attachment.parse_status='failed'
                previous=await db.get(AttachmentAttempt,UUID(item['attempt_id']))
                await service.new_attempt(db,attachment,uuid4(),settings,previous=previous)
                await db.commit()
            await asyncio.to_thread(run,world,item['id'])
        return await service.collect_attachment_context(factory=app.state.session_factory,settings=settings,sid=sid,attachment_ids=[UUID(item['id'])],deadline=time.monotonic()+5,cancel_check=cancel,on_progress=progress)
    result=asyncio.run(collect(),loop_factory=asyncio.SelectorEventLoop)
    assert result.candidates==[]
    assert result.skipped[0].reason=='failed'
    with Session(engine) as db:assert db.get(Attachment,UUID(item['id'])).parse_status=='ready'


def test_cancel_callback_failure_stops_wait_without_touching_task(world,monkeypatch):
    item,=selected(world)
    _,store,engine,sid,settings,app=world
    monkeypatch.setattr('app.integrations.minio.MinioObjectStore',lambda _:store)
    async def collect():
        async def cancel():raise RuntimeError('QA lease lost')
        return await service.collect_attachment_context(factory=app.state.session_factory,settings=settings,sid=sid,attachment_ids=[UUID(item['id'])],deadline=time.monotonic()+60,cancel_check=cancel)
    with pytest.raises(RuntimeError,match='QA lease lost'):asyncio.run(collect(),loop_factory=asyncio.SelectorEventLoop)
    with Session(engine) as db:
        assert db.get(Attachment,UUID(item['id'])).parse_status=='queued'
        assert db.scalar(select(TaskStep)).status=='pending'


def test_new_batch_markdown_binds_idempotently_reused_image(world):
    image=BytesIO();Image.new('RGB',(80,80),'blue').save(image,format='PNG')
    cid=str(uuid4())
    first=selected(world,[('pic.png',image.getvalue())],manifest={'request_id':str(uuid4()),'client_ids':[cid],'mineru_mode':'vlm'})[0]
    second=selected(world,[('source.md',b'# Text'+bytes([10])+b'![image](pic.png)'),('pic.png',image.getvalue())],manifest={'request_id':str(uuid4()),'client_ids':[str(uuid4()),cid],'mineru_mode':'vlm'})
    assert second[1]['id']==first['id']
    run(world,second[0]['id'])
    base=f'/api/v1/sessions/{world[3]}/attachments/{second[0]["id"]}'
    source=world[0].get(base+'/source?version='+second[0]['source_hash'])
    assert source.status_code==200,source.text
    resource,=source.json()['resources']
    assert resource['state']=='stored'
    assert world[0].get(resource['url']).content==image.getvalue()


def test_recovery_replays_saved_output_without_reparsing(world,monkeypatch):
    from app.core.parsing_errors import ParserError
    world[4].parser_retry_limit=1
    item,=selected(world)
    calls=[]
    def parse(*args):
        calls.append('parsed')
        return parsed('saved evidence')
    monkeypatch.setattr('app.processing.engines.local.parse_local',parse)
    original=AttachmentRunner.build
    attempts=[]
    def build(runner,*args):
        attempts.append('build')
        if len(attempts)==1:raise ParserError('parser_step_unavailable','controlled retry',True)
        return original(runner,*args)
    monkeypatch.setattr(AttachmentRunner,'build',build)
    run(world,item['id'])
    with Session(world[2]) as db,db.begin():
        row=db.get(Attachment,UUID(item['id']))
        assert row.parse_status=='parsing'
        assert db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.name=='__parsed_output.json')) is not None
        for event in db.scalars(select(TaskOutbox)):event.available_at=datetime.now(UTC)-timedelta(seconds=1)
    run(world,item['id'])
    assert calls==['parsed'] and len(attempts)==2
    with Session(world[2]) as db:assert db.get(Attachment,UUID(item['id'])).parse_status=='ready'
