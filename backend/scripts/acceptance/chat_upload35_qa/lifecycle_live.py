"""Opt-in actual HTTP lifecycle collector. Imports perform no external operations.

Only a pinned acceptance worker can pause; detached watchdog and finally recover it.
No production edits, pending DB fixtures, TTL writes, KB retrieval or model mocks.
"""
from __future__ import annotations
import argparse
import base64
from contextlib import contextmanager
from datetime import UTC, datetime
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlencode
from uuid import uuid4
from common import HERE, TERMINAL, digest, read_json, require, validate_no_credentials
from live import HttpJournal, multipart_single, SSECollector
WORKER = '2888b40eb452915ef85e9724aeaadd0d87e567a0561a83399f40ccf710b47526'
QUEUE = 'chat35-20261028'
DB = 'chat35_20261028'
COMMIT = '3df192d39ce5b52fcc6c62bbdb2e903aa46591b0'
TASK = 'task_3a1c182979dd'
DISPATCH = 'ctx_a900f2239398'
HANDLE = 'term_b99132eb-3fbe-4d14-bab4-6a120a43cd90'
FROZEN_KEYS = ('content', 'run_state', 'stage', 'error', 'turn_context', 'execution_context', 'source_references', 'attachments', 'diagnostics', 'last_seq')

def save(path, value):
    validate_no_credentials(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)

def command(argv, timeout=15):
    result = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', timeout=timeout)
    require(result.returncode == 0, 'command failed: ' + argv[0] + ' ' + str(result.returncode))
    return result.stdout

def announce(subject, body):
    return command(['orca', 'orchestration', 'send', '--from', HANDLE, '--type', 'status', '--subject', subject, '--body', body, '--task-id', TASK, '--dispatch-id', DISPATCH])

def worker_identity(value, expected=None):
    require(value['Id'] == WORKER and value['Name'] == '/wenyuan-chat35-worker', 'worker ID/name mismatch')
    require(value['Config']['User'] == '11035:11035', 'worker user mismatch')
    require(value['State']['Running'] and (not value['State']['Restarting']), 'worker not running')
    identity = dict(container_id=value['Id'], name=value['Name'], user=value['Config']['User'], pid=value['State']['Pid'], started_at=value['State']['StartedAt'], image=value['Image'])
    if expected:
        require(identity == expected, 'running worker identity changed')
    return identity

def inspect_worker():
    return json.loads(command(['docker', 'inspect', WORKER]))[0]

def recover_watchdog(directory, expected, seconds=150):
    directory = Path(directory)
    save(directory / 'watchdog-started.json', dict(pid=__import__('os').getpid(), seconds=seconds))
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if (directory / 'released.json').exists():
            return
        time.sleep(0.25)
    try:
        state = inspect_worker()
        worker_identity(state, expected)
        if state['State']['Paused']:
            command(['docker', 'unpause', WORKER])
        state = inspect_worker()
        worker_identity(state, expected)
        save(directory / 'watchdog-recovery.json', dict(paused=state['State']['Paused'], identity=expected))
    except Exception as error:
        save(directory / 'watchdog-error.json', dict(error_type=type(error).__name__, error=str(error)))

class WorkerGuard:

    def __init__(self, output, expected):
        self.output, self.expected, self.number, self.records = (Path(output), expected, 0, [])

    @contextmanager
    def paused(self, label):
        state = inspect_worker()
        worker_identity(state, self.expected)
        require(not state['State']['Paused'], 'worker already paused')
        self.number += 1
        directory = self.output / f'pause-{self.number:02d}-{label}'
        directory.mkdir(parents=True)
        identity_path = directory / 'identity.json'
        save(identity_path, self.expected)
        watchdog = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--recover-watchdog', str(directory), '--identity', str(identity_path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
        for _ in range(100):
            if (directory / 'watchdog-started.json').exists():
                break
            require(watchdog.poll() is None, 'watchdog failed to start')
            time.sleep(0.05)
        require((directory / 'watchdog-started.json').exists(), 'watchdog startup not confirmed')
        started = time.monotonic()
        try:
            command(['docker', 'pause', WORKER])
            state = inspect_worker()
            worker_identity(state, self.expected)
            require(state['State']['Paused'], 'worker pause not confirmed')
            save(directory / 'paused.json', dict(identity=self.expected, paused=True, monotonic=started))
            yield
        finally:
            state = inspect_worker()
            worker_identity(state, self.expected)
            if state['State']['Paused']:
                command(['docker', 'unpause', WORKER])
            state = inspect_worker()
            worker_identity(state, self.expected)
            require(not state['State']['Paused'], 'worker recovery failed')
            record = dict(label=label, elapsed_seconds=time.monotonic() - started, identity=self.expected, paused_after=False, watchdog_triggered=(directory / 'watchdog-recovery.json').exists())
            save(directory / 'released.json', record)
            self.records.append(record)
            watchdog.wait(timeout=5)
            require(record['elapsed_seconds'] < 180 and (not record['watchdog_triggered']), 'pause exceeded bounded phase')

