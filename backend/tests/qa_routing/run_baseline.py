"""P0 baseline: unchanged app, private SQLite + Milvus collection, real providers.
Run from backend: .venv/Scripts/python.exe tests/qa_routing/run_baseline.py --output ../docs/validation/qa-routing/runs/<new-name>
No writes to resident PG/MinIO/Redis/collections. Only authored synthetic text leaves host.
"""
from pathlib import Path
import sys
HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
for location in (BACKEND, BACKEND / 'tests', HERE):
    sys.path.insert(0, str(location))
import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, UTC
import hashlib
import json
import subprocess
import tempfile
import time
from uuid import UUID, uuid4
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.bootstrap import create_app
from app.core.config import Settings
from app.db.base import Base
from app.integrations.milvus import VectorStore
from app.integrations.models.chat import Models
from app.integrations.models.embedding import EmbeddingClient
from app.modules.qa import retrieval
from app.modules.qa.executor import Executor, Execution
from app.modules.indexing.runner import IndexRunner
from app.modules.indexing.models import ChunkIndex
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.models import TaskStep, TaskOutbox
from app.modules.tasks.durable import claim_step, finish_acceptance
from support.accounts import login_admin
from api.chat_context.context_support import ContextStore as FakeStore
from app.modules.attachments.runner import AttachmentRunner
from app.modules.attachments.models import AttachmentAttempt
from unittest.mock import patch
from support.review import check, confirmation
from catalog import load_catalog, validate_catalog, digest, objective_checks, grade, summary

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8', newline=chr(10))

def capture_http(directory, name, response):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / (name + '.response.body')).write_bytes(response.content)
    save(directory / (name + '.http.json'), {
        'method': response.request.method, 'path': response.request.url.path,
        'status': response.status_code, 'headers': {key:value for key,value in response.headers.items() if key.lower() in {'content-type','x-request-id'}},
        'response_body_sha256': hashlib.sha256(response.content).hexdigest(),
        'transport': 'FastAPI TestClient in-process ASGI, not TCP',
    })
    if response.request.headers.get('content-type','').startswith('application/json'):
        (directory / (name + '.request.body')).write_bytes(response.request.content)

def git(*args):
    return subprocess.check_output(['git', *args], cwd=BACKEND.parent).decode('utf-8').strip()

def tick(engine, step, runner, owner='p0-parser'):
    with Session(engine) as db, db.begin():
        db.execute(update(TaskOutbox).where(TaskOutbox.step_id == step).values(published_at=datetime.now(UTC), available_at=datetime(2020,1,1,tzinfo=UTC)))
    epoch = claim_step(engine, step, owner, 60)
    if epoch is None:
        raise RuntimeError('step could not be claimed')
    runner.run(step, owner, epoch)

def safe_settings(base):
    keys = [k for k in base.model_dump() if k.startswith(('qa_', 'chat_model_', 'rerank_model_', 'embedding_')) or k in {'milvus_uri', 'milvus_token', 'index_request_timeout_seconds'}]
    overrides = {k: getattr(base, k) for k in keys}
    overrides.update(outbox_dispatch_enabled=False, qa_executor_enabled=False, indexing_enabled=True,
                     auth_bootstrap_username='testadmin', auth_bootstrap_password='test-initial-password-only',
                     auth_cookie_secure=False, redis_url='redis://127.0.0.1:1/0',
                     minio_endpoint='127.0.0.1:1', mineru_base_url='', mineru_api_key='', attachment_enabled=True)
    return overrides

class ObservedModels:
    def __init__(self, settings, request_started=None):
        self.inner = Models(settings)
        self.calls = []
        self.request_started = request_started
    async def call(self, name, operation):
        record = {'operation': name, 'latency_ms': None, 'status': 'started'}
        self.calls.append(record)
        start = time.perf_counter()
        try:
            value = await operation()
            record['status'] = 'ok'
            return value
        except Exception as error:
            record.update(status='error', error_type=type(error).__name__)
            raise
        finally:
            record['latency_ms'] = round((time.perf_counter() - start) * 1000, 2)
    async def embed(self, query):
        return await self.call('embed', lambda: self.inner.embed(query))
    async def invoke(self, messages, **kwargs):
        return await self.call('invoke', lambda: self.inner.invoke(messages, **kwargs))
    async def verify(self, messages, **kwargs):
        return await self.call('verify', lambda: self.inner.verify(messages, **kwargs))
    async def count_input(self, messages):
        return await self.inner.count_input(messages)
    async def rerank(self, query, records):
        before = [r['id'] for r in records]
        result = await self.call('rerank', lambda: self.inner.rerank(query, records))
        self.calls[-1].update(input_order=before, output_order=[r['id'] for r in result])
        return result
    async def stream(self, messages, **kwargs):
        record = {'operation': 'stream', 'status': 'started', 'latency_ms': None, 'first_delta_ms': None}
        self.calls.append(record)
        start = time.perf_counter()
        try:
            async for part in self.inner.stream(messages, **kwargs):
                if record['first_delta_ms'] is None:
                    record['first_delta_ms'] = round((time.perf_counter() - start) * 1000, 2)
                    if self.request_started is not None:
                        record['request_first_delta_ms'] = round((time.perf_counter() - self.request_started) * 1000, 2)
                yield part
            record['status'] = 'ok'
        except Exception as error:
            record.update(status='error', error_type=type(error).__name__)
            raise
        finally:
            record['latency_ms'] = round((time.perf_counter() - start) * 1000, 2)
    async def close(self):
        await self.inner.close()

