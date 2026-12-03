import json
from copy import deepcopy
import pytest
from qa_routing.catalog import load_catalog, validate_catalog, objective_checks, grade, summary, HERE, digest

def test_catalog_covers_all_ids_and_pins_provenance():
    assert len(validate_catalog(load_catalog())) == 82

def test_unexecuted_results_never_pass():
    case = load_catalog()['cases'][0]
    assert grade(case, None) is None
    assert objective_checks(case, None) == []
    assert summary([{'status':'blocked','actual':None,'verdict':None}])['graded_pass'] == 0

def test_real_retrieval_call_fails_greeting_invariant():
    case = load_catalog()['cases'][0]
    actual = {'calls':[{'operation':'embed'}], 'message':{'run_state':'succeeded','content':'你好'}}
    assert grade(case, actual) == 'fail'
    actual['calls'] = [{'operation':'stream'}]
    assert grade(case, actual) == 'needs_review'

def test_citation_syntax_is_not_semantic_pass():
    case = load_catalog()['cases'][1]
    actual = {'calls':[], 'message':{'run_state':'succeeded','content':'不受支持的说法[1]', 'source_references':[{'ref_no':1}]}}
    assert grade(case, actual) == 'needs_review'

@pytest.mark.parametrize('mutation', ['duplicate','drift','fabricated_actual','missing_question'])
def test_catalog_rejects_invalid_or_fabricated_cases(mutation):
    catalog = deepcopy(load_catalog())
    if mutation == 'duplicate':catalog['cases'][1]['id'] = 'CB-01'
    elif mutation == 'drift':catalog['cases'][0]['source']['sha256'] = '0'*64
    elif mutation == 'fabricated_actual':catalog['cases'][0]['actual'] = {'copied_expected':True}
    elif mutation == 'missing_question':catalog['cases'][0]['input']['question'] = None
    with pytest.raises(ValueError):validate_catalog(catalog)

def test_corpus_bytes_are_fixed_and_explicitly_synthetic():
    corpus = json.loads((HERE/'corpus.json').read_text(encoding='utf-8'))
    assert not corpus['business_truth']
    for doc in corpus['documents']:
        assert doc['origin'] == 'authored_synthetic'
        assert digest(HERE/doc['path']) == doc['sha256']
        assert '合成评测资料' in (HERE/doc['path']).read_text(encoding='utf-8')

def test_failure_is_not_confused_with_source_gap():
    cases = {c['id']:c for c in load_catalog()['cases']}
    actual = {'calls':[], 'message':{'run_state':'failed','content':'','error':{'code':'retrieval_unavailable'},'source_references':[]}}
    assert objective_checks(cases['CB-29'],actual)[0]['status'] == 'pass'
    assert objective_checks(cases['CB-30'],actual)[0]['status'] == 'fail'

def test_failed_submission_never_passes_without_generation():
    case = load_catalog()['cases'][0]
    actual = {'calls':[], 'message':{'run_state':'not_started','content':''}}
    assert grade(case, actual) == 'fail'

def test_deferred_erp_runtime_is_never_ready():
    cases = {c['id']:c for c in load_catalog()['cases']}
    for i in range(4,9):
        row=cases[f'EX-{i:02d}']
        assert row['applicability']['status']=='deferred'
        assert row['actual'] is None and row['verdict'] is None

def test_ready_cases_have_resolvable_fixture_resources():
    corpus=json.loads((HERE/'corpus.json').read_text(encoding='utf-8'))
    ids={r['id'] for r in corpus['documents']} | {'empty'}
    for case in load_catalog()['cases']:
        if case['applicability']['status']!='ready':continue
        data=case['input']
        refs=set(data['resource_ids']+data.get('attachment_resource_ids',[]))
        refs |= {r for h in data.get('history_setup',[]) for r in h['resource_ids']}
        assert refs <= ids
        assert not data['history'], 'history must be executed, not injected into DB'

def test_assessment_cannot_review_unexecuted_results(tmp_path):
    from qa_routing.assessment import review_summary
    (tmp_path/'results.json').write_text(json.dumps({'results':[{'id':'CB-01','status':'blocked'}]}))
    with pytest.raises(ValueError):
        review_summary(tmp_path,[{'id':'CB-01'}])

def test_assessment_rejects_drifted_evidence(tmp_path):
    from qa_routing.assessment import review_summary
    (tmp_path/'results.json').write_text(json.dumps({'results':[{'id':'CB-01','status':'executed'}]}))
    (tmp_path/'CB-01').mkdir()
    (tmp_path/'CB-01'/'actual.json').write_text('{}')
    with pytest.raises(ValueError):
        review_summary(tmp_path,[{'id':'CB-01','actual_sha256':'0'*64}])

def test_retained_postgres_baseline_has_consistent_raw_evidence():
    from qa_routing.evidence import audit
    from qa_routing.catalog import ROOT
    run=ROOT/'docs/validation/qa-routing/runs/baseline-20261029-05-pg'
    result=audit(run)
    assert result['cases_executed']==29
    assert result['actual_runs_including_history']==33
    assert result['errors']==[]

def test_audit_detects_tampering_with_raw_http(tmp_path):
    import shutil
    from qa_routing.evidence import audit
    from qa_routing.catalog import ROOT
    original=ROOT/'docs/validation/qa-routing/runs/baseline-20261029-05-pg'
    target=tmp_path/'run'
    shutil.copytree(original,target)
    body=target/'CB-01/run.response.body'
    body.write_bytes(body.read_bytes()+b' ')
    assert any('HTTP body drift' in e for e in audit(target)['errors'])
