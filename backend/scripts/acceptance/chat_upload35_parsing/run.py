"""F6 actual HTTP acceptance. Offline by default; no provider/model replacements."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from html import unescape
from io import BytesIO
from zipfile import ZipFile
import json
from pathlib import Path
import re
import sys
import subprocess
import time
from urllib.parse import urlsplit
from uuid import uuid4
import httpx
from matrix import HERE, ROOT, EXACT35, audit, digest, read_json

EVIDENCE = ROOT / 'docs/implementation/chat-upload-35/evidence/F6'

def now():
    return datetime.now(timezone.utc).isoformat()

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)

def normalized(text, case):
    text = re.sub(r'\s+', '', unescape(text)).casefold()
    return text.replace(',','').replace('，','') if case.get('numeric_punctuation_insensitive') else text

def content_checks(case, text):
    value=normalized(text,case)
    return {**{'contains:'+t: normalized(t,case) in value for t in case['required_text']},
        **{'excludes:'+t: normalized(t,case) not in value for t in case['forbidden_text']}}

def source_checks(case, document, draft, parsing, view, original):
    chunks=draft.get('items',[])
    locations=[location for chunk in chunks for location in chunk.get('source_locations',[])]
    kinds={location.get('locator',{}).get('kind') for location in locations}
    checks=dict(draft_nonempty=bool(chunks),all_draft_pages_loaded=len(chunks)==draft.get('total'),
        draft_identity=draft.get('document_id')==document['id'] and draft.get('source_file_id')==document['source_file_id'],
        draft_generation_pinned=bool(draft.get('generation_id')) and view.get('generation_id')==draft.get('generation_id'),
        view_source_pinned=view.get('source_file_id')==document['source_file_id'] and view.get('source_version')==case['sha256'],
        view_document_pinned=view.get('document_id')==document['id'],
        view_attempt_pinned=view.get('attempt_id')==parsing.get('id'),
        expected_locator_kinds=set(case['locator_kinds']).issubset(kinds),
        original_bytes=original.get('sha256')==case['sha256'] and original.get('status')==200,
        original_etag=original.get('etag')=='"'+case['sha256']+'"',
        not_already_indexed=all(not c.get('searchable') and c.get('confirmed_revision_id') is None for c in chunks),
        coverage_present=bool(view.get('segments')),
        coverage_no_failed_units=not any(s.get('status')=='failed' for s in view.get('segments',[])),
        coverage_no_unverified_units=not any(s.get('provider_status')=='unverified' for s in view.get('segments',[])))
    for label,value in content_checks(case,'\n'.join(c['content'] for c in chunks)).items():checks['draft:'+label]=value
    for label,value in content_checks(case,'\n'.join(u['text'] for u in view.get('units',[]))).items():checks['view:'+label]=value
    if case.get('expected_pages'):
        checks['all_original_pdf_pages']={l['locator'].get('page') for l in locations if l['locator']['kind']=='page'}==set(case['expected_pages'])
    if case.get('expected_sheets'):
        checks['expected_sheets']=set(case['expected_sheets']).issubset({l['locator'].get('sheet') for l in locations})
    if case.get('expected_slides'):
        checks['expected_slides']=set(case['expected_slides']).issubset({l['locator'].get('slide') for l in locations})
    if case.get('procurement_totals'):
        rows={}; consistent=True
        for line in chr(10).join(c['content'] for c in chunks).splitlines():
            cells=[part.strip() for part in line.strip().strip('|').split('|')]
            if len(cells)>=5 and re.fullmatch('MAT-00[1-5]',cells[0]):
                try:values=(Decimal(cells[2]),Decimal(cells[4].replace(',','')))
                except ArithmeticError:consistent=False;continue
                consistent &= cells[0] not in rows or rows[cells[0]]==values
                rows[cells[0]]=values
        checks.update(csv_five_source_rows=len(rows)==5,csv_overlap_consistent=consistent,
            csv_quantity_total=sum(v[0] for v in rows.values())==51,
            csv_amount_total=sum(v[1] for v in rows.values())==Decimal('2514.00'))
    if case.get('hidden_regions_required'):
        diagnostics=[d for d in view.get('diagnostics',[]) if d.get('code')=='hidden_region']
        checks['hidden_row_flag']=any(d.get('details',{}).get('row_hidden') for d in diagnostics)
        checks['hidden_sheet_flag']=any(d.get('details',{}).get('sheet_hidden') for d in diagnostics)
        checks['hidden_columns_flag']=any(d.get('details',{}).get('hidden_columns') for d in diagnostics)
        checks['hidden_locator']=any(l['locator'].get('hidden') is True for l in locations)
    if case.get('speaker_notes_required'):
        for slide in (1,2):
            token='P0O-SPEAKER-NOTES-'+str(slide)
            checks['notes_bound_to_slide:'+str(slide)]=any(token in u['text'] and u['locator'].get('kind')=='slide' and u['locator'].get('part')=='notes' and u['locator'].get('slide')==slide for u in view.get('units',[]))
        checks['visible_slides_separate']=all(any(u['locator'].get('slide')==slide and u['locator'].get('part')=='visible' for u in view.get('units',[])) for slide in (1,2))
    if case.get('formula_cache_value') or case.get('formula_cache_missing'):
        rows=[u['text'] for u in view.get('units',[]) if u['locator'].get('kind')=='sheet_row' and u['locator'].get('sheet')=='Visible' and u['locator'].get('row')==4]
        checks['formula_source_row_exists']=len(rows)==1
        expected='公式结果不可用' if case.get('formula_cache_missing') else case['formula_cache_value']
        checks['formula_value_not_recomputed']=len(rows)==1 and bool(re.search(r'(?:^|[·,]\s*)(?:Value|列2|B)(?:（[^）]*）)?:\s*'+re.escape(expected)+r'(?:\.0+)?(?:,|$)',rows[0]))
        checks['formula_not_exposed']=all('1+2' not in c['content'] for c in chunks)
    for code in case.get('diagnostic_codes',[]):checks['diagnostic:'+code]=any(d.get('code')==code for d in view.get('diagnostics',[]))
    manifest=view.get('manifest')
    if case.get('manifest_required'):
        checks['manifest_present']=bool(manifest)
        checks['manifest_original_hash']=bool(manifest) and manifest['original']['sha256']==case['sha256']
    if case.get('derived_precision_required'):
        entries=(manifest or {}).get('entries',[])
        derived=[e['target'] for e in entries if e['target']['kind']=='derived_position']
        checks['derived_precision_label']=bool(derived) and all(bool(e.get('label','').strip()) for e in derived)
    if case.get('no_original_pdf_page_claim'):
        checks['no_original_pdf_page_claim']=not any(l['locator'].get('kind')=='page' for l in locations)
    if case.get('original_pages'):
        entries=(manifest or {}).get('entries',[])
        pages={e['target']['page_number'] for e in entries if e['target']['kind']=='original_page'}
        checks['all_original_tiff_pages']=pages==set(case['original_pages'])
        by_locator={json.dumps({k:v for k,v in e['locator'].items() if v is not None},sort_keys=True):e['target'] for e in entries}
        for page,token in zip(case['original_pages'],case['required_text']):
            checks['tiff_page_text:'+str(page)]=any(normalized(token,case) in normalized(u['text'],case) and by_locator.get(json.dumps({k:v for k,v in u['locator'].items() if v is not None},sort_keys=True),{}).get('page_number')==page for u in view.get('units',[]))
    if case.get('archive_member_hashes'):
        members=[e['target']['member'] for e in (manifest or {}).get('entries',[]) if e['target']['kind']=='archive_member']
        checks['archive_members_match_source']=bool(members) and all(case['archive_member_hashes'].get(m['filename'])==m['sha256'] for m in members)
        checks['archive_not_pdf_pages']=not any(l['locator'].get('kind')=='page' for l in locations)
    return checks

def validate_runtime(value, matrix_hash):
    assert value.get('runtime_ready') is True, 'coordinator runtime-ready required'
    assert value.get('acceptance_writes_authorized') is True, 'coordinator write authorization required'
    assert re.fullmatch('[0-9a-f]{40}',value.get('integration_sha','')), 'full integration SHA required'
    assert value.get('expected_sha256')==matrix_hash, 'approval must pin frozen expected.json'
    assert value.get('api')=='http://127.0.0.1:18035/api/v1', 'isolated API18035 only'
    assert value.get('frontend_url')=='http://127.0.0.1:5185', 'isolated Vite5185 only'
    assert value.get('namespaces')==dict(database='chat35_20261028',bucket='chat35-20261028',collection='chat35_20261028',queue='chat35-20261028'), 'isolated namespaces required'
    assert value.get('no_model_mocks') is True, 'real providers required'
    for component in ('api','worker','frontend'):
        item=value.get('versions',{}).get(component,{})
        assert item.get('integration_sha')==value['integration_sha'] and item.get('source_digest'), component+' source attestation required'
    assert value.get('coordinator_message_id'), 'record coordinator readiness message'
    subprocess.run(['git','merge-base','--is-ancestor',value['integration_sha'],'HEAD'],cwd=ROOT,check=True,capture_output=True)

class Api(httpx.Client):
    def request(self,method,url,**kwargs):
        if urlsplit(str(url)).scheme:
            parts=urlsplit(str(url)); base=urlsplit(str(self.base_url))
            assert (parts.scheme,parts.netloc)==(base.scheme,base.netloc),'cross-origin request refused'
            assert parts.path.startswith('/api/v1/'),'outside API boundary'
        return super().request(method,str(url).lstrip('/') if not urlsplit(str(url)).scheme else url,**kwargs)

class Runner:
    def __init__(self,args,matrix,runtime):
        self.args,self.matrix,self.runtime=args,matrix,runtime
        self.directory=args.output.resolve(); self.directory.relative_to(EVIDENCE.resolve())
        self.directory.mkdir(parents=True,exist_ok=True)
        self.path=self.directory/'state.json'
        identity=dict(expected_sha256=digest((HERE/'expected.json').read_bytes()),runtime_sha256=digest(args.runtime.read_bytes()))
        self.state=read_json(self.path) if self.path.exists() else dict(started_at=now(),executed_http=True,identity=identity,cases={},scope='F6 parsing only; indexing/QA/browser separately evidenced')
        assert self.state['identity']==identity,'resume requires same approved runtime and expectations; choose new evidence run'
        self.state.setdefault('execution',dict(python=sys.executable,python_version=sys.version,local_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),integration_sha=runtime['integration_sha'],worktree=str(ROOT)))
        # Bind runtime snapshot to the exact approval bytes used by resume identity.
        snapshot=self.directory/'runtime.json'
        if not snapshot.exists():snapshot.write_bytes(args.runtime.read_bytes())
        if not (self.directory/'expected.json').exists():save(self.directory/'expected.json',matrix)
        self.client=Api(base_url=runtime['api']+'/',timeout=90,follow_redirects=False)
    def flush(self):save(self.path,self.state)
    def get(self,path,**kwargs):
        response=self.client.get(path,**kwargs);response.raise_for_status();return response.json()
    def ensure_kb(self):
        if self.state.get('knowledge_base'):return
        name=self.state.setdefault('knowledge_base_name','F6-'+str(uuid4()))
        self.flush()
        existing=[x for x in self.get('knowledge-bases') if x['name']==name]
        assert len(existing)<2,'ambiguous KB reconciliation'
        if existing:self.state['knowledge_base']=existing[0]
        else:
            response=self.client.post('knowledge-bases',json=dict(name=name,description='F6 approved synthetic fixtures; retained acceptance evidence'))
            response.raise_for_status();self.state['knowledge_base']=response.json()
        self.flush()
    def bytes(self,case):
        data=(ROOT/case['path']).read_bytes() if 'path' in case else bytes.fromhex(case['payload_hex'])
        assert not case.get('sha256') or digest(data)==case['sha256'],'fixture changed after freeze'
        return data
    def reconcile_upload(self,result):
        docs=[];offset=0
        while True:
            page=self.get('knowledge-bases/'+self.state['knowledge_base']['id']+'/documents',params=dict(limit=100,offset=offset))
            docs.extend(page['items']);offset+=len(page['items'])
            if offset>=page['total']:break
            assert page['items'],'stalled document pagination'
        found=[d for d in docs if d['batch_id']==result['batch_id']]
        assert len(found)<=1,'ambiguous saved upload batch'
        if found:result['document']=found[0];self.flush()
        return bool(found)
    def upload(self,case,result):
        if result.get('document'):return
        if result.get('upload_started'):
            if self.reconcile_upload(result):return
            result.update(status='blocked',blocker='upload result unknown; coordinator must reconcile batch before any resubmit');self.flush();return
        result['batch_id']=str(uuid4());result['upload_started']=now();self.flush()
        manifest=dict(batch_id=result['batch_id'],allow_duplicates=True,mineru_mode='vlm')
        if result.get('engine') and not result.get('default'):manifest['parser_overrides']={case['format']:result['engine']}
        result['request_manifest']=manifest;self.flush()
        response=self.client.post('knowledge-bases/'+self.state['knowledge_base']['id']+'/uploads',data={'manifest':json.dumps(manifest)},files={'files':(case['upload_filename'],self.bytes(case),'application/octet-stream')})
        result['upload_http']=response.status_code
        try:result['upload_response']=response.json()
        except ValueError:result['upload_response']={'non_json':True}
        if result.get('negative'):
            code=result['upload_response'].get('code')
            result['checks']=dict(reject_status=response.status_code in case['expected_http'],reject_code=not case.get('expected_codes') or code in case['expected_codes'],reject_message=bool(result['upload_response'].get('message')))
            result['status']='passed' if all(result['checks'].values()) else 'failed'
            if response.is_success and result['upload_response'].get('documents'):result['document']=result['upload_response']['documents'][0]
            self.flush();return
        if response.status_code!=201:
            result.update(status='failed',failure='positive upload rejected');self.flush();return
        result['document']=response.json()['documents'][0];self.flush()
    def inspect(self,case,result):
        document=result['document'];did=document['id'];deadline=time.monotonic()+self.args.timeout
        while True:
            task=self.get('tasks/'+document['task']['id']);result['task']=task
            history=result.setdefault('poll_history',[])
            item={k:task.get(k) for k in ('status','stage','error_code','parsed_pages','source_page_count')}
            if not history or any(history[-1].get(k)!=v for k,v in item.items()):history.append(dict(observed_at=now(),**item));self.flush()
            if task['status'] in ('awaiting_review','failed','needs_attention','waiting_timeout'):break
            if time.monotonic()>=deadline:result.update(status='blocked',blocker='poll deadline; resume polls same task without retry');self.flush();return
            time.sleep(self.args.poll_interval)
        if task['status']!='awaiting_review':result.update(status='failed' if task['status']=='failed' else 'blocked',failure='parse did not reach draft');self.flush();return
        parsing=self.get('documents/'+did+'/parsing');result['parsing']=parsing
        draft=self.get('documents/'+did+'/chunks',params={'limit':100});items=list(draft['items'])
        while len(items)<draft['total']:
            page=self.get('documents/'+did+'/chunks',params=dict(limit=100,offset=len(items),draft_set_id=draft['draft_set_id']))
            assert page['draft_set_id']==draft['draft_set_id'] and page['items'],'draft changed or pagination stalled'
            items.extend(page['items'])
        draft['items']=items;result['draft']=draft;self.flush()
        params=dict(version=case['sha256'],attempt_id=parsing['id'])
        if draft.get('generation_id'):params['generation_id']=draft['generation_id']
        view=self.get('files/'+document['source_file_id']+'/view',params=params);result['view']=view;self.flush()
        original=self.client.get('files/'+document['source_file_id'],params={'version':case['sha256']})
        result['original']=dict(status=original.status_code,sha256=digest(original.content),bytes=len(original.content),etag=original.headers.get('etag'))
        checks=source_checks(case,document,draft,parsing,view,result['original'])
        checks['document_original_hash']=document['sha256']==case['sha256']
        checks['actual_engine']=parsing['parser']==result['engine']
        result['coverage_counts']=dict(Counter(s['status'] for s in view.get('segments',[])))
        saved_artifacts=[];derived_package_checks=[]
        for artifact in parsing.get('artifacts',[]):
            if artifact['name'] != '__parsed_output.json' and not artifact['name'].startswith('files/'):continue
            response=self.client.get('documents/'+did+'/artifacts/'+artifact['id'])
            saved_artifacts.append(dict(name=artifact['name'],status=response.status_code,sha256=digest(response.content),
                matches=response.status_code==200 and len(response.content)==artifact['size_bytes'] and digest(response.content)==artifact['sha256']))
            if case.get('vba_omitted') and artifact['name'].startswith('files/derived/') and response.is_success:
                if response.content.startswith(b'PK'):
                    from defusedxml.ElementTree import fromstring
                    with ZipFile(BytesIO(response.content)) as package:
                        names=package.namelist()
                        derived_package_checks.append(dict(name=artifact['name'],no_active_parts=not any(any(s in n.casefold() for s in ('vbaproject','activex/','embeddings/','externallinks/')) for n in names),
                            no_external_relationships=not any(any(e.get('TargetMode')=='External' for e in fromstring(package.read(n))) for n in names if n.endswith('.rels'))))
        if case.get('vba_omitted'):
            checks['derived_packages_inspected']=bool(derived_package_checks)
            checks['vba_external_parts_removed']=all(x['no_active_parts'] and x['no_external_relationships'] for x in derived_package_checks)
            result['derived_package_safety']=derived_package_checks
        result['saved_artifact_integrity']=saved_artifacts
        checks['saved_output_envelope_hashed']=any(a['name']=='__parsed_output.json' and a['matches'] for a in saved_artifacts)
        checks['saved_artifact_hashes']=all(a['matches'] for a in saved_artifacts)
        artifact_checks=[]
        for resource in view.get('resources',[]):
            response=self.client.get(resource['url'].removeprefix('/api/v1/'))
            artifact_checks.append(dict(reference=resource['reference'],status=response.status_code,sha256=digest(response.content),matches=response.status_code==200 and digest(response.content)==resource['sha256']))
        result['resource_integrity']=artifact_checks;checks['resource_hashes']=all(r['matches'] for r in artifact_checks)
        wrong='0'*64 if case['sha256']!='0'*64 else '1'*64
        checks['wrong_version_rejected']=self.client.get('files/'+document['source_file_id']+'/view',params=dict(version=wrong,attempt_id=parsing['id'])).status_code==409
        checks['wrong_attempt_rejected']=self.client.get('files/'+document['source_file_id']+'/view',params=dict(version=case['sha256'],attempt_id=str(uuid4()))).status_code==404
        result.update(checks=checks,status='passed' if all(checks.values()) else 'failed',finished_at=now());self.flush()
    def run(self):
        self.state['readiness']=self.get('health/ready');capabilities=self.get('upload-capabilities')
        previous=self.state.get('capabilities')
        assert previous is None or previous==capabilities,'capabilities changed; use separately attested run'
        self.state['capabilities']=capabilities;self.flush()
        self.state['capability_checks']=dict(exact35={ext.removeprefix('.') for f in capabilities['formats'] for ext in f['extensions']}==EXACT35)
        self.ensure_kb();by_format={f['format']:f for f in capabilities['formats']}
        for case in self.matrix['positives']+self.matrix.get('supplements',[]):
            if self.args.cases and case['id'] not in self.args.cases:continue
            capability=by_format.get(case['format'],{});available=[e['engine'] for e in capability.get('engines',[]) if e['available']]
            if not available:self.state['cases'][case['id']]=dict(status='blocked',reason='no available real route',capability=capability);self.flush();continue
            # One positive per exact extension and every available nondefault pair; aliases remain independent.
            for engine in available:
                key=case['id']+'-'+engine;result=self.state['cases'].setdefault(key,dict(case_id=case['id'],extension=case['extension'],engine=engine,default=engine==capability.get('default_engine'),status='pending'))
                if engine in getattr(self.args,'defer_engines',[]):
                    if not result.get('document'):result.update(status='blocked',reason='coordinator paused new provider submissions; no upload made')
                    self.flush();continue
                if result['status'] in ('passed','failed') and not self.args.reinspect:continue
                try:
                    self.upload(case,result)
                    if result.get('document'):self.inspect(case,result)
                except (httpx.HTTPError,AssertionError,ValueError,KeyError) as exc:
                    result.update(status='blocked',error_type=type(exc).__name__)
                    # No HTTP headers, provider endpoints, credentials, or exception URLs persisted.
                self.flush();print(key,result['status'],flush=True)
        for case in self.matrix['negatives']:
            if self.args.cases and case['id'] not in self.args.cases:continue
            result=self.state['cases'].setdefault(case['id'],dict(case_id=case['id'],extension=case['extension'],negative=True,status='pending'))
            if result['status'] in ('passed','failed'):continue
            try:self.upload(case,result)
            except (httpx.HTTPError,AssertionError,ValueError,KeyError) as exc:result.update(status='blocked',error_type=type(exc).__name__)
            self.flush();print(case['id'],result['status'],flush=True)
        passed_ext={r['extension'] for r in self.state['cases'].values() if not r.get('negative') and r['status']=='passed'}
        summary=dict(as_of=now(),statuses=dict(Counter(r['status'] for r in self.state['cases'].values())),passing_extensions=sorted(passed_ext),missing_extensions=sorted(EXACT35-passed_ext),complete_selection=not self.args.cases,
            parsing_gate_passed=not self.args.cases and passed_ext==EXACT35 and all(self.state['capability_checks'].values()) and all(r['status']=='passed' for r in self.state['cases'].values()),
            browser_verified=False,representative_indexing_qa_verified=False)
        self.state['summary']=summary;self.flush();print(json.dumps(summary,indent=2));return 0 if summary['parsing_gate_passed'] else 2

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true');parser.add_argument('--runtime',type=Path)
    parser.add_argument('--output',type=Path,default=EVIDENCE/'actual-run');parser.add_argument('--timeout',type=int,default=600)
    parser.add_argument('--defer-engines',nargs='*',default=[])
    parser.add_argument('--poll-interval',type=float,default=2);parser.add_argument('--cases',nargs='+');parser.add_argument('--reinspect',action='store_true')
    args=parser.parse_args();matrix=read_json(HERE/'expected.json');report=audit(matrix)
    assert args.timeout>0 and 0<args.poll_interval<=30
    if not args.execute:
        print(json.dumps(dict(expected_sha256=digest((HERE/'expected.json').read_bytes()),**report),ensure_ascii=False,indent=2));return 0 if report['fixture_only_passed'] else 2
    assert report['fixture_only_passed'],'missing or changed fixtures; no HTTP writes permitted'
    assert args.runtime,'--runtime coordinator attestation required'
    runtime=read_json(args.runtime);validate_runtime(runtime,digest((HERE/'expected.json').read_bytes()))
    return Runner(args,matrix,runtime).run()

if __name__=='__main__':raise SystemExit(main())
