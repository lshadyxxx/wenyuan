"""Offline Q28 quality-field correction; no HTTP and no rewriting original failed state."""
import json
from pathlib import Path
from hashlib import sha256
from run import EVIDENCE,save,now
from matrix import read_json
from q28_exposure import historical_partial

def main():
    source=EVIDENCE/'q28-exposure-9935f3d/state.json'
    raw=read_json(source);cases={}
    for name,result in raw['cases'].items():
        checks=dict(result['checks']);generation=result['historical_generation']
        checks['historical_partial_quality_preserved']=historical_partial(generation,result['historical_attempt']['id'])
        cases[name]=dict(status='passed' if all(checks.values()) else 'failed',checks=checks,upload_http=result['upload_http'],rejection=result['upload_response'],generation_id=generation['id'],execution_status=generation['status'],parse_outcome=generation['diagnostics'].get('parse_outcome'))
    value=dict(observed_at=now(),evidenceKind='Offline checker v2 over saved actual HTTP; no new requests',input_sha256=sha256(source.read_bytes()).hexdigest(),identity=raw['identity'],original_status=raw['status'],correction='Generation.status is execution completed; diagnostics.parse_outcome is the preserved partial quality. Expected quality and all source/hash facts unchanged.',checks=raw['checks'],cases=cases)
    value['status']='passed' if all(value['checks'].values()) and len(cases)==2 and all(c['status']=='passed' for c in cases.values()) else 'failed'
    save(EVIDENCE/'q28-exposure-9935f3d/checker-v2.json',value)
    print(json.dumps(dict(status=value['status'],cases={k:v['status'] for k,v in cases.items()}),ensure_ascii=False,indent=2))
    return 0 if value['status']=='passed' else 2
if __name__=='__main__':raise SystemExit(main())