def seed(world, fixture, vectors, embedding, evidence_dir):
    client, store, engine, _, settings = world
    content = (HERE / fixture['path']).read_bytes()
    if digest(HERE / fixture['path']) != fixture['sha256']:
        raise RuntimeError('corpus drift')
    kb_response = client.post('/api/v1/knowledge-bases', json={'name': 'P0-' + fixture['id']})
    kb_response.raise_for_status()
    kb = kb_response.json()['id']
    upload = client.post(f'/api/v1/knowledge-bases/{kb}/uploads',
        data={'manifest': json.dumps({'batch_id': str(uuid4())})},
        files=[('files', (fixture['id'] + '.txt', content, 'text/plain'))])
    upload.raise_for_status()
    document = upload.json()['documents'][0]
    with Session(engine) as db:
        task = UUID(document['task']['id'])
        step = db.scalar(select(TaskStep.id).where(TaskStep.task_id == task))
    epoch = claim_step(engine, step, 'p0-accept', 60)
    if epoch is None or not finish_acceptance(engine, step, 'p0-accept', epoch, queue_parser=True):
        raise RuntimeError('acceptance failed')
    with Session(engine) as db:
        step = db.scalar(select(TaskStep.id).where(TaskStep.task_id == task, TaskStep.kind == 'parse_document'))
    runner = ParserRunner(engine, settings, store)
    for _ in range(3):
        tick(engine, step, runner)
        with Session(engine) as db:
            status = db.get(TaskStep, step).status
        if status == 'completed':
            break
        if status != 'pending':
            raise RuntimeError('native parsing did not succeed: ' + status)
    page = client.get('/api/v1/documents/' + document['id'] + '/chunks?limit=100').json()
    chunks = [c for c in page['items'] if c.get('kind') == 'child']
    if not chunks:
        raise RuntimeError('no source-grounded chunks')
    local = (client, store, engine, kb, settings)
    for chunk in chunks:
        confirmed = client.post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(check(local, chunk), True))
        confirmed.raise_for_status()
        with Session(engine) as db:
            item = db.scalar(select(ChunkIndex).where(ChunkIndex.chunk_id == UUID(chunk['id'])))
            step = item.step_id
        tick(engine, step, IndexRunner(engine, settings, embedding, vectors), 'p0-index')
        state = client.get('/api/v1/chunks/' + chunk['id'] + '/indexing').json()
        if not client.get('/api/v1/chunks/' + chunk['id']).json().get('searchable'):
            raise RuntimeError('index not ready: ' + json.dumps(state))
    capture_http(evidence_dir, fixture['id'] + '-upload', upload)
    save(evidence_dir / (fixture['id'] + '.json'), {'fixture': fixture, 'knowledge_base_id': kb, 'upload': upload.json(), 'chunks': page})
    return kb

async def execute(factory, settings, run_id, models, search):
    executor = Executor(factory, settings)
    claim = await executor.claim()
    if not claim or str(claim[0]) != run_id:
        raise RuntimeError('executor claim mismatch')
    await Execution(factory, settings, claim[0], executor.owner, claim[1], models=models, search=search).run()

