"""Bounded future AC collector; only explicit execute/runtime/observations opens HTTP.

Tests inject an in-memory opener. No default URL, retry, DB access or provider call.
Every attempted case retains raw data and an index even when classification fails.
"""
from __future__ import annotations
import base64
from copy import deepcopy
import json
from pathlib import Path
import time
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4
from common import (ContractBlocked, HERE, TERMINAL, InvalidEvidence, canonical_bytes, digest,
                    pinned_path, require, safe_resource, validate_no_credentials, validate_runtime, write_new)

MAX_RESPONSE_BYTES = 32*1024*1024


class SSECollector:
    """Validate envelope identity/sequence and stop at a terminal frame, not EOF."""
    def __init__(self, run_id):
        self.run_id = run_id
        self.events = []
        self.pending = b''
        self.terminal = False
        self.last_seq = -1
        self.session_id = None

    def feed(self, chunk):
        self.pending += chunk
        require(len(self.pending) <= MAX_RESPONSE_BYTES, 'SSE frame byte budget exceeded')
        # CRLF may be split across read1 calls; normalize only once a line is complete.
        while True:
            lines = self.pending.splitlines(keepends=True)
            end = 0
            frame_end = None
            for line in lines:
                if not line.endswith(bytes((10,))):
                    break
                end += len(line)
                if line.rstrip(bytes((13,10))) == b'':
                    frame_end = end
                    break
            if frame_end is None:
                return
            frame, self.pending = self.pending[:frame_end], self.pending[frame_end:]
            event, event_id, data = 'message', None, []
            for line in frame.decode('utf-8').splitlines():
                if not line or line.startswith(':'):
                    continue
                field, _, value = line.partition(':')
                if value.startswith(' '):
                    value = value[1:]
                if field == 'event':
                    event = value
                elif field == 'id':
                    event_id = value
                elif field == 'data':
                    data.append(value)
            if not data:
                continue
            envelope = json.loads(chr(10).join(data))
            require(envelope.get('version') == 1 and envelope.get('run_id') == self.run_id, 'SSE run/version mismatch')
            seq = envelope.get('seq')
            require(type(seq) is int and seq >= 0 and seq > self.last_seq and event_id == self.run_id+':'+str(seq), 'invalid/duplicate SSE sequence/cursor')
            require(isinstance(envelope.get('session_id'),str) and envelope['session_id'], 'SSE session missing')
            if self.session_id is not None:
                require(envelope['session_id'] == self.session_id, 'SSE session identity changed')
            self.session_id = envelope['session_id']
            require(isinstance(envelope.get('data'),dict), 'SSE data must be an object')
            self.last_seq = seq
            self.events.append(dict(event=event,id=event_id,envelope=envelope))
            body = envelope['data']
            self.terminal = (event == 'run_finished' and body.get('run_state') in TERMINAL) or (event == 'snapshot' and body.get('message',{}).get('run_state') in TERMINAL)
            if self.terminal:
                return


