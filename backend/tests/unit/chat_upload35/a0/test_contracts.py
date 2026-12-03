import hashlib,json
from uuid import uuid4
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine,select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.db import registry
from app.db.base import Base
from app.api.v1.qa.schemas import QuestionCreate
from app.modules.attachments.contracts import (chat_mode,question_digest,read_execution_context,
    AttachmentUploadManifest,AttachmentUploadItem,AttachmentCoverage,AttachmentParsingEvent)
from app.modules.conversations.models import QASession
from app.modules.tasks.models import ProcessingTask


@pytest.mark.parametrize('kb,files,mode',[(False,False,'plain'),(True,False,'knowledge_base'),(False,True,'attachment'),(True,True,'combined')])
def test_modes(kb,files,mode):
    assert chat_mode([uuid4()] if kb else [],[uuid4()] if files else [])==mode


def test_scope_normalization_and_legacy_digest():
    a,b,c=uuid4(),uuid4(),uuid4()
    payload=QuestionCreate(request_id=uuid4(),question='  hello  ',knowledge_base_ids=[b,a,a],attachment_ids=[c,c])
    assert payload.question=='hello' and payload.knowledge_base_ids==sorted([a,b],key=str) and payload.attachment_ids==[c]
    assert QuestionCreate(request_id=uuid4(),question='hello').knowledge_base_ids==[]
    old=hashlib.sha256(json.dumps(dict(question='hello',knowledge_base_ids=[str(v) for v in sorted([a,b],key=str)]),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    assert question_digest('hello',[b,a,a])==old
    assert question_digest('hello',[b,a],[c])!=old
    assert question_digest('hello',[b,a],[c])==question_digest('hello',[a,b,b],[c,c])


def test_legacy_snapshot_is_read_without_mutation():
    original=dict(version=1,mode='knowledge_base',knowledge_base_ids=[str(uuid4())],question='old')
    copy=dict(original)
    assert read_execution_context(original)['attachment_ids']==[] and original==copy
    with pytest.raises(ValueError):read_execution_context(dict(version=999))


def test_batch_and_coverage_contracts_reject_ambiguous_state():
    client=uuid4()
    with pytest.raises(ValidationError):AttachmentUploadManifest(request_id=uuid4(),client_ids=[client,client])
    with pytest.raises(ValidationError):AttachmentUploadItem(client_id=client,filename='x.txt')
    with pytest.raises(ValidationError):AttachmentCoverage(total_units=1,available_units=2)
    with pytest.raises(ValidationError):AttachmentParsingEvent(attachment_ids=[],waiting=True,timeout_seconds=61)


def test_durable_task_requires_exactly_one_source_without_kb():
    engine=create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(ProcessingTask(id=uuid4(),document_id=None,attachment_id=None))
        with pytest.raises(IntegrityError):db.commit()
        db.rollback()
        aid=uuid4()
        db.add(ProcessingTask(id=uuid4(),attachment_id=aid))
        db.commit()
        task=db.scalar(select(ProcessingTask))
        assert task.document_id is None and task.attachment_id==aid
    engine.dispose()
