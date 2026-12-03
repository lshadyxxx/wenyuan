"""No sockets: bounded HTTP/SSE and replay tests use only in-memory fake responses."""
import base64
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

QA = Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa'
sys.path.insert(0,str(QA))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ContractBlocked, InvalidEvidence, canonical_bytes, digest, read_json, write_new
from live import HttpJournal, SSECollector, collect_one, execute, multipart_single
from plan import build_plan
from replay import replay
from wire_samples import sample_wire

RID = '50000000-0000-0000-0000-000000000001'
SID = '20000000-0000-0000-0000-000000000001'


def event_bytes(*, run=RID, session=SID, seq=1, kind='run_finished', state='succeeded', crlf=False):
    envelope = dict(version=1,run_id=run,session_id=session,seq=seq,time='2026-10-28T00:00:00Z',
        data=dict(message=dict(run_state=state)) if kind == 'snapshot' else dict(run_state=state))
    line = chr(13)+chr(10) if crlf else chr(10)
    return (f'id: {run}:{seq}'+line+'event: '+kind+line+'data: '+json.dumps(envelope,ensure_ascii=False)+line*2).encode()


class MemoryResponse:
    def __init__(self, chunks, *, status=200, content_type='text/event-stream', unexpected_eof=False):
        self.chunks = list(chunks)
        self.code = status
        self.headers = {'Content-Type':content_type,'Set-Cookie':'never-retained'}
        self.closed = False
        self.unexpected_eof = unexpected_eof
    def __enter__(self):
        return self
    def __exit__(self,*args):
        self.closed = True
    def read1(self,n):
        if not self.chunks:
            if self.unexpected_eof:
                raise AssertionError('collector read after terminal')
            return b''
        chunk = self.chunks.pop(0)
        if isinstance(chunk,BaseException):
            raise chunk
        if len(chunk) > n:
            self.chunks.insert(0,chunk[n:])
            chunk = chunk[:n]
        return chunk


class SSETests(unittest.TestCase):
    def test_fragmented_crlf_multibyte_terminal_does_not_wait_eof(self):
        payload = event_bytes(crlf=True)
        parser = SSECollector(RID)
        for byte in payload:
            parser.feed(bytes((byte,)))
        self.assertTrue(parser.terminal)
        self.assertEqual(parser.session_id,SID)
        self.assertEqual(parser.last_seq,1)

    def test_snapshot_terminal_and_failed_terminal(self):
        for kind,state in [('snapshot','succeeded'),('run_finished','failed'),('run_finished','cancelled'),('run_finished','interrupted')]:
            parser = SSECollector(RID)
            parser.feed(event_bytes(kind=kind,state=state))
            self.assertTrue(parser.terminal)

    def test_wrong_run_and_duplicate_sequences_refused(self):
        parser = SSECollector(RID)
        with self.assertRaises(InvalidEvidence):
            parser.feed(event_bytes(run='foreign'))
        parser = SSECollector(RID)
        progress = event_bytes(kind='run_started',state='running')
        parser.feed(progress)
        with self.assertRaises(InvalidEvidence):
            parser.feed(progress)

    def test_comment_keepalive_is_not_terminal(self):
        parser = SSECollector(RID)
        parser.feed(b': keepalive'+bytes((10,10)))
        self.assertFalse(parser.terminal)
        self.assertEqual(parser.events,[])