class HttpJournal:
    def __init__(self, base_url, output, *, http_budget, io_timeout=5, response_seconds=30):
        import urllib.request
        self.base_url = base_url.rstrip('/')
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False)
        self.budget = http_budget
        self.count = 0
        self.log = []
        self.io_timeout, self.response_seconds = io_timeout, response_seconds
        require(0 < io_timeout <= 65 and 0 < response_seconds <= 65, 'invalid response time budget')
        self.actual_calls = dict(http=0, main_model=None, ocr=None, mineru=None)
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                raise ContractBlocked('redirect refused: unapproved evidence origin')
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, *, payload=None, data=None, content_type=None, expected=200, sse_run_id=None):
        import urllib.request
        import urllib.error
        require(path.startswith('/api/v1/') and not urlsplit(path).scheme and not urlsplit(path).netloc, 'not an approved API-relative path')
        require(self.count < self.budget, 'HTTP request budget exhausted')
        headers = {'Accept':'text/event-stream' if sse_run_id else 'application/json'}
        if payload is not None:
            validate_no_credentials(payload)
            data = json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf-8')
            content_type = 'application/json'
        if content_type:
            headers['Content-Type'] = content_type
        self.count += 1
        sequence = self.count
        self.actual_calls['http'] += 1
        request = urllib.request.Request(self.base_url+path, data=data, headers=headers, method=method)
        status, body, metadata = None, bytearray(), {}
        error_name, result, failure = None, None, None
        parser = SSECollector(sse_run_id) if sse_run_id else None
        started = time.monotonic()
        try:
            try:
                response = self.opener.open(request, timeout=min(self.io_timeout,self.response_seconds))
            except urllib.error.HTTPError as error:
                response = error
            with response:
                status = response.code
                metadata = {k:response.headers[k] for k in ('ETag','Content-Type') if k in response.headers}
                use_sse = parser if status == expected and 'text/event-stream' in metadata.get('Content-Type','') else None
                while True:
                    if time.monotonic()-started >= self.response_seconds:
                        raise TimeoutError('response wall-clock budget exhausted')
                    remaining = MAX_RESPONSE_BYTES+1-len(body)
                    require(remaining > 0, 'response exceeds evidence byte budget')
                    # read1 returns available bytes; read(size) can wait indefinitely on a live SSE.
                    chunk = response.read1(min(4096, remaining))
                    if not chunk:
                        break
                    body.extend(chunk)
                    require(len(body) <= MAX_RESPONSE_BYTES, 'response exceeds evidence byte budget')
                    if use_sse:
                        use_sse.feed(chunk)
                        if use_sse.terminal:
                            break
                if parser and status == expected:
                    require(use_sse is not None, 'events response is not text/event-stream')
                    require(parser.terminal, 'SSE ended without a terminal run/snapshot event')
            require(status == expected, 'unexpected HTTP status '+str(status))
            raw = bytes(body)
            if raw and ('json' in metadata.get('Content-Type','') or parser):
                validate_no_credentials(raw.decode('utf-8'))
            value = json.loads(raw) if 'json' in metadata.get('Content-Type','') else None
            if value is not None:
                validate_no_credentials(value)
            result = dict(status_code=status,body_base64=base64.b64encode(raw).decode('ascii'),sha256=digest(raw),
                response_headers=metadata,etag=metadata.get('ETag'),json=value,
                events=deepcopy(parser.events) if parser else None,terminal_seen=parser.terminal if parser else None)
        except Exception as error:
            error_name, failure = type(error).__name__, error
        finally:
            raw = bytes(body)
            record = dict(seq=sequence,method=method,path=path,status_code=status,response_headers=metadata,
                request_content_type=content_type,request_sha256=digest(data) if data is not None else None,
                request_body_base64=base64.b64encode(data).decode('ascii') if data is not None else None,
                response_sha256=digest(raw),response_body_base64=base64.b64encode(raw).decode('ascii'),error_type=error_name,
                terminal_seen=parser.terminal if parser else None,elapsed_seconds=round(time.monotonic()-started,6))
            # Do not log auth/cookies; redact nothing into a false successful raw record.
            # Credential-shaped response data is rejected before durable retention.
            validate_no_credentials(record)
            if raw and ('json' in metadata.get('Content-Type','') or parser):
                validate_no_credentials(raw.decode('utf-8',errors='replace'))
                if 'json' in metadata.get('Content-Type',''):
                    try:
                        validate_no_credentials(json.loads(raw))
                    except json.JSONDecodeError:
                        pass  # Partial/error JSON is still important raw evidence.
            write_new(self.output/(str(sequence).zfill(5)+'.json'),record,preparation_only=False)
            self.log.append(record)
        if failure is not None:
            raise failure
        return result


