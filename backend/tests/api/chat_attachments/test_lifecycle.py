import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.attachments import service
from app.modules.attachments.models import Attachment, AttachmentAttempt, AttachmentGeneration, AttachmentArtifact
from app.modules.tasks.models import ProcessingTask, TaskStep, TaskOutbox
from app.modules.tasks.durable import claim_step, Dispatcher
from app.modules.attachments.lifecycle import cleanup
from app.modules.conversations.models import Message
from unit.chat_attachments.attachment_support import upload, run, parsed


def one(world, **kw):
    result, _ = upload(world, **kw)
    assert result.status_code == 202, result.text
    item = result.json()['items'][0]
    assert item['error'] is None, item
    return item['attachment']


def test_upload_idempotency_partial_and_payload_conflict(world):
    files = [('hello.txt',b'Hello source'),('evil.exe',b'x')]
    first, manifest = upload(world, files)
    assert first.status_code == 202
    value = first.json()
    assert value['items'][0]['attachment']['parse_status'] == 'queued'
    assert value['items'][1]['error']['code'] == 'unsupported_format'
    second, _ = upload(world, files, manifest)
    assert second.json() == value
    conflict, _ = upload(world, [('hello.txt',b'changed'),files[1]], manifest)
    assert conflict.status_code == 409
    with Session(world[2]) as db:
        assert db.scalar(select(func.count()).select_from(Attachment)) == 1
        assert db.scalar(select(func.count()).select_from(TaskOutbox)) == 1
        assert db.scalar(select(ProcessingTask)).document_id is None
        from app.modules.documents.models import Document
        from app.modules.knowledge_bases.models import KnowledgeBase
        assert db.scalar(select(func.count()).select_from(Document)) == 0
        assert db.scalar(select(func.count()).select_from(KnowledgeBase)) == 0


def test_real_local_parser_source_head_scope_and_hash(world):
    item = one(world)
    client, store, engine, sid, *_ = world
    run(world,item['id'])
    base = f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    current = client.get(base).json()
    assert current['parse_status'] == 'ready', current
    query = f'?version={item["source_hash"]}&attempt_id={current["attempt_id"]}&generation_id={current["generation_id"]}'
    source = client.get(base+'/source'+query)
    assert source.status_code == 200, source.text
    assert source.json()['units'][0]['text'] == 'Hello source text.'
    get = client.get(base+'/original?version='+item['source_hash'])
    head = client.head(base+'/original?version='+item['source_hash'])
    assert get.content == b'Hello source text.' and head.content == b''
    assert head.headers['content-length'] == str(len(get.content))
    assert head.headers['etag'] == '"'+item['source_hash']+'"'
    other = client.post('/api/v1/sessions',json={'title':'other'}).json()['id']
    assert client.get(base.replace(str(sid),other)).status_code == 404
    assert client.get(base+'/source?version='+'0'*64).status_code == 409
    assert client.get(base+'/source'+query.replace(current['attempt_id'],str(uuid4()))).status_code == 409
    with Session(engine) as db:
        row = db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.name=='__context.json'))
        store.objects[row.object_key] = b'corrupt'
    assert client.get(base+'/source'+query).status_code == 409


def test_partial_retry_is_new_generation_old_source_immutable(world,monkeypatch):
    item = one(world)
    client, _, engine, sid, *_ = world
    run(world,item['id'],output=parsed('Historic evidence',partial=True),monkeypatch=monkeypatch)
    base = f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    old = client.get(base).json()
    assert old['parse_status'] == 'partially_ready' and not old['coverage']['complete']
    payload = {'request_id':str(uuid4()),'expected_attempt_id':old['attempt_id']}
    retried = client.post(base+'/retry',json=payload)
    assert retried.status_code == 202,retried.text
    new = retried.json()
    assert new['attempt_id'] != old['attempt_id'] and new['generation_id'] != old['generation_id']
    assert client.post(base+'/retry',json=payload).json() == new
    assert client.post(base+'/retry',json={**payload,'request_id':str(uuid4())}).status_code == 409
    run(world,item['id'],output=parsed('Replacement evidence'),monkeypatch=monkeypatch)
    historical = client.get(base+f'/source?version={item["source_hash"]}&attempt_id={old["attempt_id"]}&generation_id={old["generation_id"]}')
    assert historical.status_code == 200,historical.text
    assert historical.json()['units'][0]['text'] == 'Historic evidence'
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(AttachmentGeneration)) == 2


