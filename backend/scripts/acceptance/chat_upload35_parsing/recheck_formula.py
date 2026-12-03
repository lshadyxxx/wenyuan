"""Recheck preserved XLSM responses offline; never change historical run state."""
from pathlib import Path
from hashlib import sha256
from run import EVIDENCE,source_checks,save
from matrix import HERE,read_json
def main():
    previous=read_json(EVIDENCE/'final-formula-checker-v1.json')
    expected={case['id']:case for case in read_json(HERE/'expected.json')['supplements']}
    results={}
    for key,result in previous['cases'].items():
        case=expected[result['case_id']]
        checks=dict(result['checks']);checks.update(source_checks(case,result['document'],result['draft'],result['parsing'],result['view'],result['original']))
        results[key]=dict(status='passed' if all(checks.values()) else 'failed',document_id=result['document']['id'],attempt_id=result['parsing']['id'],generation_id=result['draft']['generation_id'],source_file_id=result['document']['source_file_id'],source_version=case['sha256'],previous_failed_checks=[k for k,v in result['checks'].items() if not v],checks=checks,row4=[u for u in result['view']['units'] if u['locator'].get('sheet')=='Visible' and u['locator'].get('row')==4])
    save(EVIDENCE/'final-formula-checker-v2.json',dict(method='Offline recheck of unchanged saved actual HTTP responses; no uploads/reparse/network and no historical state rewrite',expected_sha256=sha256((HERE/'expected.json').read_bytes()).hexdigest(),checker_sha256=sha256((HERE/'run.py').read_bytes()).hexdigest(),cases=results))
    print({key:value['status'] for key,value in results.items()})
    return 0 if all(value['status']=='passed' for value in results.values()) else 2
if __name__=='__main__':raise SystemExit(main())