def multipart_single(spec):
    f = spec['source_expectation']
    boundary = 'ac-c-'+uuid4().hex
    crlf = bytes((13,10))
    line = chr(13)+chr(10)
    manifest = dict(request_id=str(uuid4()),client_ids=[str(uuid4())],parser_overrides={})
    header = (f'--{boundary}'+line+'Content-Disposition: form-data; name="manifest"'+line+line).encode()
    filename = f['upload_filename']
    require(not any(c in filename for c in (chr(34),chr(13),chr(10))), 'invalid fixture filename')
    file_header = (f'--{boundary}'+line+f'Content-Disposition: form-data; name="files"; filename="{filename}"'+line+'Content-Type: application/octet-stream'+line+line).encode()
    data = pinned_path(f['path']).read_bytes()
    require(digest(data) == f['sha256'], 'fixture changed before upload')
    body = header+json.dumps(manifest,separators=(',',':')).encode()+crlf+file_header+data+crlf+(f'--{boundary}--').encode()+crlf
    return manifest,body,'multipart/form-data; boundary='+boundary


def collect_one(http, adapter, spec, *, raw=None, status_polls=60, run_polls=120, sleep=time.sleep):
    raw = {} if raw is None else raw
    require(0 < status_polls <= 60 and 0 < run_polls <= 120, 'poll budget out of bounds')
    def get(key, method, path, **kwargs):
        response = http.request(method,path,**kwargs)
        raw[key] = response['json']
        return raw[key]
    session = get('session','POST','/api/v1/sessions',payload={'title':'AC '+spec['id']},expected=201)
    sid = session['id']
    manifest,body,ctype = multipart_single(spec)
    raw['upload_manifest'] = manifest
    upload = get('upload','POST',f'/api/v1/sessions/{sid}/attachments',data=body,content_type=ctype,expected=202)
    require(upload['request_id'] == manifest['request_id'] and len(upload['items']) == 1, 'upload per-item result mismatch')
    item = upload['items'][0]
    require(item['client_id'] == manifest['client_ids'][0] and bool(item.get('attachment')) != bool(item.get('error')), 'invalid upload item')
    require(item.get('attachment') is not None, 'per-item upload failed')
    aid = item['attachment']['id']
    for i in range(status_polls):
        status = get('attachment','GET',f'/api/v1/sessions/{sid}/attachments/{aid}')
        if status['parse_status'] not in ('queued','parsing'):
            break
        if i+1 < status_polls:
            sleep(1)
    require(status['parse_status'] in ('ready','partially_ready'), 'classification='+status['parse_status']+'; positive case not ready')
    question = dict(request_id=str(uuid4()),question=spec['question'],attachment_ids=[aid],knowledge_base_ids=[])
    raw['question'] = question
    result = get('submission','POST',f'/api/v1/sessions/{sid}/questions',payload=question,expected=202)
    rid = result['assistant_message']['id']
    for i in range(run_polls):
        run = get('run','GET',f'/api/v1/runs/{rid}')
        if run['run_state'] in TERMINAL:
            break
        if i+1 < run_polls:
            sleep(1)
    # Collect terminal error events and context before classifying a failed run.
    failures = []
    actions = [('events',f'/api/v1/runs/{rid}/events'),('context',f'/api/v1/runs/{rid}/context')]
    for key,path in actions:
        try:
            if key == 'events':
                # Omit after, or use run_id:0; bare after=0 is an invalid cursor.
                raw[key] = http.request('GET',path,sse_run_id=rid)
            else:
                get(key,'GET',path)
        except Exception as error:
            failures.append(key+': '+type(error).__name__+': '+str(error))
    frozen = urlencode(dict(version=status['source_hash'],attempt_id=status['attempt_id'],generation_id=status['generation_id']))
    for key,path in [('source',f'/api/v1/sessions/{sid}/attachments/{aid}/source?{frozen}'),
                     ('original',f'/api/v1/sessions/{sid}/attachments/{aid}/original?'+urlencode(dict(version=status['source_hash'])))]:
        try:
            response = http.request('GET',path)
            raw[key] = response['json'] if key == 'source' else response
        except Exception as error:
            failures.append(key+': '+type(error).__name__+': '+str(error))
    raw['resources'] = []
    if 'source' in raw:
        try:
            resources = adapter.resource_descriptors(raw['source'])
            require(len(resources) <= 64, 'resource budget exceeded')
            for resource in resources:
                name = safe_resource(resource['name'])
                try:
                    received = http.request('GET',f'/api/v1/sessions/{sid}/attachments/{aid}/resources/'+quote(name,safe='/')+'?'+frozen)
                    raw['resources'].append(dict(name=name,**received))
                except Exception as error:
                    failures.append('resource '+name+': '+type(error).__name__+': '+str(error))
        except Exception as error:
            failures.append('resources: '+type(error).__name__+': '+str(error))
    try:
        raw['observations'] = adapter.supplementary_observations(rid)
    except Exception as error:
        failures.append('observations: '+type(error).__name__+': '+str(error))
    raw['collection_errors'] = failures
    require(run['run_state'] == 'succeeded', 'classification='+str(run['run_state']))
    if failures:
        raise ContractBlocked('; '.join(failures))
    return raw