def stable_run(run):
    return {key: run.get(key) for key in FROZEN_KEYS}

def assess_case(case, counts):
    raw, name = (case['raw'], case['id'])
    run, context = (raw['terminal'], raw['context'])
    require(run['session_id'] == raw['session_id'] and context['run_id'] == run['id'], 'run/session mismatch')
    require(set(context['selected_attachment_ids']) == set(raw['question']['attachment_ids']), 'attachment scope changed')
    require(context['selected_knowledge_base_ids'] == [] and run['execution_context']['knowledge_base_ids'] == [], 'KB scope present')
    require(all((counts[k] == 0 for k in ('kb_retrieval', 'embedding', 'vector_search', 'rewrite', 'rerank'))), 'unexpected KB/model side operation')
    waiting = raw['waiting']['diagnostics']['attachment_parsing']
    require(waiting['waiting'] is True and 0 < waiting['timeout_seconds'] <= 60, 'no actual bounded waiting observed')
    require(stable_run(run) == stable_run(raw['after_late_ready']), 'old run changed after late-ready')
    require(raw['late_attachment']['parse_status'] == 'ready', 'late parser not ready')
    for key in ('task_after', 'task_while_paused'):
        require(raw[key]['transaction_read_only'] and raw[key]['database'] == DB, 'DB not read-only/scoped')
        require(raw[key]['task_status'] not in ('cancelled', 'failed') and raw[key]['cancelled_at'] is None, 'QA cancelled parse task')
    require(raw['late_attachment']['attempt_id'] == raw['queued']['attempt_id'] and raw['late_attachment']['generation_id'] == raw['queued']['generation_id'], 'parse identity changed')
    require(raw['task_while_paused']['task_status'] == 'queued' and raw['task_while_paused']['step_status'] == 'pending', 'paused parse task was not actually queued')
    require(raw['task_after']['task_status'] == 'completed' and raw['task_after']['step_status'] == 'completed', 'late parse task did not complete')
    require(run['turn_context'] == context, 'run and context endpoint differ')
    require(counts['main_model'] == 0, 'deterministic lifecycle case invoked model')
    if name == 'stop-during-wait':
        require(run['run_state'] == 'cancelled' and run['error']['code'] == 'user_cancelled', 'QA not stopped')
        require(raw['stop_elapsed_seconds'] < 5 and context['state'] == 'pending', 'stopped wait delayed or frozen')
        require(raw['replay']['assistant_message']['id'] == run['id'] and raw['replay']['user_message']['id'] == raw['submission']['user_message']['id'], 'idempotent replay duplicated run')
        require(raw['reconnect']['events'][-1]['envelope']['data']['message']['run_state'] == 'cancelled', 'SSE reconnect snapshot not stopped')
    else:
        require(59 <= raw['elapsed_seconds'] <= 67, 'shared 60-second wait outside tolerance')
        require(run['run_state'] == 'succeeded' and bool(run['content']), 'deterministic answer absent')
        require(context['state'] == 'frozen' and context['coverage']['model_call_planned'] is False and (context['prompt_messages'] == []) and (context['included'] == []), 'invalid deterministic no-model snapshot')
        require(any((x.get('attachment_id') == raw['queued']['id'] and x.get('reason') == 'attachment_timeout' for x in context['skipped'])), 'timeout not retained')
        if name == 'partial-selected-comparison':
            require(set(waiting['ready_ids']) == {raw['preparsed']['id']}, 'ready half not observed')
            require(context['coverage']['task'] == 'comparison' and '无法完成比较' in run['content'], 'partial comparison not refused')
            require(raw['queued']['filename'] in run['content'], 'missing source not disclosed')
            require(any((x.get('attachment_id') == raw['preparsed']['id'] for x in context['retrieved'])), 'ready half not collected')
        else:
            require('依据不足' in run['content'], 'deadline insufficiency absent')
    parser = SSECollector(run['id'])
    parser.feed(base64.b64decode(raw['events']['body_base64'], validate=True))
    require(parser.terminal and parser.session_id == raw['session_id'], 'terminal SSE missing or wrong session')
    terminal = parser.events[-1]
    terminal_state = terminal['envelope']['data'].get('run_state') if terminal['event'] == 'run_finished' else terminal['envelope']['data']['message']['run_state']
    require(terminal_state == run['run_state'], 'terminal SSE state differs from run')
    return dict(id=name, passed=True, run_id=run['id'], session_id=raw['session_id'], actual_main_model=counts['main_model'], elapsed_seconds=raw['elapsed_seconds'], run_state=run['run_state'], old_run_immutable=True, parse_independent=True)