def test_no_text_has_no_meaningless_retry(world,monkeypatch):
    item = one(world)
    run(world,item['id'],output=parsed(empty=True),monkeypatch=monkeypatch)
    client, _, _, sid, *_ = world
    base=f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    detail=client.get(base).json()
    assert detail['parse_status']=='no_text_content' and detail['error'] is None
    assert client.post(base+'/retry',json={'request_id':str(uuid4()),'expected_attempt_id':detail['attempt_id']}).status_code==422


def test_expiry_cleanup_preserves_frozen_message(world):
    item=one(world)
    run(world,item['id'])
    client,store,engine,sid,*_=world
    with Session(engine) as db,db.begin():
        aid=UUID(item['id']);row=db.get(Attachment,aid)
        row.expires_at=datetime.now(UTC)-timedelta(seconds=1)
        mid=uuid4()
        db.add(Message(id=mid,session_id=sid,request_id=uuid4(),role='user',content='question',attachments=[{'content':'frozen historical text'}],turn_context={'prompt_messages':[{'role':'user','content':'frozen historical text'}]}))
    base=f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    assert client.get(base+'/original?version='+item['source_hash']).status_code==410
    assert client.get(base).json()['parse_status']=='expired'
    assert cleanup(engine,store)==1 and cleanup(engine,store)==0
    assert not store.objects
    with Session(engine) as db:
        assert db.get(Message,mid).attachments==[{'content':'frozen historical text'}]
        assert db.get(Message,mid).turn_context['prompt_messages'][0]['content']=='frozen historical text'
        assert db.get(Attachment,aid).cleaned_at is not None


def test_disabled_and_storage_single_failure(world):
    world[1].fail_at=1
    result,_=upload(world,[('one.txt',b'one'),('two.txt',b'two')])
    assert result.status_code==202
    items=result.json()['items']
    assert items[0]['error']['code']=='upload_unavailable'
    assert items[1]['attachment']['filename']=='two.txt'
    world[4].attachment_enabled=False
    assert world[0].get(f'/api/v1/sessions/{world[3]}/attachments').status_code==503

def test_html_original_is_inert_for_get_and_head(world):
    item=one(world,files=[('active.html',b'<html><body><script>alert(1)</script><p>visible content</p></body></html>')])
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}/original?version={item["source_hash"]}'
    for method in ['get','head']:
        result=getattr(world[0],method)(base)
        assert result.status_code==200,result.text
        assert result.headers['content-type'].startswith('text/plain')
        assert result.headers['x-content-type-options']=='nosniff'
        assert 'sandbox' in result.headers['content-security-policy']
        assert "default-src 'none'" in result.headers['content-security-policy']
    assert world[0].get(base).content.startswith(b'<html>')


def test_all_failed_is_not_empty_and_marker_only_is_not_ready(world,monkeypatch):
    item=one(world)
    output=parsed(partial=True).model_copy(deep=True)
    output.markdown=''
    output.units=[]
    output.segments=output.segments[1:]
    run(world,item['id'],output=output,monkeypatch=monkeypatch)
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    result=world[0].get(base).json()
    assert result['parse_status']=='failed' and result['error']['code']=='recognition_failed'
    second=one(world,files=[('other.txt',b'other source')])
    marker=parsed('![Original image](images/original.png)')
    run(world,second['id'],output=marker,monkeypatch=monkeypatch)
    assert world[0].get(f'/api/v1/sessions/{world[3]}/attachments/{second["id"]}').json()['parse_status']=='no_text_content'