def execute(*,base_url,runtime,output,adapter,plan, specs=None):
    validate_runtime(runtime,base_url)
    adapter.preflight(runtime)
    require(adapter.ready and adapter.contract_id, 'Q2 adapter is not frozen')
    specs = __import__('common').read_json(HERE/'questions.json')['cases'] if specs is None else specs
    require(0 < len(specs) <= 35, 'attachment case budget out of bounds')
    http = HttpJournal(base_url,output,http_budget=plan['attachment35_budget']['http_maximum'])
    results, outcomes = [], []
    known_model_calls = 0
    unknown_model_cases = 0
    try:
        for spec in specs:
            raw, start = {}, len(http.log)
            case, error_info = None, None
            try:
                collect_one(http,adapter,spec,raw=raw)
            except Exception as error:
                error_info = dict(classification='blocked' if isinstance(error,ContractBlocked) else 'failed',type=type(error).__name__,reason=str(error))
            raw['http_journal'] = deepcopy(http.log[start:])
            try:
                observed = adapter.main_model_call_count(raw,runtime)
                known_model_calls += observed
            except Exception:
                unknown_model_cases += 1
            if error_info is None:
                try:
                    case = adapter.normalize(raw=raw,spec=spec,runtime=runtime)
                except Exception as error:
                    error_info = dict(classification='blocked' if isinstance(error,ContractBlocked) else 'failed',type=type(error).__name__,reason=str(error))
            # Always retain raw even after an exception; all bytes use base64, never decoded guesses.
            raw_path = Path(output)/(spec['id']+'.raw.json')
            write_new(raw_path,raw,preparation_only=False)
            index = dict(case_id=spec['id'],raw_filename=raw_path.name,raw_sha256=digest(raw_path.read_bytes()),
                http_journal_sha256=digest(canonical_bytes(raw['http_journal'])),error=error_info,normalized=case is not None)
            write_new(Path(output)/(spec['id']+'.index.json'),index,preparation_only=False)
            if case is not None:
                results.append(case)
                write_new(Path(output)/(spec['id']+'.json'),case,preparation_only=False)
            outcomes.append(index)
    except Exception as error:
        error.actual_calls = dict(http.actual_calls)
        raise
    finally:
        http.actual_calls['main_model'] = known_model_calls if unknown_model_cases == 0 else None
        write_new(Path(output)/'execution-summary.json',dict(actual_calls=http.actual_calls,known_main_model_calls=known_model_calls,
            unknown_model_cases=unknown_model_cases,completed=len(results),attempted=len(outcomes),cases=outcomes,
            acceptance_passed=False,note='Collection is not acceptance; null counts mean unknown; run checker/semantic review/four-mode and lifecycle checks separately.'),preparation_only=False)
    return dict(cases=results,outcomes=outcomes,actual_calls=http.actual_calls,collection_complete=len(results)==len(specs),acceptance_passed=False)