class Collector:

    def __init__(self, runtime_path, output, observations, env_file):
        self.runtime_path = Path(runtime_path)
        self.root = self.runtime_path.parent
        self.output, self.observations = (Path(output), Path(observations))
        self.runtime = read_json(self.runtime_path)
        require(self.runtime['base_url'] == 'http://127.0.0.1:18035' and self.runtime['integration_commit'] == COMMIT, 'wrong runtime')
        require(self.runtime['acceptance_authorized'] and self.runtime['no_model_mocks'] and (self.runtime['namespaces'] == dict(database=DB, bucket=QUEUE, collection=DB, queue=QUEUE)), 'runtime authority mismatch')
        self.output.mkdir(parents=True, exist_ok=False)
        self.observations.mkdir(parents=True, exist_ok=False)
        self.http = HttpJournal(self.runtime['base_url'], self.output / 'http', http_budget=750, io_timeout=8, response_seconds=15)
        self.env_file, self.registry, self.cases, self.runs, self.engine = (env_file, dict(sessions={}, attachments={}), [], [], None)
        save(self.output / 'runtime.json', self.runtime)

    def get(self, path):
        return self.http.request('GET', path)['json']

    def registry_save(self):
        seq = len(self.registry['sessions']) + sum(map(len, self.registry['attachments'].values()))
        save(self.output / 'registry' / f'{seq:03d}.json', self.registry)

    def session(self, name):
        sid = self.http.request('POST', '/api/v1/sessions', payload={'title': 'AC-L1 ' + name}, expected=201)['json']['id']
        self.registry['sessions'][sid] = name
        self.registry['attachments'][sid] = []
        self.registry_save()
        announce('AC-L1 own session registered', json.dumps(dict(session_id=sid, label=name, output=str(self.output))))
        return sid

    def upload(self, sid, label):
        require(sid in self.registry['sessions'], 'session not owned')
        fixture = HERE / 'fixtures/comparison.txt'
        manifest, body, ctype = multipart_single(dict(source_expectation=dict(path=str(fixture), sha256=digest(fixture.read_bytes()), upload_filename='AC-L1-' + label + '.txt')))
        result = self.http.request('POST', f'/api/v1/sessions/{sid}/attachments', data=body, content_type=ctype, expected=202)['json']
        require(len(result['items']) == 1 and result['items'][0].get('attachment'), 'upload failed')
        item = result['items'][0]['attachment']
        require(item['session_id'] == sid and item['source_hash'] == digest(fixture.read_bytes()), 'upload identity mismatch')
        self.registry['attachments'][sid].append(item['id'])
        self.registry_save()
        return item

    def attachment(self, sid, aid):
        require(aid in self.registry['attachments'].get(sid, []), 'attachment not owned')
        return self.get(f'/api/v1/sessions/{sid}/attachments/{aid}')

    def ready(self, sid, item, seconds=25):
        until = time.monotonic() + seconds
        while True:
            current = self.attachment(sid, item['id'])
            if current['parse_status'] not in ('queued', 'parsing'):
                break
            require(time.monotonic() < until, 'parser ready deadline exceeded')
            time.sleep(0.5)
        require(current['parse_status'] == 'ready', 'TXT parser not ready')
        return current

    def task(self, sid, aid):
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url
        from app.core.config import Settings
        require(aid in self.registry['attachments'].get(sid, []), 'task not owned')
        if self.engine is None:
            config = Settings(_env_file=self.env_file)
            self.engine = create_engine(make_url(config.database_url).set(database=DB), connect_args={'options': '-c default_transaction_read_only=on -c statement_timeout=5000'})
        with self.engine.connect() as connection:
            identity = connection.execute(text("SELECT current_database(), current_setting('transaction_read_only')")).one()
            require(identity[0] == DB and identity[1] == 'on', 'DB not scoped/read-only')
            row = connection.execute(text('SELECT a.id AS attachment_id,a.session_id,a.parse_status,a.current_attempt_id,a.current_generation_id,t.id AS task_id,t.status AS task_status,t.stage AS task_stage,s.status AS step_status,o.published_at,o.cancelled_at FROM attachments a JOIN tasks t ON t.attachment_id=a.id JOIN attachment_attempts p ON p.id=a.current_attempt_id JOIN task_steps s ON s.id=p.step_id LEFT JOIN task_outbox o ON o.step_id=s.id WHERE a.id=:aid AND a.session_id=:sid ORDER BY o.dispatch_no DESC LIMIT 1'), dict(aid=aid, sid=sid)).mappings().one()
            return dict(database=DB, transaction_read_only=True, **{k: str(v) if v is not None else None for k, v in row.items()})

    def submit(self, sid, items, question):
        require(sid in self.registry['sessions'] and all((x['id'] in self.registry['attachments'][sid] for x in items)), 'question not owned')
        require(len(self.runs) < 4, 'QA budget exceeded')
        payload = dict(request_id=str(uuid4()), question=question, knowledge_base_ids=[], attachment_ids=[x['id'] for x in items])
        started = time.monotonic()
        result = self.http.request('POST', f'/api/v1/sessions/{sid}/questions', payload=payload, expected=202)['json']
        rid = result['assistant_message']['id']
        self.runs.append(rid)
        return dict(session_id=sid, question=payload, submission=result, started_monotonic=started, run_id=rid)

    def wait(self, rid, waiting=False, seconds=68):
        until = time.monotonic() + seconds
        while True:
            run = self.get('/api/v1/runs/' + rid)
            if waiting and run.get('diagnostics', {}).get('attachment_parsing', {}).get('waiting') is True:
                return run
            if run['run_state'] in TERMINAL:
                require(not waiting, 'run ended before actual wait')
                return run
            require(time.monotonic() < until, 'QA deadline exceeded')
            time.sleep(0.3 if waiting else 0.75)

    def finish(self, raw):
        rid = raw['run_id']
        raw['terminal'] = self.wait(rid)
        raw['elapsed_seconds'] = time.monotonic() - raw['started_monotonic']
        raw['context'] = self.get('/api/v1/runs/' + rid + '/context')
        raw['events'] = self.http.request('GET', '/api/v1/runs/' + rid + '/events', sse_run_id=rid)

    def late(self, raw, item):
        sid, rid = (raw['session_id'], raw['run_id'])
        raw['late_attachment'] = self.ready(sid, item)
        raw['after_late_ready'] = self.get('/api/v1/runs/' + rid)
        raw['task_after'] = self.task(sid, item['id'])
        frozen = urlencode(dict(version=item['source_hash'], attempt_id=item['attempt_id'], generation_id=item['generation_id']))
        raw['source_after'] = self.get(f"/api/v1/sessions/{sid}/attachments/{item['id']}/source?" + frozen)
        raw['original_after'] = self.http.request('GET', f"/api/v1/sessions/{sid}/attachments/{item['id']}/original?" + urlencode(dict(version=item['source_hash'])))
        require(raw['original_after']['sha256'] == item['source_hash'], 'source original changed')

    def export(self):
        target = self.observations / 'raw'
        target.mkdir()
        for rid in self.runs:
            source = self.root / 'observations-raw-r2' / rid
            until = time.monotonic() + 6
            while not (source / 'observation-summary.json').is_file():
                require(time.monotonic() < until, 'observer summary missing: ' + rid)
                time.sleep(0.1)
            shutil.copytree(source, target / rid)
        spec = importlib.util.spec_from_file_location('ac_l1_export', self.root / 'export_observations.py')
        exporter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exporter)
        exporter.export(target, self.observations / 'receipts', self.runtime, {})
        counts = {k: 0 for k in ('main_model', 'rewrite', 'embedding', 'rerank', 'kb_retrieval', 'vector_search')}
        results = []
        for case in self.cases:
            rid = case['raw']['run_id']
            observation = read_json(target / rid / 'observation-summary.json')
            before = read_json(target / rid / 'database-before.json')
            after = read_json(target / rid / 'database-after.json')
            require(observation['observation_only'] and observation['before_observed'] and (before['session_id'] == case['raw']['session_id'] == after['session_id']), 'observer scope incomplete')
            require(before['document_ids'] == after['document_ids'] and before['knowledge_base_ids'] == after['knowledge_base_ids'], 'KB/document DB state changed')
            try:
                result = assess_case(case, observation['counters'])
            except Exception as error:
                result = dict(id=case['id'], passed=False, error=str(error), run_id=rid)
            results.append(result)
            save(self.output / 'cases' / case['id'] / 'raw.json', case['raw'])
            save(self.output / 'cases' / case['id'] / 'result.json', result)
        for rid in self.runs:
            for key, value in read_json(target / rid / 'observation-summary.json')['counters'].items():
                counts[key] += value
        require(counts['main_model'] <= 2, 'model budget exceeded')
        save(self.output / 'summary.json', dict(provenance='actual_http', integration_commit=self.runtime['integration_commit'], runtime_source_drift='Mounted retrieval.py JSON/PDF location prompt differs from startup identity; TXT prompt unchanged.', cases=results, actual_observer_counts=counts, unique_qa_runs=len(self.runs), http_requests=self.http.count, reuse=self.reuse, pause_phases=self.guard.records, all_cases_passed=all((x['passed'] for x in results)), uncovered=['natural 24h TTL', 'kill-worker recovery', 'no_text_content', 'partial focused model answer'], no_db_fixture=True, no_kb_writes=True, no_services_restarted=True))

