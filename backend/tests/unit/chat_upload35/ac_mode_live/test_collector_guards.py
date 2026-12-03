"""Offline guards only. These tests never count as live mode acceptance."""
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch
import pytest

HERE=Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa'
sys.path.insert(0,str(HERE))
import mode_live as m

def runtime():
    return dict(acceptance_authorized=True,runtime_ready=True,integration_commit=m.COMMIT,no_model_mocks=True,
        base_url='http://127.0.0.1:18035',namespaces={'database':'chat35_20261028'},
        services={k:{'commit':m.COMMIT} for k in ('api','worker','frontend')})

@pytest.mark.parametrize('key,value',[('acceptance_authorized',False),('runtime_ready',False),('no_model_mocks',False),('integration_commit','wrong'),('base_url','http://127.0.0.1:8000')])
def test_preflight_refuses_wrong_authority(key,value):
    r=runtime();r[key]=value
    with pytest.raises(ValueError):m.preflight(r)

def test_preflight_accepts_only_pinned_runtime():
    m.preflight(runtime())

def test_expiry_refuses_foreign_attachment_before_settings_or_db():
    with pytest.raises(ValueError,match='not registered'):
        m.expire_own(runtime(),dict(sessions={'own':'label'},attachments={'own':['mine']}),'own','foreign',None)

@pytest.mark.parametrize('budget',[0,11])
def test_question_budget_rejected_before_output_creation(tmp_path,budget):
    with pytest.raises(ValueError,match='budget'):
        m.Collector(runtime(),tmp_path,tmp_path/'output',tmp_path/'observations',max_questions=budget)
    assert not (tmp_path/'output').exists()

def test_import_has_no_http_or_subprocess_side_effects():
    with patch.object(m.subprocess,'run',side_effect=AssertionError('unexpected subprocess')),patch.object(m.HttpJournal,'__init__',side_effect=AssertionError('unexpected HTTP')):
        spec=importlib.util.spec_from_file_location('mode_live_isolated',HERE/'mode_live.py')
        value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)

def test_question_budget_counts_before_transport_and_never_retries():
    c=object.__new__(m.Collector)
    c.registry={'sessions':{'sid':'plain'},'attachments':{'sid':[]}}
    c.max_questions=1;c.questions=0;c.specs={'plain-arithmetic':{'id':'plain-arithmetic','question':'17+25?'}}
    class Http:
        log=[]
        count=0
        def request(self,*args,**kwargs):
            self.count+=1
            raise TimeoutError('ambiguous transport')
    c.http=Http()
    with pytest.raises(TimeoutError):c.question('plain-arithmetic','sid')
    assert c.questions==c.http.count==1
    with pytest.raises(ValueError,match='budget'):c.question('plain-arithmetic','sid')
    assert c.http.count==1

EVIDENCE=HERE.parents[3]/'docs/implementation/chat-upload-35/evidence/AC/modes-live'

def retained(name):
    if not EVIDENCE.is_dir(): pytest.skip('Historical HTTP bundle not migrated; no Wenyuan live acceptance claimed.')
    import json
    load=lambda p:json.loads(p.read_text(encoding='utf-8'))
    raw=load(EVIDENCE/'collection/cases'/name/'raw.json')
    rid=raw['run']['id']
    observations=load(EVIDENCE/'observations/receipts'/(rid+'.json'))
    summary=load(EVIDENCE/'observations/raw'/rid/'observation-summary.json')
    spec=next((s for s in load(HERE/'modes.json')['cases'] if s['id']==name),dict(id=name,mode='knowledge_base',expected={}))
    rt=load(EVIDENCE/'collection/runtime.json')
    return raw,observations,spec,rt,summary

def normalize(values):
    raw,observations,spec,rt,summary=values
    return m.normalize_case(raw,observations,spec,rt,observer_summary=summary)

def test_actual_retained_no_model_is_distinct_from_mode_pass():
    case=normalize(retained('comparison-absent-attachment'))
    assert case['classification']=='deterministic_insufficiency_no_model'
    assert case['actual_model_calls']==0
    assert case['strict_mode_eligible'] is False
    assert 'prompt_capture' not in case

def test_missing_receipts_cannot_be_inferred_as_zero():
    raw,obs,spec,rt,summary=retained('comparison-absent-attachment')
    with pytest.raises(ValueError,match='explicit retained zero'):
        m.normalize_case(raw,obs,spec,rt)

def test_observer_count_must_match_model_receipts():
    values=retained('comparison-absent-attachment')
    values[-1]['counters']['main_model']=1
    with pytest.raises(ValueError,match='model count differs'):normalize(values)

def test_changed_parsed_answer_fails_literal_http_binding():
    values=retained('plain-arithmetic')
    values[0]['run']['content']='43'
    with pytest.raises(ValueError,match='not bound'):normalize(values)

def test_changed_submitted_scope_fails_literal_request_binding():
    values=retained('plain-arithmetic')
    values[0]['question']['knowledge_base_ids']=[m.KB]
    with pytest.raises(ValueError,match='request bytes'):normalize(values)

def test_changed_model_receipt_hash_rejected():
    values=retained('plain-arithmetic')
    values[1]['model_receipts'][0]['sha256']='a'*64
    with pytest.raises(ValueError,match='bytes/hash mismatch'):normalize(values)

def test_missing_real_model_receipt_is_not_no_model_success():
    values=retained('plain-arithmetic')
    values[1]['model_receipts']=[]
    with pytest.raises(ValueError,match='model count differs'):normalize(values)

def test_changed_journal_hash_rejected():
    values=retained('plain-arithmetic')
    values[0]['http_journal'][0]['response_sha256']='a'*64
    with pytest.raises(ValueError,match='bytes/hash mismatch'):normalize(values)

@pytest.mark.skipif(not EVIDENCE.is_dir(), reason="Historical HTTP bundle not migrated.")
def test_offline_replay_has_no_live_calls(tmp_path):
    with patch.object(m.subprocess,'run',side_effect=AssertionError('Orca forbidden in replay')),patch.object(m.HttpJournal,'__init__',side_effect=AssertionError('HTTP forbidden in replay')):
        report=m.replay_evidence(EVIDENCE/'collection',EVIDENCE/'observations',EVIDENCE/'semantic-reviews.json',EVIDENCE/'kb-binding.json',tmp_path/'replay')
    assert report['main_four_passed'] is True
    assert report['passed']==9
    assert report['executed_http'] is False
    assert report['actual_new_model_calls']==0
    no_model=next(r for r in report['results'] if r['id']=='comparison-absent-attachment')
    assert no_model['passed'] is False
    assert no_model['strict_eligible'] is False