class HttpJournalTests(unittest.TestCase):
    def journal(self, folder, **kwargs):
        return HttpJournal('http://127.0.0.1:1',Path(folder)/'new',http_budget=2,**kwargs)

    def test_terminal_event_stops_read_and_closes_with_raw_body(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            payload = event_bytes()
            response = MemoryResponse([payload],unexpected_eof=True)
            with patch.object(http.opener,'open',return_value=response) as opened:
                result = http.request('GET',f'/api/v1/runs/{RID}/events',sse_run_id=RID)
            self.assertTrue(response.closed)
            self.assertTrue(result['terminal_seen'])
            self.assertEqual(base64.b64decode(result['body_base64']),payload)
            self.assertEqual(http.log[0]['path'],f'/api/v1/runs/{RID}/events')
            self.assertNotIn('after=0',http.log[0]['path'])
            self.assertNotIn('Set-Cookie',http.log[0]['response_headers'])
            self.assertLessEqual(opened.call_args.kwargs['timeout'],5)
            self.assertEqual(http.log[0]['response_sha256'],digest(payload))

    def test_http_error_json_status_headers_body_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            payload = canonical_bytes(dict(error=dict(code='invalid_event_cursor',message='保留真实错误')))
            error = urllib.error.HTTPError('http://127.0.0.1:1',422,'Invalid',{'Content-Type':'application/json'},io.BytesIO(payload))
            with patch.object(http.opener,'open',side_effect=error):
                with self.assertRaisesRegex(InvalidEvidence,'422'):
                    http.request('GET',f'/api/v1/runs/{RID}/events',sse_run_id=RID)
            record = read_json(http.output/'00001.json')
            self.assertEqual(record['status_code'],422)
            self.assertEqual(base64.b64decode(record['response_body_base64']),payload)
            self.assertEqual(record['response_sha256'],digest(payload))
            self.assertEqual(record['error_type'],'InvalidEvidence')

    def test_http_invalid_json_error_body_still_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            response = MemoryResponse([b'{broken'],status=500,content_type='application/json')
            with patch.object(http.opener,'open',return_value=response):
                with self.assertRaises(InvalidEvidence):
                    http.request('GET','/api/v1/sessions')
            self.assertEqual(base64.b64decode(http.log[0]['response_body_base64']),b'{broken')

    def test_socket_timeout_preserves_partial_sse(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            partial = b': keepalive'+bytes((10,10))
            response = MemoryResponse([partial,TimeoutError('simulated socket read timeout')])
            with patch.object(http.opener,'open',return_value=response):
                with self.assertRaises(TimeoutError):
                    http.request('GET',f'/api/v1/runs/{RID}/events',sse_run_id=RID)
            self.assertEqual(base64.b64decode(http.log[0]['response_body_base64']),partial)
            self.assertFalse(http.log[0]['terminal_seen'])
            self.assertTrue(response.closed)

    def test_sse_wall_deadline_not_reset_by_keepalive(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder,response_seconds=1)
            response = MemoryResponse([b': ping'+bytes((10,10))]*4)
            with patch.object(http.opener,'open',return_value=response),patch('live.time.monotonic',side_effect=[0,0.2,1.1,1.2]):
                with self.assertRaises(TimeoutError):
                    http.request('GET',f'/api/v1/runs/{RID}/events',sse_run_id=RID)
            self.assertTrue(response.closed)
            self.assertEqual(http.log[0]['error_type'],'TimeoutError')

    def test_nonterminal_eof_and_response_byte_budget_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            with patch.object(http.opener,'open',return_value=MemoryResponse([event_bytes(kind='run_started',state='running')])):
                with self.assertRaisesRegex(InvalidEvidence,'without a terminal'):
                    http.request('GET',f'/api/v1/runs/{RID}/events',sse_run_id=RID)
            with patch('live.MAX_RESPONSE_BYTES',3),patch.object(http.opener,'open',return_value=MemoryResponse([b'1234'],content_type='text/plain')):
                with self.assertRaises(InvalidEvidence):
                    http.request('GET','/api/v1/sessions')
            self.assertEqual(base64.b64decode(http.log[-1]['response_body_base64']),b'1234')

    def test_request_bytes_retained_and_existing_output_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            http = self.journal(folder)
            value = dict(question='中文问题',knowledge_base_ids=[])
            response = MemoryResponse([b'{}'],content_type='application/json')
            with patch.object(http.opener,'open',return_value=response):
                http.request('POST','/api/v1/sessions',payload=value)
            request = base64.b64decode(http.log[0]['request_body_base64'])
            self.assertEqual(json.loads(request),value)
            self.assertEqual(digest(request),http.log[0]['request_sha256'])
            with self.assertRaises(FileExistsError):
                self.journal(folder)


class CollectorReplayTests(unittest.TestCase):
    def test_multipart_bytes_have_real_crlf_and_exact_manifest(self):
        _,spec,_ = sample_wire()
        manifest,data,content_type = multipart_single(spec)
        self.assertIn(bytes((13,10)),data)
        self.assertNotIn(bytes((92,114,92,110)),data)
        self.assertIn(json.dumps(manifest,separators=(',',':')).encode(),data)
        self.assertIn(b'name="files"',data)
        self.assertTrue(content_type.startswith('multipart/form-data; boundary='))

    def test_collect_run_failure_still_collects_events_context_source_and_observations(self):
        raw,spec,_ = sample_wire()
        raw['run']['run_state'] = 'failed'
        calls = []
        class FakeHTTP:
            def request(self,method,path,**kwargs):
                calls.append(path)
                if path == '/api/v1/sessions': key='session'
                elif method=='POST' and path.endswith('/attachments'):
                    # multipart UUIDs are dynamic; adapt only this synthetic mock.
                    content = kwargs['data'].decode('utf-8',errors='ignore')
                    a = content.index('{')
                    m, _ = json.JSONDecoder().raw_decode(content[a:])
                    upload = deepcopy(raw['upload'])
                    upload['request_id']=m['request_id']; upload['items'][0]['client_id']=m['client_ids'][0]
                    return dict(json=upload)
                elif path.endswith('/questions'): key='submission'
                elif path.endswith('/events'): return raw['events']
                elif path.endswith('/context'): key='context'
                elif '/source?' in path: key='source'
                elif '/original?' in path: return raw['original']
                elif '/attachments/' in path: key='attachment'
                else: key='run'
                return dict(json=raw[key])
        class FakeAdapter:
            def resource_descriptors(self,source): return []
            def supplementary_observations(self,rid): return raw['observations']
        retained = {}
        with self.assertRaisesRegex(InvalidEvidence,'classification=failed'):
            collect_one(FakeHTTP(),FakeAdapter(),spec,raw=retained,status_polls=1,run_polls=1,sleep=lambda _:None)
        self.assertIn('events',retained)
        self.assertIn('observations',retained)
        self.assertIn('original',retained)
        self.assertFalse(any('after=0' in p for p in calls))
        self.assertEqual(len(calls),9)

    def test_single_case_failure_retains_raw_and_continues_without_retry(self):
        raw,spec,runtime = sample_wire()
        second = deepcopy(spec); second['id'] = spec['id']+'-second'
        seen = []
        class FakeAdapter:
            ready=True; contract_id='synthetic-injected-collector-test'
            def preflight(self,runtime): pass
            def main_model_call_count(self,*args): raise ContractBlocked('unknown')
            def normalize(self,**kwargs): return dict(case_id=kwargs['spec']['id'],provenance='synthetic_collector')
        def collect(http,adapter,spec,*,raw):
            seen.append(spec['id'])
            raw['phase']='captured-before-failure'
            http.request('GET','/api/v1/sessions')
            if len(seen)==1: raise ContractBlocked('synthetic per-case failure')
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)/'collection'
            with patch('live.collect_one',side_effect=collect),patch.object(urllib.request.OpenerDirector,'open',side_effect=lambda *a,**k:MemoryResponse([b'{}'],content_type='application/json')):
                result=execute(base_url=runtime['base_url'],runtime=runtime,output=output,adapter=FakeAdapter(),plan=build_plan(),specs=[spec,second])
            self.assertEqual(seen,[spec['id'],second['id']])
            self.assertEqual(len(result['cases']),1)
            self.assertFalse(result['collection_complete'])
            self.assertIsNone(result['actual_calls']['main_model'])
            self.assertEqual(result['actual_calls']['http'],2)
            self.assertEqual(read_json(output/(spec['id']+'.raw.json'))['phase'],'captured-before-failure')
            self.assertEqual(read_json(output/(spec['id']+'.index.json'))['error']['classification'],'blocked')
            self.assertTrue((output/(second['id']+'.raw.json')).is_file())
            self.assertFalse(read_json(output/'execution-summary.json')['acceptance_passed'])

    def test_replay_new_observations_offline_never_overwrites_initial_evidence(self):
        raw,spec,runtime = sample_wire()
        with tempfile.TemporaryDirectory() as folder:
            source,obs,out = (Path(folder)/v for v in ('initial','observations','replayed'))
            source.mkdir(); obs.mkdir()
            missing_review = deepcopy(raw); missing_review['observations'].pop('semantic_review_receipt')
            path=source/(spec['id']+'.raw.json')
            write_new(path,missing_review,preparation_only=False)
            before=path.read_bytes()
            write_new(source/(spec['id']+'.index.json'),dict(case_id=spec['id'],raw_filename=path.name,raw_sha256=digest(before),
                http_journal_sha256=digest(canonical_bytes(raw['http_journal']))),preparation_only=False)
            write_new(obs/(RID+'.json'),raw['observations'],preparation_only=False)
            with patch.object(urllib.request.OpenerDirector,'open',side_effect=AssertionError('network forbidden')):
                result=replay(source=source,output=out,runtime=runtime,observations=obs,live=False,specs=[spec])
            self.assertEqual(result['checker_passed'],1)
            self.assertEqual(result['live_passed'],0)
            self.assertFalse(result['final_ac_passed'])
            self.assertEqual(path.read_bytes(),before)
            self.assertTrue((out/(spec['id']+'.replay-input.json')).is_file())
            with self.assertRaises(FileExistsError):
                replay(source=source,output=out,runtime=runtime,observations=obs,live=False,specs=[spec])

    def test_replay_tampered_raw_refused(self):
        raw,spec,runtime=sample_wire()
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'initial'; source.mkdir()
            path=source/(spec['id']+'.raw.json')
            write_new(path,raw,preparation_only=False)
            write_new(source/(spec['id']+'.index.json'),dict(case_id=spec['id'],raw_filename=path.name,raw_sha256='0'*64),preparation_only=False)
            result=replay(source=source,output=Path(folder)/'new',runtime=runtime,observations=None,live=False,specs=[spec])
            self.assertEqual(result['checker_passed'],0)
            self.assertIn('changed since collection',result['outcomes'][0]['reason'])


if __name__ == '__main__':
    unittest.main()