def run(args):
    raise RuntimeError("Historical live collector disabled; adapt and validate Wenyuan runtime identity before use.")
    c = Collector(args.runtime, args.output, args.observations, args.env_file)
    state = inspect_worker()
    identity = worker_identity(state)
    pinned = c.runtime['worker_process_identity']
    require(identity['pid'] == pinned['pid'] and identity['started_at'] == pinned['started_at'] and (identity['image'] == pinned['image_sha256']), 'worker differs from r2 identity')
    require(not state['State']['Paused'], 'worker paused unexpectedly')
    queue_code = "from app.worker.celery_app import create_celery_app; from app.core.config import Settings; import json; a=create_celery_app(Settings()); i=a.control.inspect(destination=['chat35@acceptance'],timeout=3); print(json.dumps(dict(queues=i.active_queues(),active=i.active())))"
    queues = json.loads(command(['docker', 'exec', WORKER, 'python', '-c', queue_code]))
    require(set(queues['queues']) == {'chat35@acceptance'} and [x['name'] for x in queues['queues']['chat35@acceptance']] == [QUEUE], 'queue mismatch')
    require(queues['active'] == {'chat35@acceptance': []}, 'worker has active work')
    save(c.output / 'identity-before.json', dict(worker=identity, queues=queues, observed_at=datetime.now(UTC).isoformat()))
    c.guard = WorkerGuard(c.output / 'worker-safety', identity)
    try:
        partial_sid = c.session('partial-selected-comparison')
        preparsed = c.ready(partial_sid, c.upload(partial_sid, 'available'))
        for name in ('stop-during-wait', 'deadline-late-ready', 'partial-selected-comparison'):
            sid = partial_sid if name == 'partial-selected-comparison' else c.session(name)
            with c.guard.paused(name):
                item = c.upload(sid, name)
                require(item['parse_status'] == 'queued', 'upload not queued during pause')
                items = [preparsed, item] if name == 'partial-selected-comparison' else [item]
                question = '比较这两个附件的采购总额，必须同时依据两份附件；缺少任一方时请明确无法比较。' if len(items) == 2 else '附件中的采购总额是多少？请只依据本轮附件回答。'
                raw = c.submit(sid, items, question)
                raw['queued'] = item
                if len(items) == 2:
                    raw['preparsed'] = preparsed
                raw['waiting'] = c.wait(raw['run_id'], waiting=True, seconds=8)
                if name == 'stop-during-wait':
                    raw['replay'] = c.http.request('POST', f'/api/v1/sessions/{sid}/questions', payload=raw['question'], expected=202)['json']
                    stopped = time.monotonic()
                    raw['stop'] = c.http.request('POST', '/api/v1/runs/' + raw['run_id'] + '/stop')['json']
                    c.finish(raw)
                    raw['stop_elapsed_seconds'] = time.monotonic() - stopped
                    raw['reconnect'] = c.http.request('GET', '/api/v1/runs/' + raw['run_id'] + '/events?' + urlencode(dict(after=raw['run_id'] + ':2147483647')), sse_run_id=raw['run_id'])
                else:
                    c.finish(raw)
                raw['task_while_paused'] = c.task(sid, item['id'])
                require(c.attachment(sid, item['id'])['parse_status'] == 'queued', 'paused parser completed')
            c.late(raw, item)
            c.cases.append(dict(id=name, raw=raw))
            save(c.output / 'checkpoints' / (name + '.json'), raw)
            print(json.dumps(dict(case=name, run_id=raw['run_id'], state=raw['terminal']['run_state'], seconds=raw['elapsed_seconds'])), flush=True)
        raw = c.cases[1]['raw']
        reuse = c.submit(raw['session_id'], [raw['late_attachment']], '附件中的采购总额是多少？请引用实际附件内容回答。')
        c.finish(reuse)
        reuse['old_run_after_reuse'] = c.get('/api/v1/runs/' + raw['run_id'])
        require(stable_run(raw['terminal']) == stable_run(reuse['old_run_after_reuse']), 'reuse changed old deadline answer')
        c.reuse = dict(run_id=reuse['run_id'], state=reuse['terminal']['run_state'], old_run_immutable=True)
        save(c.output / 'reuse.json', reuse)
        c.export()
        require(read_json(c.output / 'summary.json')['all_cases_passed'], 'actual lifecycle case failed; retained evidence preserved')
    finally:
        current = inspect_worker()
        worker_identity(current, identity)
        if current['State']['Paused']:
            command(['docker', 'unpause', WORKER])
        current = inspect_worker()
        worker_identity(current, identity)
        require(not current['State']['Paused'], 'final worker paused')
        if c.engine is not None:
            c.engine.dispose()
        save(c.output / 'restart-safe.json', dict(worker=identity, paused=False, http_db_complete=True, observed_at=datetime.now(UTC).isoformat()))
        announce('AC-L1 HTTP/DB complete; restart-safe', 'All AC-L1 HTTP/DB work has ended; exact acceptance worker is running and unpaused, every pause guard released. No further HTTP or DB access will be performed by this dispatch. Offline evidence checks, tests and local commit remain.')

