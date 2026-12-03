"""Explicit bounded AC-M1 HTTP QA; never restart services or mutate KBs.

Only --expire-own changes DB: expires_at on one registered own attachment.
No retries; semantic reviews are supplied after reading real retained answers.
"""
from __future__ import annotations
import argparse
import base64
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlencode
from uuid import uuid4
from common import HERE, TERMINAL, canonical_bytes, digest, read_json, require, validate_no_credentials
from live import HttpJournal, multipart_single
from observations import model_capture, scoped

COMMIT = '3df192d39ce5b52fcc6c62bbdb2e903aa46591b0'
KB = 'f9e43f7f-20e9-4af3-b004-1f86e595f654'
WORKER = 'term_c3fa6964-568a-4781-b2fd-ace3f8dc3d89'
TASK = 'task_6c822e89d54e'
DISPATCH = 'ctx_7aec7b1d218c'

def save(path, value):
    validate_no_credentials(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)

def announce(sid, label, output):
    result = subprocess.run(['orca','orchestration','send','--from',WORKER,'--type','status',
        '--subject','AC-M1 own session registered','--body',json.dumps(dict(session_id=sid,label=label,output=str(output))),
        '--task-id',TASK,'--dispatch-id',DISPATCH],capture_output=True,text=True)
    require(result.returncode == 0, 'session registration failed')

def preflight(runtime):
    require(runtime.get('acceptance_authorized') is True and runtime.get('runtime_ready') is True,'runtime not authorized/ready')
    require(runtime.get('integration_commit') == COMMIT and runtime.get('no_model_mocks') is True,'wrong runtime or mocked model')
    require(runtime.get('base_url') == 'http://127.0.0.1:18035','unapproved endpoint')
    require(runtime.get('namespaces',{}).get('database') == 'chat35_20261028','unapproved DB')
    require(all(runtime['services'][k]['commit']==COMMIT for k in ('api','worker','frontend')),'service commit mismatch')

def owned(registry, sid, aid):
    require(sid in registry['sessions'] and aid in registry['attachments'].get(sid,[]),'attachment/session not registered')

