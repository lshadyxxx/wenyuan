from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from uuid import UUID
from zipfile import ZipFile
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.tasks.models import TaskOutbox, TaskStep
from app.core.parsing_errors import ParserError
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from support.documents import world, upload


def archive(text='退货规则：商品签收后七天内可申请退货。',page=0,extra=None):
    output = BytesIO()
    with ZipFile(output,'w') as z:
        z.writestr('full.md',text)
        z.writestr('result_content_list.json',json.dumps([{'type':'text','text':text,'page_idx':page,'bbox':[0,0,100,100]}],ensure_ascii=False))
        for name,value in (extra or {}).items():
            z.writestr(name,value)
    return output.getvalue()


class Provider:
    def __init__(self):
        self.creates,self.uploads,self.polls,self.downloads = 0,0,0,0
        self.result = archive()
        self.states = ['running','done']
        self.create_error = False
        self.upload_error = False
        self.poll_error = False
    def create(self,*args):
        self.creates += 1
        if self.create_error:
            raise ParserError('provider_unavailable','模拟未知提交',True)
        return 'remote-batch-1','https://example.test/upload?secret=hidden'
    def upload(self,url,content):
        self.uploads += 1
        if self.upload_error:
            raise ParserError('provider_unavailable','模拟未知上传',True)
    def poll(self,*args):
        self.polls += 1
        if self.poll_error:
            raise ParserError('provider_unavailable','模拟网络故障',True)
        return {'state':self.states.pop(0) if len(self.states)>1 else self.states[0],
            'full_zip_url':'https://example.test/result?secret=hidden','extract_progress':{'extracted_pages':0,'total_pages':1}}
    def download(self,url):
        self.downloads += 1
        return self.result


def prepare(world):
    client,store,engine,_,settings = world
    settings.mineru_base_url,settings.mineru_api_key = 'https://mineru.example/api/v4','secret-test'
    store.put_artifact = lambda key,stream,size,media_type: store.put(key,stream,size)
    doc = upload(world).json()['documents'][0]
    with Session(engine) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine,source_step,'accept',60)
    assert finish_acceptance(engine,source_step,'accept',epoch,queue_parser=True)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    return doc,step,provider,ParserRunner(engine,settings,store,provider)


def tick(world,step,runner):
    with Session(world[2]) as session,session.begin():
        session.execute(update(TaskOutbox).where(TaskOutbox.step_id == step).values(published_at=datetime.now(UTC),available_at=datetime.now(UTC)-timedelta(seconds=1)))
    epoch = claim_step(world[2],step,'parser',60)
    assert epoch is not None
    runner.run(step,'parser',epoch)
    return epoch


def task(world,doc):
    return world[0].get('/api/v1/tasks/'+doc['task']['id']).json()


class LocalEngine:
    """Picklable test-only engine; never registered as production capability."""
    name = 'lightweight'
    kind = 'local'

    def __init__(self, settings, *, behavior='ok', marker=None, formats=('txt',)):
        self.settings, self.behavior, self.marker, self.formats = settings, behavior, marker, formats

    def supports(self, format):
        return format in self.formats

    def check_available(self):
        return '模拟依赖不可用' if self.behavior == 'unavailable' else None

    def parse(self, source):
        import os
        import time
        from pathlib import Path
        from app.processing.normalization.output import ParsedOutput
        if self.marker:
            with Path(self.marker).open('a', encoding='utf-8') as file:
                file.write(str(os.getpid()) + '\n')
        if self.behavior == 'slow':
            time.sleep(10)
            if self.marker:
                Path(self.marker + '.late').write_text('must never finish', encoding='utf-8')
        if self.behavior == 'error':
            raise ParserError('parser_local_failed', 'secret exception must not escape')
        if self.behavior == 'retryable':
            raise ParserError('parser_local_failed', 'secret transient error', True)
        if self.behavior == 'invalid':
            return {'markdown': 'not ParsedOutput'}
        text = source.content.decode('utf-8') if source.format == 'txt' else '本地 PDF 解析正文'
        locator = {'kind': 'line', 'line_start': 1, 'line_end': 1}
        return ParsedOutput(markdown=text, resources={}, units=[{'text': text, 'locator': locator}],
            segments=[{'locator': locator, 'status': 'ok'}], diagnostics=[],
            raw_artifact={'data': source.content, 'extension': 'txt', 'media_type': 'text/plain'})


def text_probe(stream, filename, max_bytes, timeout):
    """Test probe only; real format probes belong to VA-1."""
    import hashlib
    from app.processing.formats.probes.types import ValidatedFile
    stream.seek(0)
    data = stream.read()
    stream.seek(0)
    assert 0 < len(data) <= max_bytes
    return ValidatedFile(filename, len(data), hashlib.sha256(data).hexdigest(), None, 'txt', 'text/plain')


def prepare_local(world, monkeypatch, *, behavior='ok', marker=None, accepting=True):
    from app.processing.engines import registry as engines
    from app.processing.formats import registry as formats
    from app.processing.formats.probes import PROBES
    client, store, engine, _, settings = world
    settings.mineru_base_url = settings.mineru_api_key = ''
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('lightweight', ('txt',), availability=lambda settings: None)
    monkeypatch.setitem(PROBES, 'txt', text_probe)
    local = LocalEngine(settings, behavior=behavior, marker=marker)
    monkeypatch.setitem(engines.ENGINES, 'lightweight', lambda settings, **kwargs: local)
    store.put_artifact = lambda key, stream, size, media_type: store.put(key, stream, size)
    result = upload(world, files=[('规则.txt', '签收后七天内可申请退货。'.encode('utf-8'))], mineru_mode=None)
    assert result.status_code == 201, result.text
    doc = result.json()['documents'][0]
    with Session(engine) as session:
        source_step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(engine, source_step, 'accept', 60)
    assert finish_acceptance(engine, source_step, 'accept', epoch, queue_parser=accepting)
    with Session(engine) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id']), TaskStep.kind == 'parse_document'))
    provider = Provider()
    return doc, step, local, provider, ParserRunner(engine, settings, store, provider)
