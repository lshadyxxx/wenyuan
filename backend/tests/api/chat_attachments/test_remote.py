import pytest
from io import BytesIO
from uuid import UUID, uuid4
from datetime import UTC,datetime,timedelta
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.attachments.models import Attachment,AttachmentAttempt
from app.modules.attachments.runner import AttachmentRunner
from app.modules.tasks.durable import claim_step,Dispatcher
from app.modules.tasks.models import TaskStep,TaskOutbox
from unit.chat_attachments.attachment_support import upload


class Provider:
    def __init__(self,fail):
        self.fail=fail
        self.creates,self.uploads,self.polls=0,0,[]
    def create(self,*args):
        self.creates+=1
        if self.fail=='create':raise OSError('unknown create')
        return 'known-batch','https://fixture.invalid/upload'
    def upload(self,*args):
        self.uploads+=1
        if self.fail=='upload':raise OSError('unknown upload')
    def poll(self,batch,attempt,filename):
        self.polls.append((batch,attempt,filename))
        return {'state':'running'}


def accepted_pdf(world):
    writer=PdfWriter();writer.add_blank_page(width=72,height=72)
    data=BytesIO();writer.write(data)
    result,_=upload(world,[('fixture.pdf',data.getvalue())],{'request_id':str(uuid4()),'client_ids':[str(uuid4())],'mineru_mode':'vlm'})
    assert result.status_code==202,result.text
    item=result.json()['items'][0]
    assert item['attachment'],item
    return item['attachment']


def execute(world,item,provider):
    with Session(world[2]) as db:
        attempt=db.scalar(select(AttachmentAttempt).where(AttachmentAttempt.attachment_id==UUID(item['id'])).order_by(AttachmentAttempt.sequence.desc()))
        step=attempt.step_id
    epoch=claim_step(world[2],step,'remote-fixture',60)
    assert epoch is not None
    AttachmentRunner(world[2],world[4],world[1],client=provider).run(step,'remote-fixture',epoch)
    return step


def test_unknown_remote_create_never_reissues_submission_or_offers_invalid_retry(world):
    item=accepted_pdf(world);provider=Provider('create')
    step=execute(world,item,provider)
    with Session(world[2]) as db:
        attempt=db.get(AttachmentAttempt,UUID(item['attempt_id']))
        assert attempt.phase=='submission_unknown'
        assert db.get(TaskStep,step).status=='paused'
        assert db.get(Attachment,UUID(item['id'])).error['code']=='submission_outcome_unknown'
    assert claim_step(world[2],step,'again',60) is None
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    assert world[0].post(base+'/retry',json={'request_id':str(uuid4()),'expected_attempt_id':item['attempt_id']}).status_code==422
    assert provider.creates==1 and provider.uploads==0


def test_unknown_upload_new_attempt_recovers_known_identity_with_poll_only(world):
    item=accepted_pdf(world);provider=Provider('upload')
    step=execute(world,item,provider)
    with Session(world[2]) as db:
        attempt=db.get(AttachmentAttempt,UUID(item['attempt_id']))
        assert attempt.phase=='upload_unknown' and attempt.remote_batch_id=='known-batch'
    base=f'/api/v1/sessions/{world[3]}/attachments/{item["id"]}'
    result=world[0].post(base+'/retry',json={'request_id':str(uuid4()),'expected_attempt_id':item['attempt_id']})
    assert result.status_code==202,result.text
    new=result.json()
    execute(world,new,provider)
    assert provider.creates==1 and provider.uploads==1
    assert provider.polls==[('known-batch',UUID(item['attempt_id']),'fixture.pdf')]
    with Session(world[2]) as db:
        assert db.get(AttachmentAttempt,UUID(item['attempt_id'])).phase=='upload_unknown'
        assert db.get(AttachmentAttempt,UUID(new['attempt_id'])).phase=='waiting'


@pytest.mark.parametrize('phase',['submitting','uploading'])
def test_expired_remote_checkpoint_never_repeats_side_effect(world,phase):
    item=accepted_pdf(world)
    provider=Provider(None)
    with Session(world[2]) as db:
        attempt=db.get(AttachmentAttempt,UUID(item['attempt_id']));step=attempt.step_id
    first=claim_step(world[2],step,'lost-worker',60)
    assert first is not None
    # Persist the checkpoint left by a worker disappearing after the external call.
    with Session(world[2]) as db,db.begin():
        attempt=db.get(AttachmentAttempt,UUID(item['attempt_id']))
        attempt.phase=phase
        if phase=='uploading':attempt.remote_batch_id='known-batch'
        db.get(TaskStep,step).lease_until=datetime.now(UTC)-timedelta(seconds=1)
        db.scalar(select(TaskOutbox)).published_at=datetime.now(UTC)-timedelta(seconds=100)
    dispatcher=Dispatcher(world[4],None)
    try:assert dispatcher.recover()==1
    finally:dispatcher.close()
    epoch=claim_step(world[2],step,'replacement',60)
    assert epoch>first
    AttachmentRunner(world[2],world[4],world[1],client=provider).run(step,'replacement',epoch)
    with Session(world[2]) as db:
        assert db.get(AttachmentAttempt,UUID(item['attempt_id'])).phase==('submission_unknown' if phase=='submitting' else 'upload_unknown')
        assert db.get(TaskStep,step).status=='paused'
    assert provider.creates==0 and provider.uploads==0