def expire_own(runtime, registry, sid, aid, env_file):
    """Explicit fixture, not natural TTL or cleanup proof; no other DB mutations."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from app.core.config import Settings
    owned(registry,sid,aid)
    require(runtime['namespaces']['database']=='chat35_20261028','wrong expiry DB')
    settings = Settings(_env_file=env_file)
    engine = create_engine(make_url(settings.database_url).set(database=runtime['namespaces']['database']))
    try:
        with engine.begin() as db:
            before=db.execute(text('SELECT id,session_id,expires_at,parse_status,current_attempt_id,current_generation_id FROM attachments WHERE id=:aid AND session_id=:sid FOR UPDATE'),dict(aid=aid,sid=sid)).mappings().one()
            after=db.execute(text("UPDATE attachments SET expires_at=CURRENT_TIMESTAMP - INTERVAL '1 minute' WHERE id=:aid AND session_id=:sid RETURNING id,session_id,expires_at,parse_status,current_attempt_id,current_generation_id"),dict(aid=aid,sid=sid)).mappings().one()
            return dict(fixture='explicit_own_attachment_expiry',natural_ttl_claim=False,changed_columns=['expires_at'],database=runtime['namespaces']['database'],before={k:str(v) for k,v in before.items()},after={k:str(v) for k,v in after.items()})
    finally:
        engine.dispose()

def normalize_case(raw, observations, spec, runtime, review=None, observer_summary=None):
    from adapters import raw_index
    from live import SSECollector
    sid,run=raw['session_id'],raw['run']
    rid,context=run['id'],raw['context']
    for key,path in [('run','/api/v1/runs/'+rid),('context','/api/v1/runs/'+rid+'/context'),
                     ('submission',f'/api/v1/sessions/{sid}/questions')]:
        records=[r for r in raw['http_journal'] if r['path']==path and r['status_code'] in (200,202)]
        require(any(json.loads(base64.b64decode(r['response_body_base64'],validate=True))==raw[key] for r in records),
                'parsed '+key+' not bound to retained HTTP bytes')
    posted=[r for r in raw['http_journal'] if r['path']==f'/api/v1/sessions/{sid}/questions' and r['method']=='POST']
    require(posted and all(json.loads(base64.b64decode(r['request_body_base64'],validate=True))==raw['question'] for r in posted),
            'question differs from retained request bytes')
    event_records=[r for r in raw['http_journal'] if r['path']=='/api/v1/runs/'+rid+'/events']
    require(len(event_records)==1 and event_records[0]['response_body_base64']==raw['events']['body_base64'],
            'terminal event bytes not retained')
    parser=SSECollector(rid)
    parser.feed(base64.b64decode(raw['events']['body_base64'],validate=True))
    require(parser.terminal and parser.session_id==sid and parser.last_seq==run['last_seq'], 'terminal SSE identity/sequence mismatch')
    final=parser.events[-1]
    final_state=final['envelope']['data'].get('run_state') if final['event']=='run_finished' else final['envelope']['data']['message']['run_state']
    require(final_state==run['run_state'] and raw['events']['events']==parser.events,'terminal SSE differs from run')
    require(context==run['turn_context'],'run/context mismatch')
    require(context['run_id']==rid and run['session_id']==sid,'run/session mismatch')
    for key,selected in [('knowledge_base_ids','selected_knowledge_base_ids'),('attachment_ids','selected_attachment_ids')]:
        require(run['execution_context'][key]==raw['question'][key]==context[selected],'scope mutation')
    retrieval_blob=observations['retrieval_receipt']
    retrieval=scoped(retrieval_blob,'retrieval',run_id=rid,session_id=sid,runtime=runtime,provenance='live_observation')
    database_blob=observations['database_receipt']
    database=scoped(database_blob,'database',run_id=rid,session_id=sid,runtime=runtime,provenance='live_observation')
    count=len(observations.get('model_receipts',[]))
    if observer_summary is not None:
        require(observer_summary['run_id']==rid and observer_summary.get('observation_only') is True, 'observer summary identity mismatch')
        require(observer_summary['counters']['main_model']==count, 'observer model count differs from receipts')
    case=dict(case_id=spec['id'],status='completed',provenance='live_http',run_state=run['run_state'],run_id=rid,session_id=sid,answer=run['content'],context=context,submitted_scope={k:raw['question'][k] for k in ('knowledge_base_ids','attachment_ids')},source_references=run['source_references'],database_observation={**database,'evidence_sha256':database_blob['sha256']},raw_evidence_index_sha256=raw_index(raw),actual_model_calls=count,retrieval_observation={**retrieval,'evidence_sha256':retrieval_blob['sha256']},semantic_review=review or dict(verdict='unreviewed',notes='Retained answer requires manual inspection.'))
    if count:
        capture,count,receipts_hash=model_capture(observations,run_id=rid,session_id=sid,runtime=runtime,live=True)
        case.update(prompt_capture=capture,actual_model_calls=count,model_call_receipt_sha256=receipts_hash,classification='real_main_model')
    else:
        require(observer_summary is not None and observer_summary['counters']['main_model']==0,
                'missing model receipts need an explicit retained zero-call observer')
        require(context['state']=='frozen' and context.get('frozen_at') and run['run_state']=='succeeded' and bool(run['content']) and
                context['coverage'].get('model_call_planned') is False and context['prompt_messages']==[],
                'absent receipt does not prove deterministic no-model answer')
        case.update(classification='deterministic_insufficiency_no_model',strict_mode_eligible=False,no_model_reason='Frozen model_call_planned=false, empty prompt; observer main_model must also equal0.')
    return case

class Collector:
    def __init__(self,runtime,root,output,observations,max_questions=10):
        preflight(runtime)
        require(0<max_questions<=10,'maximum QA run budget is ten')
        self.runtime,self.root,self.output=runtime,Path(root),Path(output)
        self.output.mkdir(parents=True,exist_ok=False)
        self.observations=Path(observations)
        self.observations.mkdir(parents=True,exist_ok=False)
        self.http=HttpJournal(runtime['base_url'],self.output/'http',http_budget=1700,io_timeout=10,response_seconds=60)
        self.registry=dict(task_id=TASK,dispatch_id=DISPATCH,sessions={},attachments={})
        self.max_questions,self.questions,self.cases,self.checks=max_questions,0,{},[]
        self.specs={s['id']:s for s in read_json(HERE/'modes.json')['cases']}
        save(self.output/'runtime.json',runtime)

    def registry_save(self):
        sequence=len(self.registry['sessions'])+sum(len(v) for v in self.registry['attachments'].values())
        save(self.output/'registry'/f'{sequence:03d}.json',self.registry)

    def session(self,label):
        value=self.http.request('POST','/api/v1/sessions',payload={'title':'AC-M1 '+label},expected=201)['json']
        sid=value['id']
        self.registry['sessions'][sid]=label
        self.registry['attachments'][sid]=[]
        self.registry_save()
        announce(sid,label,self.output)
        return sid

    def get(self,path,**kwargs):
        return self.http.request('GET',path,**kwargs)['json']

    def upload(self,sid):
        fixture=HERE/'fixtures/comparison.txt'
        spec=dict(source_expectation=dict(path=str(fixture),sha256=digest(fixture.read_bytes()),upload_filename='AC-M1-comparison.txt'))
        manifest,body,ctype=multipart_single(spec)
        path=f'/api/v1/sessions/{sid}/attachments'
        upload=self.http.request('POST',path,data=body,content_type=ctype,expected=202)['json']
        aid=upload['items'][0]['attachment']['id']
        self.registry['attachments'][sid].append(aid)
        self.registry_save()
        replay=self.http.request('POST',path,data=body,content_type=ctype,expected=202)['json']
        self.checks.append(dict(id='idempotent-upload-'+sid,passed=replay==upload,attachment_id=aid,upload=upload,replay=replay))
        for _ in range(60):
            item=self.get(path+'/'+aid)
            if item['parse_status'] not in ('queued','parsing'):break
            time.sleep(1)
        save(self.output/('attachment-'+aid+'.json'),item)
        require(item['parse_status']=='ready','comparison fixture not ready: '+item['parse_status'])
        frozen=urlencode(dict(version=item['source_hash'],attempt_id=item['attempt_id'],generation_id=item['generation_id']))
        save(self.output/('source-'+aid+'.json'),self.get(path+'/'+aid+'/source?'+frozen))
        return item

    def question(self,name,sid,kbs=(),aids=(),question=None,replay=False):
        require(sid in self.registry['sessions'],'session not owned')
        for aid in aids:owned(self.registry,sid,aid)
        require(set(kbs)<={KB},'KB not authorized')
        require(self.questions<self.max_questions,'QA budget exhausted')
        spec=self.specs.get(name,dict(id=name,mode='knowledge_base',expected={}))
        payload=dict(request_id=str(uuid4()),question=question or spec['question'],knowledge_base_ids=list(kbs),attachment_ids=list(aids))
        start=len(self.http.log)
        self.questions+=1
        result=self.http.request('POST',f'/api/v1/sessions/{sid}/questions',payload=payload,expected=202)['json']
        rid=result['assistant_message']['id']
        if replay:
            duplicate=self.http.request('POST',f'/api/v1/sessions/{sid}/questions',payload=payload,expected=202)['json']
            self.checks.append(dict(id='idempotent-question',passed=duplicate['assistant_message']['id']==rid and duplicate['user_message']['id']==result['user_message']['id'],run_id=rid,submission=result,replay=duplicate))
        for _ in range(120):
            run=self.get('/api/v1/runs/'+rid)
            if run['run_state'] in TERMINAL:break
            time.sleep(1)
        raw=dict(session_id=sid,question=payload,submission=result,run=run,context=self.get('/api/v1/runs/'+rid+'/context'))
        raw['events']=self.http.request('GET','/api/v1/runs/'+rid+'/events',sse_run_id=rid)
        raw['http_journal']=self.http.log[start:]
        save(self.output/'cases'/name/'raw.json',raw)
        self.cases[name]=dict(raw=raw,spec=spec)
        print(json.dumps(dict(case=name,run_id=rid,state=run['run_state'],answer=run['content']),ensure_ascii=False),flush=True)
        return raw

    def export(self):
        raw_target=self.observations/'raw'
        raw_target.mkdir()
        for entry in self.cases.values():
            rid=entry['raw']['run']['id']
            source=self.root/'observations-raw-r2'/rid
            for _ in range(30):
                if (source/'observation-summary.json').exists():break
                time.sleep(.2)
            require((source/'observation-summary.json').is_file(),'observer not retained: '+rid)
            shutil.copytree(source,raw_target/rid)
        module_spec=importlib.util.spec_from_file_location('ac_m1_export',self.root/'export_observations.py')
        module=importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        module.export(raw_target,self.observations/'receipts',self.runtime,{})
        save(self.output/'checks.json',self.checks)
        counts=dict(main_model=0,rewrite=0,embedding=0,rerank=0,kb_retrieval=0,vector_search=0)
        for name,entry in self.cases.items():
            rid=entry['raw']['run']['id']
            summary=read_json(raw_target/rid/'observation-summary.json')
            for k in counts:counts[k]+=summary['counters'][k]
            case=normalize_case(entry['raw'],read_json(self.observations/'receipts'/(rid+'.json')),entry['spec'],self.runtime,observer_summary=summary)
            if not case['actual_model_calls']:require(summary['counters']['main_model']==0,'no-model contradicts observer')
            save(self.output/'cases'/name/'normalized-unreviewed.json',case)
        save(self.output/'summary.json',dict(unique_qa_submissions=self.questions,maximum=self.max_questions,http_calls=self.http.count,actual_observer_counts=counts,case_ids=list(self.cases),reviews='pending manual inspection',checks=len(self.checks)))

def execute(args):
    raise RuntimeError("Historical live collector disabled; adapt and validate Wenyuan runtime identity before use.")
    runtime=read_json(args.runtime)
    c=Collector(runtime,args.runtime.parent,args.output,args.observations)
    plain,kb,attachment,combined=[c.session(x) for x in ('plain','kb','attachment','combined')]
    c.question('plain-arithmetic',plain,replay=True)
    c.question('kb-procurement',kb,[KB])
    c.question('history-clear-kb',kb)
    item=c.upload(attachment)
    aid=item['id']
    c.question('attachment-single',attachment,aids=[aid])
    c.question('reuse-attachment',attachment,aids=[aid])
    other=c.upload(combined)
    c.question('combined-conflict',combined,[KB],[other['id']])
    c.question('combined-missing-kb',combined,[KB],[other['id']])
    c.question('comparison-absent-attachment',kb,[KB],question='比较知识库和尚未上传的附件中的采购总额；附件不存在，请明确缺少附件，不能声称完成双方比较。')
    for suffix in ('','/source?'+urlencode(dict(version=item['source_hash'],attempt_id=item['attempt_id'],generation_id=item['generation_id'])),'/original?'+urlencode(dict(version=item['source_hash']))):
        response=c.http.request('GET',f'/api/v1/sessions/{plain}/attachments/{aid}'+suffix,expected=404)
        c.checks.append(dict(id='cross-session'+suffix,passed=response['status_code']==404,response=response['json']))
    rejection=c.http.request('POST',f'/api/v1/sessions/{plain}/questions',payload=dict(request_id=str(uuid4()),question='读取其他会话附件。',knowledge_base_ids=[],attachment_ids=[aid]),expected=404)
    c.checks.append(dict(id='cross-session-question',passed=rejection['status_code']==404,response=rejection['json']))
    before=c.get('/api/v1/runs/'+c.cases['attachment-single']['raw']['run']['id'])
    if args.expire_own:
        save(c.output/'explicit-expiry-fixture.json',expire_own(runtime,c.registry,attachment,aid,args.expiry_env_file))
        original=c.http.request('GET',f'/api/v1/sessions/{attachment}/attachments/{aid}/original?'+urlencode(dict(version=item['source_hash'])),expected=410)
        rejection=c.http.request('POST',f'/api/v1/sessions/{attachment}/questions',payload=dict(request_id=str(uuid4()),question='重新选择过期附件。',knowledge_base_ids=[],attachment_ids=[aid]),expected=410)
        c.checks.append(dict(id='expired-original-and-reselection',passed=original['status_code']==rejection['status_code']==410,original=original['json'],selection=rejection['json'],natural_ttl_claim=False))
        c.question('expired-history-retained',attachment,question='仅依据历史已经采用并保留的文字，复述采购总额并说明只是历史内容。')
        c.question('expired-history-insufficient',attachment)
        after=c.get('/api/v1/runs/'+before['id'])
        c.checks.append(dict(id='frozen-source-history-unchanged',passed=all(before[k]==after[k] for k in ('content','turn_context','source_references','attachments')),before=before,after=after))
    for sid,label in c.registry['sessions'].items():
        save(c.output/('history-'+label+'.json'),c.get(f'/api/v1/sessions/{sid}/messages'))
        save(c.output/('session-'+label+'.json'),c.get(f'/api/v1/sessions/{sid}'))
    c.export()
    print(json.dumps(read_json(c.output/'summary.json'),ensure_ascii=False),flush=True)

def replay_evidence(collection, observations, reviews_path, kb_binding_path, output):
    """Offline only: never contacts HTTP, DB, Orca, or model providers."""
    from mode_checker import check_mode
    collection,observations,output=Path(collection),Path(observations),Path(output)
    runtime=read_json(collection/'runtime.json')
    preflight(runtime)
    reviews,binding=read_json(reviews_path),read_json(kb_binding_path)
    specs={s['id']:s for s in read_json(HERE/'modes.json')['cases']}
    output.mkdir(parents=True,exist_ok=False)
    results=[]
    for directory in sorted((collection/'cases').iterdir()):
        raw=read_json(directory/'raw.json')
        rid=raw['run']['id']
        summary=read_json(observations/'raw'/rid/'observation-summary.json')
        spec=specs.get(directory.name,dict(id=directory.name,mode='knowledge_base',expected={}))
        review=reviews.get(rid)
        case=normalize_case(raw,read_json(observations/'receipts'/(rid+'.json')),spec,runtime,review,summary)
        save(output/(directory.name+'.json'),case)
        checked=check_mode(case,spec,binding)
        checked.update(classification=case['classification'],actual_main_model=case['actual_model_calls'],
            spec_question_matches=raw['question']['question']==spec.get('question'),
            strict_eligible=case['classification']=='real_main_model')
        results.append(checked)
    report=dict(results=results,passed=sum(r['passed'] for r in results),
        main_four_passed=all(next(r for r in results if r['id']==name)['passed']
            for name in ('plain-arithmetic','kb-procurement','attachment-single','combined-conflict')),
        no_model_nonpass_expected=True,executed_http=False,actual_new_model_calls=0)
    save(output/'report.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    action=p.add_mutually_exclusive_group(required=True)
    action.add_argument('--execute',action='store_true')
    action.add_argument('--replay',type=Path,help='Retained collection directory; offline only')
    p.add_argument('--runtime',type=Path)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--observations',type=Path,required=True)
    p.add_argument('--reviews',type=Path)
    p.add_argument('--kb-binding',type=Path)
    p.add_argument('--expire-own',action='store_true')
    p.add_argument('--expiry-env-file',type=Path)
    args=p.parse_args()
    require(not args.expire_own or args.expiry_env_file is not None,'explicit expiry requires Settings source')
    if args.replay:
        require(args.reviews is not None and args.kb_binding is not None and not args.expire_own,
                'offline replay requires reviews/binding and cannot expire sources')
        print(json.dumps(replay_evidence(args.replay,args.observations,args.reviews,args.kb_binding,args.output)))
    else:
        require(args.runtime is not None,'execution requires pinned runtime')
        execute(args)
