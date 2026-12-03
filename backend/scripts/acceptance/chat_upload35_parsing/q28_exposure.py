"""Explicit Q28 exposure acceptance; offline until separately attested runtime-ready."""
import argparse,json,re
from pathlib import Path
from uuid import uuid4
from hashlib import sha256
from matrix import HERE,ROOT,EXACT35,read_json,digest
from run import Api,EVIDENCE,validate_runtime,save,now

def historical_partial(generation, attempt_id):
    return generation.get('diagnostics',{}).get('parse_outcome')=='partially_succeeded' and generation['attempt_id']==attempt_id

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--execute',action='store_true');p.add_argument('--runtime',type=Path);p.add_argument('--output',type=Path,default=EVIDENCE/'q28-exposure');a=p.parse_args()
    expected=read_json(HERE/'q28-expected.json');matrix=read_json(HERE/'expected.json');facts={c['id']:c for c in matrix['positives']};old=read_json(EVIDENCE/'mineru-recovery/state.json')
    if not a.execute:print(json.dumps(dict(executed_http=False,expected=expected,expected_sha256=digest((HERE/'q28-expected.json').read_bytes())),ensure_ascii=False,indent=2));return 0
    assert a.runtime,'Explicit new readiness+scope required';runtime=read_json(a.runtime);validate_runtime(runtime,digest((HERE/'expected.json').read_bytes()));assert 'q28' in runtime.get('authorization_scope','').lower(),'Runtime must explicitly authorize Q28 rejection probes'
    a.output.resolve().relative_to(EVIDENCE.resolve());a.output.mkdir(parents=True,exist_ok=True);path=a.output/'state.json';identity=dict(runtime_sha256=digest(a.runtime.read_bytes()),q28_expected_sha256=digest((HERE/'q28-expected.json').read_bytes()),fixture_expected_sha256=digest((HERE/'expected.json').read_bytes()))
    report=read_json(path) if path.exists() else dict(observed_at=now(),evidenceKind='Actual capabilities, rejected new uploads and pinned historical source; no new provider/model call',identity=identity,cases={},checks={});assert report['identity']==identity
    if not (a.output/'runtime.json').exists():(a.output/'runtime.json').write_bytes(a.runtime.read_bytes())
    kb=read_json(EVIDENCE/'final-local-6a53328/state.json')['knowledge_base']['id']
    def persist():save(path,report)
    with Api(base_url=runtime['api']+'/',timeout=90,follow_redirects=False) as client:
        def get(route,**kwargs):
            response=client.get(route,**kwargs);response.raise_for_status();return response.json()
        caps=get('upload-capabilities');report['capabilities']=caps;formats={f['format']:f for f in caps['formats']};report['checks']['exact35']={ext.removeprefix('.') for f in caps['formats'] for ext in f['extensions']}==EXACT35
        for pair in expected['blocked_pairs']:
            fmt=formats[pair['format']];engine=next(e for e in fmt['engines'] if e['engine']==pair['engine']);default=next(e for e in fmt['engines'] if e['engine']==pair['default_engine']);report['checks'][pair['format']+':closed']=engine['available'] is False;report['checks'][pair['format']+':coverage_reason']=bool(re.search(expected['capability_reason_pattern'],engine.get('reason') or '',re.I));report['checks'][pair['format']+':default_preserved']=fmt['default_engine']==pair['default_engine'] and default['available']
        persist();assert all(report['checks'].values()),'Stop before upload: capability must prove closed routes and preserve default'
        for pair in expected['blocked_pairs']:
            key=pair['format']+'-'+pair['engine'];case=facts[pair['case_id']];result=report['cases'].setdefault(key,dict(checks={}));prior=old['cases']['positive-'+key];assert prior['status']=='failed'
            raw=client.get('files/'+prior['document']['source_file_id'],params={'version':case['sha256']});raw.raise_for_status();result['checks']['historical_original_hash']=digest(raw.content)==case['sha256']
            view=get('files/'+prior['document']['source_file_id']+'/view',params=dict(version=case['sha256'],attempt_id=prior['parsing']['id'],generation_id=prior['draft']['generation_id']));result['historical_view']=view;result['checks']['historical_source_identity']=view['source_file_id']==prior['document']['source_file_id'] and view['source_version']==case['sha256'] and view['attempt_id']==prior['parsing']['id'] and view['generation_id']==prior['draft']['generation_id'];result['checks']['historical_units_unchanged']=view['units']==prior['view']['units'];result['checks']['historical_segments_unchanged']=view['segments']==prior['view']['segments'];attempts=get('documents/'+prior['document']['id']+'/parsing/attempts');generation=next(g for g in get('documents/'+prior['document']['id']+'/generations') if g['id']==prior['draft']['generation_id']);attempt=next(t for t in attempts if t['id']==prior['parsing']['id']);result['historical_generation']=generation;result['historical_attempt']=attempt;result['checks']['historical_remote_batch_preserved']=attempt['remote_batch_id']==prior['parsing']['remote_batch_id'];result['checks']['historical_partial_quality_preserved']=historical_partial(generation,prior['parsing']['id']);persist()
            if 'upload_http' not in result:
                if result.get('submitted_at'):
                    result['status']='blocked';result['reason']='Submission response unknown; never repeat to avoid any provider enqueue';persist();continue
                data=(ROOT/case['path']).read_bytes();assert digest(data)==case['sha256'];result['batch_id']=str(uuid4());result['before_documents']=get('knowledge-bases/'+kb+'/documents',params={'limit':100,'offset':0});result['before_tasks']=get('tasks',params={'knowledge_base_id':kb,'limit':100,'offset':0});result['submitted_at']=now();persist()
                manifest=dict(batch_id=result['batch_id'],parser_overrides={pair['format']:pair['engine']},mineru_mode='vlm',allow_duplicates=True);response=client.post('knowledge-bases/'+kb+'/uploads',data={'manifest':json.dumps(manifest)},files={'files':(case['upload_filename'],data,'application/octet-stream')});result.update(request_manifest=manifest,upload_http=response.status_code,upload_response=response.json());persist()
            after=get('knowledge-bases/'+kb+'/documents',params={'limit':100,'offset':0});result['after_documents']=after;result['after_tasks']=get('tasks',params={'knowledge_base_id':kb,'limit':100,'offset':0});result['checks'].update(task_count_unchanged=result['after_tasks']['total']==result['before_tasks']['total'],rejected422=result['upload_http']==expected['rejection_status'],parser_unavailable=result['upload_response'].get('code')==expected['rejection_code'],precise_reason=bool(re.search(expected['capability_reason_pattern'],result['upload_response'].get('message',''),re.I)),no_documents_or_tasks_returned=not result['upload_response'].get('documents') and not result['upload_response'].get('tasks'),kb_count_unchanged=after['total']==result['before_documents']['total'],no_batch_document=not any(d['batch_id']==result['batch_id'] for d in after['items']));result['status']='passed' if all(result['checks'].values()) else 'failed';persist()
            if result['upload_http']!=422:raise AssertionError('Unexpected accepted upload; stop immediately, coordinator must reconcile; no parse polling')
        report['status']='passed' if all(report['checks'].values()) and len(report['cases'])==2 and all(v.get('status')=='passed' for v in report['cases'].values()) else 'blocked';persist();print(json.dumps(dict(status=report['status'],checks=report['checks'],cases={k:v.get('status') for k,v in report['cases'].items()}),ensure_ascii=False,indent=2));return 0 if report['status']=='passed' else 2
if __name__=='__main__':raise SystemExit(main())