def test_real_child_empty_output_is_persisted_not_failed(world,monkeypatch):
    from unit.chat_attachments.attachment_support import ControlledEngine
    item=one(world)
    monkeypatch.setattr('app.modules.attachments.runner.get_engine',lambda name,settings,**kw:ControlledEngine(settings,parsed(empty=True)))
    run(world,item['id'])
    with Session(world[2]) as db:
        row=db.get(Attachment,UUID(item['id']))
        assert row.parse_status=='no_text_content' and not row.error
        artifacts=db.scalars(select(AttachmentArtifact).where(AttachmentArtifact.attachment_id==row.id)).all()
        assert {'__parsed_output.json','__context.json','__raw_result.txt'} <= {v.name for v in artifacts}
        assert db.get(AttachmentGeneration,row.current_generation_id).status=='no_text_content'

def test_partial_warning_without_failed_units_cannot_offer_retry(world,monkeypatch):
    item=one(world)
    output=parsed('visible limited text')
    output.warnings=['coverage_limited']
    run(world,item['id'],output=output,monkeypatch=monkeypatch)
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    detail=world[0].get(base).json()
    assert detail['parse_status']=='partially_ready'
    assert world[0].post(base+'/retry',json={'request_id':str(uuid4()),'expected_attempt_id':detail['attempt_id']}).status_code==422


def test_original_hash_fails_before_parser_and_source_missing_returns_503(world):
    item=one(world)
    client,store,engine,sid,*_=world
    with Session(engine) as db:key=db.get(Attachment,UUID(item['id'])).object_key
    store.objects[key]=b'tampered original'
    run(world,item['id'])
    base=f'/api/v1/sessions/{sid}/attachments/{item["id"]}'
    detail=client.get(base).json()
    assert detail['parse_status']=='failed' and detail['error']['code']=='source_integrity_failed'
    assert client.get(base+'/original?version='+item['source_hash']).status_code==409
    store.remove(key)
    assert client.get(base+'/original?version='+item['source_hash']).status_code==503


def test_cleanup_failure_retries_without_deleting_history_metadata(world,monkeypatch):
    item=one(world)
    run(world,item['id'])
    _,store,engine,*_=world
    with Session(engine) as db,db.begin():db.get(Attachment,UUID(item['id'])).expires_at=datetime.now(UTC)-timedelta(seconds=1)
    remove=store.remove
    calls=0
    def broken(key):
        nonlocal calls
        calls+=1
        if calls==2:raise OSError('cleanup interrupted')
        remove(key)
    monkeypatch.setattr(store,'remove',broken)
    with pytest.raises(OSError):cleanup(engine,store)
    with Session(engine) as db:assert db.get(Attachment,UUID(item['id'])).cleaned_at is None
    monkeypatch.setattr(store,'remove',remove)
    assert cleanup(engine,store)==1
    with Session(engine) as db:
        assert db.get(Attachment,UUID(item['id'])).cleaned_at is not None
        assert db.scalar(select(func.count()).select_from(AttachmentArtifact))>=3
    assert not store.objects


def test_pdf_batch_options_do_not_reject_unrelated_text_item(world):
    from io import BytesIO
    from pypdf import PdfWriter
    writer=PdfWriter();writer.add_blank_page(width=72,height=72)
    data=BytesIO();writer.write(data)
    manifest={'request_id':str(uuid4()),'client_ids':[str(uuid4()),str(uuid4())], 'parser_overrides':{'pdf':'builtin'}, 'pdf_force_scanned':True}
    result,_=upload(world,[('fixture.pdf',data.getvalue()),('text.txt',b'independent item')],manifest)
    assert result.status_code==202,result.text
    items=result.json()['items']
    assert items[1]['attachment'] is not None,items
    assert items[1]['attachment']['parser']=='lightweight'
    run(world,items[1]['attachment']['id'])
    assert world[0].get(f'/api/v1/sessions/{world[3]}/attachments/'+items[1]['attachment']['id']).json()['parse_status']=='ready'


def test_original_appended_bytes_fail_integrity_check(world):
    item=one(world)
    with Session(world[2]) as db:
        row=db.get(Attachment,UUID(item['id']))
        world[1].objects[row.object_key]+=b'appended bytes'
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}/original?version={item["source_hash"]}'
    assert world[0].get(base).status_code==409
    assert world[0].head(base).status_code==409
