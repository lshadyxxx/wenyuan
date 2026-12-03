"""Audit retained baseline evidence; never infer semantic correctness from this audit."""
from pathlib import Path
import hashlib,json

def sha(data):
    return hashlib.sha256(data).hexdigest()

def audit(run):
    manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    inputs=run/'inputs'
    errors=[]
    for name,key in [('cases.v1.json','catalog_sha256'),('corpus.json','corpus_sha256')]:
        if sha((inputs/name).read_bytes())!=manifest[key]:errors.append('input hash mismatch: '+name)
    for name,expected in manifest['harness_sha256'].items():
        if sha((inputs/name).read_bytes())!=expected:errors.append('harness hash mismatch: '+name)
    corpus=json.loads((inputs/'corpus.json').read_text(encoding='utf-8'))
    for doc in corpus['documents']:
        if sha((inputs/doc['path']).read_bytes())!=doc['sha256']:errors.append('corpus drift: '+doc['id'])
    records=json.loads((run/'results.json').read_text(encoding='utf-8'))['results']
    files=[]
    for row in records:
        if row['status']!='executed':
            if row['actual'] is not None or row['verdict'] is not None:errors.append('unexecuted result has actual/verdict: '+row['id'])
            continue
        path=run/row['actual']
        if not path.is_file():errors.append('missing actual: '+row['id']);continue
        files.append(path)
        files.extend(sorted(path.parent.glob('history-*/actual.json')))
    for path in files:
        actual=json.loads(path.read_text(encoding='utf-8'))
        message=actual['message']
        if 'run_id' not in actual:
            errors.append('submission rejected; incomplete evidence: '+str(path.relative_to(run)));continue
        directory=path.parent
        for name in ['submission','run','events']:
            headers=json.loads((directory/(name+'.http.json')).read_text(encoding='utf-8'))
            raw=(directory/(name+'.response.body')).read_bytes()
            if sha(raw)!=headers['response_body_sha256']:errors.append('HTTP body drift: '+str(directory.relative_to(run))+'/'+name)
        raw=json.loads((directory/'run.response.body').read_bytes())
        if raw!=message:errors.append('actual differs from raw GET: '+actual['run_id'])
        sse=(directory/'events.sse').read_bytes()
        if sse!=(directory/'events.response.body').read_bytes():errors.append('SSE body drift: '+actual['run_id'])
        events=[json.loads(line[6:]) for line in sse.decode().splitlines() if line.startswith('data: ')]
        seq=[e['seq'] for e in events]
        if seq!=list(range(1,message['last_seq']+1)):errors.append('event sequence gap: '+actual['run_id'])
        if not events or events[-1]['data'].get('run_state')!=message['run_state']:errors.append('terminal event mismatch: '+actual['run_id'])
        context=message.get('turn_context',{})
        if context.get('state')=='frozen':
            from app.modules.qa.turn_context import messages_hash
            if context['coverage']['prompt_messages_sha256']!=messages_hash(context['prompt_messages']):errors.append('prompt hash mismatch: '+actual['run_id'])
            if context['included']!=message['source_references']:errors.append('evidence differs from prompt snapshot: '+actual['run_id'])
        for reference in message['source_references']:
            if reference['source_kind'] == 'knowledge_base':
                if reference['knowledge_base_id'] not in message['execution_context']['knowledge_base_ids']:errors.append('out-of-scope KB: '+actual['run_id'])
            if sha(reference['actual_text'].encode())!=reference['content_hash']:errors.append('reference text hash mismatch: '+actual['run_id'])
    return {'cases_executed':sum(r['status']=='executed' for r in records),'actual_runs_including_history':len(files),'errors':errors,
            'verdict':'pass' if not errors else 'fail','meaning':'evidence consistency only; no semantic or production acceptance'}

if __name__=='__main__':
    import argparse,sys
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args()
    # Allow invocation directly from backend, alongside the original harness.
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    result=audit(a.run)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(bool(result['errors']))