def run_case(client, settings, case, ids, output, engine, store, corpus, sid=None):
    question = case['input']['question']
    if sid is None:
        sid_response = client.post('/api/v1/sessions', json={})
        sid_response.raise_for_status()
        sid = sid_response.json()['id']
    for index, previous in enumerate(case['input'].get('history_setup', [])):
        prior = {'id':case['id'], 'input':{'question':previous['question'], 'resource_ids':previous['resource_ids']}}
        prior_actual = run_case(client, settings, prior, ids, output / ('history-' + str(index + 1)), engine, store, corpus, sid)
        if prior_actual['message']['run_state'] != 'succeeded':
            raise RuntimeError('history prerequisite failed')
    attachment_ids = []
    for fixture_id in case['input'].get('attachment_resource_ids', []):
        fixture = next(f for f in corpus['documents'] if f['id'] == fixture_id)
        manifest = {'request_id':str(uuid4()),'client_ids':[str(uuid4())]}
        uploaded = client.post(f'/api/v1/sessions/{sid}/attachments', data={'manifest':json.dumps(manifest)}, files=[('files',(fixture_id+'.txt',(HERE/fixture['path']).read_bytes(),'text/plain'))])
        uploaded.raise_for_status()
        aid = uploaded.json()['items'][0]['attachment']['id']
        with Session(engine) as db:
            step = db.scalar(select(AttachmentAttempt.step_id).where(AttachmentAttempt.attachment_id == UUID(aid)))
        tick(engine, step, AttachmentRunner(engine, settings, store), 'p0-attachment')
        detail = client.get(f'/api/v1/sessions/{sid}/attachments/{aid}')
        detail.raise_for_status()
        save(output / ('attachment-' + fixture_id + '.json'), {'fixture':fixture,'upload':uploaded.json(),'after_parse':detail.json()})
        if detail.json()['parse_status'] != 'ready':
            raise RuntimeError('attachment prerequisite failed')
        attachment_ids.append(aid)
    payload = {'request_id': str(uuid4()), 'question': question, 'knowledge_base_ids': [ids[i] for i in case['input']['resource_ids']], 'attachment_ids':attachment_ids}
    start = time.perf_counter()
    submitted_at = datetime.now(UTC)
    response = client.post(f'/api/v1/sessions/{sid}/questions', json=payload)
    save(output / 'submission.json', {'request': payload, 'http_status': response.status_code, 'response': response.json()})
    capture_http(output, 'submission', response)
    if response.status_code != 202:
        actual = {'question': question, 'submission_status': response.status_code, 'calls': [], 'message': {'run_state': 'not_started', 'content': '', 'error': response.json()}, 'latency_ms': round((time.perf_counter() - start)*1000, 2)}
        save(output / 'actual.json', actual)
        return actual
    rid = response.json()['assistant_message']['id']
    models = ObservedModels(settings, request_started=start)
    routes = []
    def search(s, query, vector, kb_ids, limit):
        record = {'operation': 'search', 'limit': limit, 'query': query, 'status': 'started'}
        models.calls.append(record)
        before = time.perf_counter()
        try:
            if case['input'].get('fault') == 'search_timeout':
                raise TimeoutError('P0 controlled search failure')
            result = retrieval.search(s, query, vector, kb_ids, limit)
            routes.append({'query': query, 'limit': limit, 'routes': result, 'rrf': retrieval.fuse(result)})
            record['status'] = 'ok'
            return result
        except Exception as error:
            record.update(status='error', error_type=type(error).__name__)
            raise
        finally:
            record['latency_ms'] = round((time.perf_counter() - before)*1000, 2)
    asyncio.run(execute(client.app.state.session_factory, settings, rid, models, search), loop_factory=asyncio.SelectorEventLoop)
    message_response = client.get('/api/v1/runs/' + rid)
    message_response.raise_for_status()
    capture_http(output, 'run', message_response)
    message = message_response.json()
    # Only terminal subscriptions: an unfinished run must not block capture forever.
    if message['run_state'] in {'queued', 'running', 'stopping'}:
        raise RuntimeError('baseline left an active run')
    stream = client.get(f'/api/v1/runs/{rid}/events')
    capture_http(output, 'events', stream)
    (output / 'events.sse').write_bytes(stream.content)
    save(output / 'retrieval.json', routes)
    from app.modules.qa.models import RunEvent
    with Session(engine) as db:
        first_event = db.scalar(select(RunEvent.created_at).where(RunEvent.run_id == UUID(rid),
            RunEvent.event_type == 'answer_delta').order_by(RunEvent.seq).limit(1))
    first_answer_ms = round(((first_event if first_event.tzinfo else first_event.replace(tzinfo=UTC))
        - submitted_at).total_seconds()*1000, 2) if first_event else None
    actual = {'question': question, 'run_id': rid, 'session_id':sid, 'message': message, 'calls': models.calls,
              'http_status': message_response.status_code, 'sse_status': stream.status_code,
              'latency_ms': round((time.perf_counter() - start)*1000, 2),
              'first_answer_ms': first_answer_ms, 'first_answer_clock': 'application RunEvent.created_at minus HTTP submission wall clock',
              'evidence_kind': 'in_process_http_real_models_real_milvus_synthetic_sources', 'database_dialect':engine.dialect.name,
              'planned_tasks': 'unavailable', 'condition_provenance': 'unavailable',
              'rerank_scores': 'unavailable', 'token_usage': 'unavailable', 'cost': 'unavailable'}
    save(output / 'actual.json', actual)
    return actual

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--postgres', action='store_true', help='create and remove a private schema in the configured local PostgreSQL')
    parser.add_argument('--cases', nargs='*', help='default: all ready cases')
    parser.add_argument('--retrieval-agent', action='store_true', help='enable the retrieval subagent in isolated evaluation')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise SystemExit('use a new output directory to retain earlier evidence')
    cases = validate_catalog(load_catalog())
    selected = set(args.cases or [c['id'] for c in cases if c['applicability']['status'] == 'ready'])
    ready = {c['id'] for c in cases if c['applicability']['status'] == 'ready'}
    if not selected <= ready:
        raise SystemExit('requested cases are unknown or require an unimplemented adapter')
    output.mkdir(parents=True)
    import shutil
    shutil.copytree(HERE, output / 'inputs', ignore=shutil.ignore_patterns('__pycache__'))
    base = Settings()
    public = {}
    for key, value in safe_settings(base).items():
        if key.endswith('api_key') or key in {'auth_bootstrap_password','milvus_token'}:
            continue
        if key.endswith(('url', 'uri')):
            public[key + '_sha256'] = hashlib.sha256(str(value).encode()).hexdigest()
        else:
            public[key] = value
    manifest = {'started_at': datetime.now(UTC).isoformat(), 'base_commit': git('rev-parse', 'HEAD'),
        'branch': git('branch', '--show-current'), 'workspace_status': git('status', '--short'),
        'tracked_diff_sha256': hashlib.sha256(git('diff', '--binary', 'HEAD').encode()).hexdigest(),
        'catalog_sha256': digest(HERE/'cases.v1.json'), 'corpus_sha256': digest(HERE/'corpus.json'),
        'python': sys.version, 'model_config': public, 'model_config_sha256': hashlib.sha256(json.dumps(public, sort_keys=True).encode()).hexdigest(),
        'runtime_source_sha256': {str(p.relative_to(BACKEND.parent)).replace(chr(92), '/'):digest(p) for p in sorted((BACKEND/'app').rglob('*.py'))},
        'harness_sha256': {p.name:digest(p) for p in sorted(HERE.glob('*.py'))},
        'isolation': {'database':'private temporary SQLite', 'object_store':'in-memory bytes, native TXT parsing',
                      'redis':'disabled', 'resident_business_data':'not read or written', 'collection':None},
        'provider_model_revision': 'unavailable; provider model alias only', 'setup_error': None, 'setup_stage': 'preflight', 'cleanup': {}}
    results = [{'id':c['id'],'status':c['applicability']['status'] if c['applicability']['status'] != 'ready' else 'not_run',
                'reason':c['applicability']['reason'], 'actual':None,'verdict':None} for c in cases]
    collection = 'qa_p0_' + uuid4().hex
    vectors = None
    admin = None
    schema = None
    try:
        if not all((base.chat_model_name, base.chat_model_api_key, base.embedding_model_api_key)):
            raise RuntimeError('required model configuration absent')
        with tempfile.TemporaryDirectory(prefix='wenyuan-p0-') as temp:
            database = Path(temp)/'baseline.sqlite3'
            database_url = 'sqlite+aiosqlite:///' + database.as_posix()
            if args.postgres:
                url = make_url(base.database_url)
                if url.host not in {'127.0.0.1','localhost'} or not url.drivername.startswith('postgresql'):
                    raise RuntimeError('required model or local PostgreSQL configuration absent')
                schema = 'qa_p0_' + uuid4().hex
                admin = create_engine(url)
                with admin.begin() as connection:
                    connection.execute(text('CREATE SCHEMA ' + schema))
                    manifest['postgres_version'] = connection.execute(text('SELECT version()')).scalar()
                url = url.update_query_dict({'options':'-csearch_path=' + schema})
                database_url = url.render_as_string(hide_password=False)
                manifest['isolation']['database'] = 'disposable PostgreSQL schema'
                manifest['isolation']['postgres_schema'] = schema
            settings = Settings(_env_file=None, **safe_settings(base), database_url=database_url, milvus_collection=collection)
            settings.retrieval_agent_enabled = args.retrieval_agent
            # Refuse any accidental collision before creating private test state.
            vectors = VectorStore(settings)
            if vectors.client.has_collection(collection):
                raise RuntimeError('private collection collision')
            manifest['isolation']['collection'] = collection
            vectors.ensure()
            manifest['setup_stage'] = 'private_database_and_bootstrap'
            engine = create_engine(database_url if args.postgres else 'sqlite+pysqlite:///' + database.as_posix())
            Base.metadata.create_all(engine)
            try:
                app = create_app(settings)
                with TestClient(app, backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client, patch('app.integrations.minio.MinioObjectStore', lambda _: client.app.state.object_store):
                    login_admin(client)
                    store = FakeStore()
                    app.state.object_store.close()
                    app.state.object_store = store
                    settings.qa_executor_enabled = True
                    world = (client, store, engine, None, settings)
                    ids = {'empty': client.post('/api/v1/knowledge-bases', json={'name':'P0-empty'}).json()['id']}
                    corpus = json.loads((HERE/'corpus.json').read_text(encoding='utf-8'))
                    required = {r for c in cases if c['id'] in selected for r in c['input']['resource_ids']} - {'empty'}
                    required |= {r for c in cases if c['id'] in selected for h in c['input'].get('history_setup',[]) for r in h['resource_ids']}
                    embedding = EmbeddingClient(settings)
                    try:
                        for fixture in corpus['documents']:
                            if fixture['id'] in required:
                                manifest['setup_stage'] = 'seed_' + fixture['id']
                                ids[fixture['id']] = seed(world, fixture, vectors, embedding, output/'setup')
                    finally:
                        embedding.close()
                    for index, case in enumerate(cases):
                        if case['id'] not in selected:
                            continue
                        print('running ' + case['id'], flush=True)
                        try:
                            actual = run_case(client, settings, case, ids, output/case['id'], engine, store, corpus)
                            results[index].update(status='executed', reason=None, actual=case['id']+'/actual.json', verdict=grade(case,actual), objective_checks=objective_checks(case,actual))
                        except Exception as error:
                            reason = str(error) if type(error) is RuntimeError and str(error) in {'history prerequisite failed','attachment prerequisite failed','baseline left an active run','executor claim mismatch'} else type(error).__name__
                            results[index].update(status='blocked', reason='baseline harness error: ' + reason)
                        save(output/'results.json', {'results':results,'summary':summary(results)})
            finally:
                engine.dispose()
            manifest['cleanup']['temporary_directory'] = 'removed_on_context_exit'
    except Exception as error:
        manifest['setup_error'] = {'type':type(error).__name__, 'stage':manifest['setup_stage'], 'message': str(error)[:500] if type(error) is RuntimeError and str(error).startswith(('native parsing','no source-grounded','acceptance failed','step could not','private collection','corpus drift','required model')) else None}
        for row in results:
            if row['status'] == 'not_run' and row['id'] in selected:
                row.update(status='blocked',reason='isolated setup failed: ' + type(error).__name__)
        # Raw exceptions can contain endpoints or credentials; retain type only.
        print('setup failed: ' + type(error).__name__, flush=True)
    finally:
        if admin is not None and schema is not None:
            try:
                with admin.begin() as connection:
                    connection.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
                    remains = connection.execute(text('SELECT 1 FROM information_schema.schemata WHERE schema_name=:name'), {'name':schema}).scalar()
                manifest['cleanup']['postgres_schema_removed'] = remains is None
            except Exception as error:
                manifest['cleanup']['postgres_schema_removed'] = False
                manifest['cleanup']['postgres_error_type'] = type(error).__name__
            finally:
                admin.dispose()
        if vectors is not None:
            try:
                if manifest['isolation']['collection'] == collection:
                    vectors.client.drop_collection(collection)
                    manifest['cleanup']['milvus_collection_removed'] = not vectors.client.has_collection(collection)
            except Exception as error:
                manifest['cleanup']['milvus_collection_removed'] = False
                manifest['cleanup']['error_type'] = type(error).__name__
            finally:
                vectors.close()
        manifest['ended_at'] = datetime.now(UTC).isoformat()
        save(output/'manifest.json', manifest)
        save(output/'results.json', {'results':results,'summary':summary(results)})
        print(json.dumps(summary(results)), flush=True)
    return 1 if manifest['setup_error'] else 0

if __name__ == '__main__':
    raise SystemExit(main())
