"""F6 separate representative review -> index -> real QA -> citation checks."""
import argparse
from hashlib import sha256
import json
import re
from pathlib import Path
import time
from uuid import uuid4
from matrix import HERE, read_json, digest, audit
from run import EVIDENCE, Runner, now, validate_runtime, save, normalized

# Questions and answer facts are independently authored from fixture source data.
REPRESENTATIVES = {
    'lightweight': ('positive-txt','温度传感器的验收误差上限是多少？',['0.50']),
    'builtin': ('positive-xlsx','采购明细中 MAT-001 的数量和金额各是多少？',['12','1026']),
    'markitdown': ('positive-pptx','本次采购总额是多少，温度传感器验收误差上限是多少？',['2514','0.50']),
    'mineru_cloud': ('positive-png','设备编号、温度读数和网关编号分别是什么？',['EQ-003','23.6','GW-01']),
}

def require_json(response):
    response.raise_for_status();return response.json()

def accept_and_answer(runner, result, question, required_answer):
    state=runner.state; document=result['document'];did=document['id']
    phase=state.setdefault('representative',dict(question=question,required_answer=required_answer,started_at=now()))
    runner.flush()
    chunks=runner.get('documents/'+did+'/chunks',params={'limit':100})
    assert len(chunks['items'])==chunks['total'],'representative exceeds bounded review batch'
    phase.setdefault('reviews',{})
    for prior in chunks['items']:
        current=runner.get('chunks/'+prior['id'])
        if current.get('confirmed_revision_id')==current['revision_id']:continue
        review=require_json(runner.client.post('chunks/'+current['id']+'/check',json=dict(revision_id=current['revision_id'],expected_edit_version=current['edit_version'])))
        phase['reviews'][current['id']]=review;runner.flush()
        assert not review['check']['blocker_count'],'review blocker preserved; no bypass'
        assert not current.get('missing_segments'),'representative has incomplete coverage'
        accepted=[finding['code'] for finding in review['check']['checks'] if finding['severity']=='warning']
        payload=dict(revision_id=current['revision_id'],expected_edit_version=current['edit_version'],check_id=review['check']['id'],accepted_warning_codes=accepted,accept_missing_content=False)
        confirmation=require_json(runner.client.post('chunks/'+current['id']+'/confirm',json=payload))
        phase.setdefault('confirmations',{})[current['id']]=confirmation;runner.flush()
    deadline=time.monotonic()+runner.args.timeout
    while True:
        status=runner.get('documents/'+did+'/indexing');phase['indexing']=status;runner.flush()
        if status['searchable']==chunks['total'] and status['ready']==chunks['total']:break
        if status['failed'] or time.monotonic()>deadline:phase.update(status='blocked',reason='real indexing failed or not ready');runner.flush();return
        time.sleep(runner.args.poll_interval)
    if not phase.get('session'):
        name=phase.setdefault('session_title','F6-QA-'+str(uuid4()));runner.flush()
        sessions=runner.get('sessions',params={'limit':100})
        found=[s for s in sessions['items'] if s['title']==name]
        assert len(found)<2,'ambiguous QA session'
        phase['session']=found[0] if found else require_json(runner.client.post('sessions',json={'title':name}));runner.flush()
    request_id=phase.setdefault('request_id',str(uuid4()));runner.flush()
    if not phase.get('submission'):
        phase['submission']=require_json(runner.client.post('sessions/'+phase['session']['id']+'/questions',json=dict(request_id=request_id,question=question,knowledge_base_ids=[state['knowledge_base']['id']])))
        runner.flush()
    run_id=phase['submission']['assistant_message']['id'];deadline=time.monotonic()+runner.args.timeout
    while True:
        message=runner.get('runs/'+run_id);phase['message']=message;runner.flush()
        if message['run_state'] not in ('queued','running','stopping'):break
        if time.monotonic()>deadline:phase.update(status='blocked',reason='real model deadline; poll existing run on resume');runner.flush();return
        time.sleep(runner.args.poll_interval)
    references=message['knowledge_references'];checks=dict(real_run_succeeded=message['run_state']=='succeeded',has_frozen_references=bool(references))
    for token in required_answer:checks['answer:'+token]=normalized(token,{'numeric_punctuation_insensitive':True}) in normalized(message['content'],{'numeric_punctuation_insensitive':True})
    # Approved Q12 separates model context from references actually cited in the answer.
    cited={int(n) for n in re.findall(r'\[(\d+)\]',message['content'])}
    known={r.get('ref_no') for r in references}
    checks['answer_has_citations']=bool(cited)
    checks['answer_citations_resolve']=cited<=known
    citation_text=' '.join(str(r.get('actual_text','')) for r in references if r.get('ref_no') in cited)
    checks['evidence_contains_answer_facts']=all(normalized(t,{'numeric_punctuation_insensitive':True}) in normalized(citation_text,{'numeric_punctuation_insensitive':True}) for t in required_answer)
    for index,ref in enumerate(references):
        prefix='ref:'+str(index+1)+':'
        checks[prefix+'document']=ref.get('document_id')==did
        checks[prefix+'kb']=ref.get('knowledge_base_id')==state['knowledge_base']['id']
        checks[prefix+'source_hash']=ref.get('source_version')==document['sha256']
        checks[prefix+'source_file']=ref.get('source_object_id')==document['source_file_id']
        text=ref.get('actual_text','');checks[prefix+'body_hash']=bool(text) and sha256(text.encode()).hexdigest()==ref.get('content_hash')
        checks[prefix+'locator']=bool(ref.get('source_locations') or ref.get('page_ranges') or any(s.get('source_locations') for s in ref.get('segments',[])))
        # Unused model-context references remain verified but need not be cited.
    phase.update(checks=checks,status='passed' if all(checks.values()) else 'failed',finished_at=now());runner.flush()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--execute',action='store_true');parser.add_argument('--runtime',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=EVIDENCE/'representatives');parser.add_argument('--timeout',type=int,default=600);parser.add_argument('--engines',nargs='+',choices=list(REPRESENTATIVES))
    args=parser.parse_args();matrix=read_json(HERE/'expected.json');runtime=read_json(args.runtime)
    if not args.execute:print(json.dumps(REPRESENTATIVES,ensure_ascii=False,indent=2));return 0
    assert audit(matrix)['fixture_only_passed'];validate_runtime(runtime,digest((HERE/'expected.json').read_bytes()))
    summary={}
    for engine in args.engines or REPRESENTATIVES:
        case_id,question,answer=REPRESENTATIVES[engine];case=next(x for x in matrix['positives'] if x['id']==case_id)
        runargs=argparse.Namespace(output=args.output/engine,runtime=args.runtime,timeout=args.timeout,poll_interval=2,cases=[case_id],reinspect=False)
        runner=Runner(runargs,dict(positives=[case],negatives=[]),runtime)
        try:
            capabilities=runner.get('upload-capabilities');cap=next(f for f in capabilities['formats'] if f['format']==case['format'])
            if not any(e['engine']==engine and e['available'] for e in cap['engines']):summary[engine]=dict(status='blocked',reason='unavailable real representative route');continue
            runner.ensure_kb();result=runner.state['cases'].setdefault(case_id+'-'+engine,dict(case_id=case_id,extension=case['extension'],engine=engine,status='pending'))
            if result['status']!='passed':runner.upload(case,result);runner.inspect(case,result)
            if result['status']!='passed':summary[engine]=dict(status='blocked',reason='representative parsing must pass');continue
            accept_and_answer(runner,result,question,answer);summary[engine]=runner.state['representative']
        except Exception as exc:
            summary[engine]=dict(status='blocked',error_type=type(exc).__name__)
        finally:runner.flush();runner.client.close()
        save(args.output/'summary.json',summary)
    save(args.output/'summary.json',summary);print(json.dumps({k:v['status'] for k,v in summary.items()},indent=2))
    return 0 if summary and all(v['status']=='passed' for v in summary.values()) else 2

if __name__=='__main__':raise SystemExit(main())
