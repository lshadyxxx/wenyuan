"""Real SQLite/SQLAlchemy and object bytes, with no background provider calls."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
from uuid import UUID, uuid4
from datetime import UTC, datetime, timedelta
from io import BytesIO
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.db import registry
from app.db.base import Base
from app.core.config import Settings
from app.modules.tasks.durable import claim_step, Dispatcher
from app.modules.tasks.models import ProcessingTask, TaskStep, TaskOutbox
from app.modules.attachments.models import Attachment, AttachmentAttempt, AttachmentGeneration, AttachmentArtifact
from app.modules.attachments.runner import AttachmentRunner
from app.modules.conversations.models import QASession, Message
from app.processing.normalization.output import ParsedOutput


class Body(BytesIO):
    def release_conn(self):
        pass


class Store:
    def __init__(self):
        self.objects, self.put_count = {}, 0
        self.fail_at = None
    def put_artifact(self, key, stream, size, media):
        self.put_count += 1
        if self.put_count == self.fail_at:
            raise OSError('controlled storage failure')
        stream.seek(0)
        self.objects[key] = stream.read()
        assert len(self.objects[key]) == size
    def open(self, bucket, key, offset, length):
        return Body(self.objects[key][offset:offset+length])
    def remove(self, key):
        self.objects.pop(key, None)
    def close(self):
        pass


@contextmanager
def application(settings, engine, store):
    from app.main import create_app
    from support.accounts import login_admin
    app = create_app(settings)
    with TestClient(app, backend_options={'loop_factory': asyncio.SelectorEventLoop}) as client:
        login_admin(client)
        app.state.object_store.close()
        app.state.object_store = store
        sid = client.post('/api/v1/sessions', json={'title':'附件测试'}).json()['id']
        yield client, store, engine, UUID(sid), settings, app


@pytest.fixture
def world(tmp_path):
    path = tmp_path / 'a1.sqlite'
    settings = Settings(_env_file=None, database_url=f'sqlite+aiosqlite:///{path.as_posix()}', attachment_enabled=True, outbox_dispatch_enabled=False, qa_executor_enabled=False, indexing_enabled=False, mineru_base_url='https://fixture.invalid', mineru_api_key='fixture', parser_retry_limit=0)
    engine = create_engine(settings.database_url.replace('+aiosqlite', '+pysqlite'))
    Base.metadata.create_all(engine)
    try:
        with application(settings, engine, Store()) as value:
            yield value
    finally:
        engine.dispose()


def upload(world, files=None, manifest=None):
    client, _, _, sid, *_ = world
    files = files or [('hello.txt', b'Hello source text.')]
    manifest = manifest or {'request_id':str(uuid4()), 'client_ids':[str(uuid4()) for _ in files]}
    result = client.post(f'/api/v1/sessions/{sid}/attachments', data={'manifest':json.dumps(manifest)}, files=[('files',(n,b,'application/octet-stream')) for n,b in files])
    return result, manifest


def run(world, aid, *, output=None, monkeypatch=None):
    _, store, engine, *_ = world
    if output is not None:
        monkeypatch.setattr('app.processing.engines.local.parse_local', lambda *a: output)
    with Session(engine) as db:
        attempt = db.scalar(select(AttachmentAttempt).where(AttachmentAttempt.attachment_id == UUID(str(aid))).order_by(AttachmentAttempt.sequence.desc()))
        step = attempt.step_id
    epoch = claim_step(engine, step, 'test-owner', 120)
    assert epoch is not None
    AttachmentRunner(engine, world[4], store).run(step, 'test-owner', epoch)
    return step


def parsed(text='Visible text', *, partial=False, empty=False):
    locator = {'kind':'line','line_start':1,'line_end':1}
    segments = [{'locator':locator,'status':'empty' if empty else 'ok'}]
    if partial:
        segments.append({'locator':{'kind':'line','line_start':2,'line_end':2},'status':'failed','error_code':'recognition_failed'})
    return ParsedOutput(markdown='' if empty else text, resources={}, units=[] if empty else [{'text':text,'locator':locator}], segments=segments, diagnostics=[], raw_artifact={'data':b'fixture','extension':'txt','media_type':'text/plain'})


class ControlledEngine:
    """Trusted fixture parser; real child protocol, zero provider/model calls."""
    name, kind = 'lightweight', 'local'
    def __init__(self, settings, output, preserve=False):
        self.settings, self.output, self.preserve_no_text_output = settings, output, preserve
    def supports(self, format):
        return True
    def check_available(self):
        return None
    def parse(self, source):
        return self.output