def verify_bundle(evidence):
    """Offline only: bind all conclusions to retained HTTP bytes and scoped observer receipts."""
    from observations import DirectoryObservations, model_capture, scoped
    evidence = Path(evidence)
    manifest = evidence / 'SHA256SUMS.json'
    if manifest.exists():
        for entry in read_json(manifest)['files']:
            path = evidence / entry['path']
            require(path.resolve().is_relative_to(evidence.resolve()) and path.is_file(), 'evidence manifest path missing/unsafe')
            require(path.stat().st_size == entry['size_bytes'] and digest(path.read_bytes()) == entry['sha256'], 'retained evidence checksum mismatch: ' + entry['path'])
    actual = evidence / 'actual'
    observations = evidence / 'observations-lifecycle-l1'
    runtime = read_json(actual / 'runtime.json')
    DirectoryObservations(observations / 'receipts').preflight(runtime)
    journal = [read_json(p) for p in sorted((actual / 'http').glob('*.json'))]
    require(journal and [x['seq'] for x in journal] == list(range(1, len(journal) + 1)), 'journal sequence gap')
    decoded = []
    for entry in journal:
        body = base64.b64decode(entry['response_body_base64'], validate=True)
        require(digest(body) == entry['response_sha256'] and entry['error_type'] is None, 'HTTP hash/error mismatch')
        require(entry['status_code'] in (200, 201, 202), 'unexpected HTTP status')
        request = entry['request_body_base64']
        if request is not None:
            request = base64.b64decode(request, validate=True)
            require(digest(request) == entry['request_sha256'], 'HTTP request hash mismatch')
        try:
            value = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            value = None
        decoded.append((entry, value, body, request))

    def bound(method, path, value):
        require(any((x['method'] == method and x['path'] == path and (v == value) for x, v, _, _ in decoded)), 'value not bound to HTTP journal: ' + path)
    registry = read_json(sorted((actual / 'registry').glob('*.json'))[-1])
    require(len(registry['sessions']) == 3 and sum(map(len, registry['attachments'].values())) == 4, 'own session/attachment budget mismatch')
    require({p.name for p in (actual / 'cases').iterdir()} == {'stop-during-wait', 'deadline-late-ready', 'partial-selected-comparison'}, 'lifecycle case coverage incomplete')
    cases = []
    counts = {k: 0 for k in ('main_model', 'rewrite', 'embedding', 'rerank', 'kb_retrieval', 'vector_search')}
    run_ids = set()
    for directory in sorted((actual / 'cases').iterdir()):
        raw = read_json(directory / 'raw.json')
        rid, sid = (raw['run_id'], raw['session_id'])
        run_ids.add(rid)
        require(sid in registry['sessions'] and set(raw['question']['attachment_ids']) <= set(registry['attachments'][sid]), 'case not registered/owned')
        bound('POST', f'/api/v1/sessions/{sid}/questions', raw['submission'])
        require(any((x['method'] == 'POST' and x['path'] == f'/api/v1/sessions/{sid}/questions' and (json.loads(request) == raw['question']) for x, _, _, request in decoded)), 'question payload differs from request bytes')
        for key in ('waiting', 'terminal', 'after_late_ready'):
            bound('GET', '/api/v1/runs/' + rid, raw[key])
        bound('GET', '/api/v1/runs/' + rid + '/context', raw['context'])
        item = raw['queued']
        aid = item['id']
        require(any((v and x['method'] == 'POST' and (x['path'] == f'/api/v1/sessions/{sid}/attachments') and any((y.get('attachment') == item for y in v.get('items', []))) for x, v, _, _ in decoded)), 'queued item not bound to upload')
        bound('GET', f'/api/v1/sessions/{sid}/attachments/{aid}', raw['late_attachment'])
        for key in ('task_while_paused', 'task_after'):
            require(raw[key]['attachment_id'] == aid and raw[key]['session_id'] == sid and (raw[key]['current_attempt_id'] == item['attempt_id']) and (raw[key]['current_generation_id'] == item['generation_id']), 'DB task scope mismatch')
        frozen = urlencode(dict(version=item['source_hash'], attempt_id=item['attempt_id'], generation_id=item['generation_id']))
        bound('GET', f'/api/v1/sessions/{sid}/attachments/{aid}/source?' + frozen, raw['source_after'])
        require(raw['source_after']['attachment_id'] == aid and raw['source_after']['session_id'] == sid and (raw['source_after']['attempt_id'] == item['attempt_id']) and (raw['source_after']['generation_id'] == item['generation_id']), 'source generation drift')
        original = base64.b64decode(raw['original_after']['body_base64'], validate=True)
        require(digest(original) == item['source_hash'] and any((x['path'] == f'/api/v1/sessions/{sid}/attachments/{aid}/original?' + urlencode(dict(version=item['source_hash'])) and b == original for x, _, b, _ in decoded)), 'original bytes not bound to HTTP')
        event_bytes = base64.b64decode(raw['events']['body_base64'], validate=True)
        require(any((x['path'] == '/api/v1/runs/' + rid + '/events' and b == event_bytes for x, _, b, _ in decoded)), 'SSE not bound to journal')
        parser = SSECollector(rid)
        parser.feed(event_bytes)
        require(parser.events == raw['events']['events'] and parser.last_seq == raw['terminal']['last_seq'], 'parsed SSE differs from wire/terminal sequence')
        waits = [e['envelope']['data'] for e in parser.events if e['event'] == 'attachment_parsing']
        require(waits and any((v['waiting'] is True for v in waits)), 'no real waiting SSE retained')
        require(all((0 <= v['timeout_seconds'] <= 60 for v in waits)), 'SSE exceeds wait ceiling')
        if directory.name == 'stop-during-wait':
            bound('POST', '/api/v1/runs/' + rid + '/stop', raw['stop'])
            bound('POST', f'/api/v1/sessions/{sid}/questions', raw['replay'])
            reconnect = base64.b64decode(raw['reconnect']['body_base64'], validate=True)
            require(any((x['path'].startswith('/api/v1/runs/' + rid + '/events?') and b == reconnect for x, _, b, _ in decoded)), 'reconnect bytes not retained')
            check = SSECollector(rid)
            check.feed(reconnect)
            require(check.terminal and check.events == raw['reconnect']['events'], 'reconnect parse differs')
        else:
            require(waits[-1]['waiting'] is False and waits[-1]['timeout_seconds'] == 0, 'no actual deadline-end SSE')
            require(waits[0]['timeout_seconds'] >= 59, 'wait did not begin near 60 seconds')
        summary = read_json(observations / 'raw' / rid / 'observation-summary.json')
        before = read_json(observations / 'raw' / rid / 'database-before.json')
        after = read_json(observations / 'raw' / rid / 'database-after.json')
        require(summary['run_id'] == rid and summary['observation_only'] and summary['before_observed'], 'observer summary incomplete')
        require(before['session_id'] == after['session_id'] == sid and before['document_ids'] == after['document_ids'] and (before['knowledge_base_ids'] == after['knowledge_base_ids']), 'observer DB scope/write mismatch')
        receipt = read_json(observations / 'receipts' / (rid + '.json'))
        require(receipt['model_receipts'] == [] and not list((observations / 'raw' / rid).glob('model-boundary.*.json')), 'zero call case has model invocation receipt')
        for kind in ('retrieval', 'database'):
            scoped(receipt[kind + '_receipt'], kind, run_id=rid, session_id=sid, runtime=runtime, provenance='live_observation')
        result = assess_case(dict(id=directory.name, raw=raw), summary['counters'])
        cases.append(result)
        require(result == read_json(directory / 'result.json'), 'retained case verdict differs')
        for key in counts:
            counts[key] += summary['counters'][key]
    reuse = read_json(actual / 'reuse.json')
    rid, sid = (reuse['run_id'], reuse['session_id'])
    run_ids.add(rid)
    bound('GET', '/api/v1/runs/' + rid, reuse['terminal'])
    bound('GET', '/api/v1/runs/' + rid + '/context', reuse['context'])
    bound('POST', f'/api/v1/sessions/{sid}/questions', reuse['submission'])
    run, context = (reuse['terminal'], reuse['context'])
    require(run['run_state'] == 'succeeded' and context['state'] == 'frozen' and (context['coverage']['model_call_planned'] is True), 'late-ready reuse not successful model run')
    require(context['selected_knowledge_base_ids'] == [] and context['selected_attachment_ids'] == reuse['question']['attachment_ids'], 'reuse scope drift')
    model, count, _ = model_capture(read_json(observations / 'receipts' / (rid + '.json')), run_id=rid, session_id=sid, runtime=runtime, live=True)
    require(count == 1 and model['messages'] == context['prompt_messages'], 'reuse model count/prompt mismatch')
    require('3514.00' in run['content'] and context['cited_ref_nos'] == [1] and (len(context['included']) == 1), 'reuse fact/citation absent')
    reference = context['included'][0]
    require(reference['attachment_id'] == reuse['question']['attachment_ids'][0] and 'procurement_total_yuan: 3514.00' in reference['actual_text'], 'reuse source evidence mismatch')
    deadline = read_json(actual / 'cases/deadline-late-ready/raw.json')
    require(stable_run(deadline['terminal']) == stable_run(reuse['old_run_after_reuse']), 'old timeout run changed on reuse')
    summary = read_json(observations / 'raw' / rid / 'observation-summary.json')
    require(summary['counters']['main_model'] == 1 and all((summary['counters'][k] == 0 for k in counts if k != 'main_model')), 'reuse unexpected extra calls')
    require(len(list((observations / 'raw' / rid).glob('source-context.*.json'))) == 1, 'reuse actual source context missing')
    receipt = read_json(observations / 'receipts' / (rid + '.json'))
    require(len(receipt['source_context_receipts']) == 1, 'reuse source receipt missing')
    source = scoped(receipt['source_context_receipts'][0], 'source_context', run_id=rid, session_id=sid, runtime=runtime, provenance='live_observation')
    require(source['attachment_id'] == reference['attachment_id'] and source['attempt_id'] == reference['attempt_id'] and source['generation_id'] == reference['generation_id'] and source['source_hash'] == reference['source_hash'], 'reuse source receipt identity mismatch')
    require(source['bundle']['text'] == reference['actual_text'], 'reuse model text differs from actual parsed bundle')
    before = read_json(observations / 'raw' / rid / 'database-before.json')
    after = read_json(observations / 'raw' / rid / 'database-after.json')
    require(before['session_id'] == after['session_id'] == sid and before['document_ids'] == after['document_ids'] and before['knowledge_base_ids'] == after['knowledge_base_ids'], 'reuse DB scope/write mismatch')
    for key in counts:
        counts[key] += summary['counters'][key]
    require(counts['main_model'] == 1 and len(run_ids) == 4, 'actual QA/model count mismatch')
    for entry, _, _, _ in decoded:
        path = entry['path']
        if path.startswith('/api/v1/sessions/'):
            require(path.split('/')[4] in registry['sessions'], 'journal accessed non-owned session')
        elif path.startswith('/api/v1/runs/'):
            require(path.split('/')[4] in run_ids, 'journal accessed non-owned run')
        else:
            require(path == '/api/v1/sessions' and entry['method'] == 'POST', 'unexpected API path')
    safe = read_json(actual / 'restart-safe.json')
    require(safe['paused'] is False and safe['http_db_complete'], 'restart-safe proof absent')
    for directory in (actual / 'worker-safety').iterdir():
        require((directory / 'watchdog-started.json').exists(), 'no watchdog startup')
        released = read_json(directory / 'released.json')
        require(released['paused_after'] is False and released['elapsed_seconds'] < 180 and (not released['watchdog_triggered']), 'unsafe pause release')
    summary = read_json(actual / 'summary.json')
    require(summary['actual_observer_counts'] == counts and summary['all_cases_passed'] and (summary['http_requests'] == len(journal)), 'summary mismatch')
    return dict(passed=True, provenance='offline_verification_of_actual_http', cases=cases, reuse_passed=True, actual_observer_counts=counts, http_requests=len(journal), new_http_calls=0, new_db_calls=0)
if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execute', action='store_true')
    p.add_argument('--verify', type=Path)
    p.add_argument('--runtime', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--observations', type=Path)
    p.add_argument('--env-file', type=Path)
    p.add_argument('--recover-watchdog', type=Path)
    p.add_argument('--identity', type=Path)
    args = p.parse_args()
    if args.verify:
        require(not args.execute and (not args.recover_watchdog), 'verify cannot execute runtime operations')
        print(json.dumps(verify_bundle(args.verify), ensure_ascii=False))
    elif args.recover_watchdog:
        require(args.identity is not None, 'watchdog identity required')
        recover_watchdog(args.recover_watchdog, read_json(args.identity))
    else:
        require(args.execute and all((args.runtime, args.output, args.observations, args.env_file)), 'explicit execute and paths required')
        run(args)
