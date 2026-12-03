"""Hand-authored local normalized evidence: checker test only, never real API data."""
import base64
from copy import deepcopy
from common import HERE, canonical_bytes, digest, read_json, pinned_path

def sample_case():
    spec=next(x for x in read_json(HERE/'questions.json')['cases'] if x['extension']=='txt')
    text='采购总额2514.00元；温度传感器验收误差上限0.50 °C。'
    identity=dict(attachment_id='10000000-0000-0000-0000-000000000001',session_id='20000000-0000-0000-0000-000000000001',
                  attempt_id='30000000-0000-0000-0000-000000000001',generation_id='40000000-0000-0000-0000-000000000001',source_hash=spec['source_expectation']['sha256'])
    locator=dict(kind='line',line_start=1,line_end=1)
    coverage=dict(complete=True,total_units=1,available_units=1,missing=[],limitations=[])
    ref=dict(**identity,source_kind='attachment',ref_no=1,filename='F6-source.txt',actual_text=text,content_hash=digest(text.encode()),
             source_locations=[dict(start=0,end=len(text),unit_index=0,unit_start=0,unit_end=len(text),locator=locator,mapping='exact')])
    messages=[dict(role='system',content='依据下列解析文字回答，逐项使用[1]引用。'+text),dict(role='user',content=spec['question'])]
    payload=canonical_bytes(dict(model='synthetic-checker-only',messages=messages))
    run='50000000-0000-0000-0000-000000000001'
    case=dict(case_id=spec['id'],extension='txt',provenance='synthetic_checker',status='completed',input_kind='parsed_text',run_id=run,
       model_calls=dict(main_model=1,synthetic=True),attachment=dict(**identity,parse_status='ready',coverage=coverage,parser='lightweight'),
       submitted_selection=dict(identity),source=dict(**identity,units=[dict(text=text,locator=locator)],coverage=coverage,diagnostics=[],resources=[]),
       context=dict(run_id=run,version=2,mode='attachment',state='frozen',frozen_at='2026-10-28T00:00:00Z',
                    selected_knowledge_base_ids=[],selected_attachment_ids=[identity['attachment_id']],retrieved=[],included=[deepcopy(ref)],skipped=[],
                    prompt_messages=messages,cited_ref_nos=[1],coverage=coverage),
       prompt_capture=dict(kind='synthetic_checker',messages=deepcopy(messages),messages_sha256=digest(canonical_bytes(messages)),
                           captured_before_model_call=True,logical_messages_sha256=digest(canonical_bytes(messages)),logical_messages_bytes_base64=base64.b64encode(canonical_bytes(messages)).decode(),request_body_base64=base64.b64encode(payload).decode(),request_body_sha256=digest(payload)),
       answer_state='succeeded',answer='采购总额2514.00元[1]；验收误差上限0.50 °C[1]。',source_references=[ref],
       original=dict(status_code=200,sha256=identity['source_hash'],etag=chr(34)+identity['source_hash']+chr(34),computed_from_bytes=True,body_base64=base64.b64encode(pinned_path(spec['source_expectation']['path']).read_bytes()).decode()),resources=[],claims_full_document=False)
    return case,spec


def sample_runtime():
    # Hand-authored checker fixture, never a deployment attestation.
    from common import F6_HASH
    r=read_json(HERE/'runtime-template.json')
    r.update(acceptance_authorized=True,coordinator_message_id='synthetic-only',runtime_ready=True,base_url='http://127.0.0.1:1',
             integration_commit='a'*40,expected_sha256=F6_HASH,questions_sha256=digest((HERE/'questions.json').read_bytes()),
             no_model_mocks=True,namespaces=dict(database='synthetic',bucket='synthetic',collection='synthetic',queue='synthetic'),
             worker_process_identity='synthetic',model=dict(name='synthetic',endpoint_host='invalid.example'))
    for name,service in r['services'].items():
        service.update(commit='a'*40,source_sha256='b'*64,image='synthetic-only',image_sha256='c'*64,port=1 if name!='worker' else None,
                       observed_at='2026-10-28T00:00:00Z',evidence_path='synthetic-only')
    return r
