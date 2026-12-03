"""SYNTHETIC Q2 wire samples, hand-authored from frozen v2 contract.
These are not retained HTTP/provider/model samples and never count 35 live passes.
"""
import base64
from copy import deepcopy
import json
from urllib.parse import urlencode
from common import canonical_bytes, digest
from observations import PROFILE
from synthetic import sample_case, sample_runtime


def blob(value):
    data = canonical_bytes(value)
    return dict(sha256=digest(data),body_base64=base64.b64encode(data).decode())


def update_receipt(raw, key, mutate, *, index=None):
    container = raw['observations']
    receipt = container[key] if index is None else container[key][index]
    value = json.loads(base64.b64decode(receipt['body_base64']))
    mutate(value)
    if index is None:
        container[key] = blob(value)
    else:
        container[key][index] = blob(value)


def sync_wire(raw):
    """Refresh synthetic record bodies after intentional mutations."""
    for record in raw['http_journal']:
        key = record.pop('_fixture_key', None)
        if key:
            data = canonical_bytes(raw[key]) if key != 'original' else base64.b64decode(raw[key]['body_base64'])
            record['response_sha256'] = digest(data)
            record['response_body_base64'] = base64.b64encode(data).decode()
            record['_fixture_key'] = key


def sample_wire():
    case, spec = sample_case()
    runtime = sample_runtime()
    ident = case['submitted_selection']
    aid, sid, rid = ident['attachment_id'], ident['session_id'], case['run_id']
    prefix = '前一单元保留文字。'
    text = case['source_references'][0]['actual_text']
    full = prefix+chr(10)*2+text
    start = len(prefix)+2
    first = dict(kind='line',line_start=1,line_end=1)
    second = dict(kind='line',line_start=3,line_end=3)
    units = [dict(text=prefix,locator=first),dict(text=text,locator=second)]
    locations = [dict(locator=first,start=0,end=len(prefix),mapping='exact'),
                 dict(locator=second,start=start,end=len(full),mapping='exact')]
    coverage = dict(complete=True,total_units=2,available_units=2,missing=[],limitations=[])
    source = dict(**ident,filename=spec['source_expectation']['upload_filename'],format='txt',units=units,
                  segments=[dict(locator=first,status='ok'),dict(locator=second,status='ok')],diagnostics=[],resources=[],manifest=None)
    bundle = dict(text=full,content_hash=digest(full.encode()),locations=locations,
                  **{key:deepcopy(source[key]) for key in ('units','segments','diagnostics','resources','manifest')})
    ref = dict(**ident,version=2,source_kind='attachment',ref_no=1,filename=source['filename'],source_format='txt',
        actual_text=text,content_hash=digest(text.encode()),source_locations=[deepcopy(locations[1])],location_status='partial',
        precise_location=False,text_offset_basis='normalized_full_text',span_start=start,span_end=len(full),
        coverage=dict(**coverage,text_complete=False,full_text_characters=len(full),included_characters=len(text)))
    retrieved = {k:deepcopy(v) for k,v in ref.items() if k not in ('actual_text','ref_no')}
    context = dict(run_id=rid,version=2,mode='attachment',state='frozen',frozen_at='2026-10-28T00:00:00Z',
        selected_knowledge_base_ids=[],selected_attachment_ids=[aid],retrieved=[retrieved],included=[deepcopy(ref)],skipped=[],
        prompt_messages=case['context']['prompt_messages'],cited_ref_nos=[1],
        coverage=dict(complete=False,task='focused',model_invoked=True,prompt_messages_sha256=case['prompt_capture']['messages_sha256'],
            attachments=[dict(attachment_id=aid,filename=source['filename'],complete=False,parsing_complete=True,
                included_spans=[dict(start=start,end=len(full))],coverage=coverage)],limitations=[]))
    snapshot = dict(id=aid,**{k:v for k,v in ident.items() if k!='attachment_id'},filename=source['filename'],format='txt',parser='lightweight',
        parse_status='ready',coverage=coverage,diagnostics=[],size_bytes=1)
    question = dict(request_id='60000000-0000-0000-0000-000000000001',question=spec['question'],attachment_ids=[aid],knowledge_base_ids=[])
    run = dict(id=rid,session_id=sid,role='assistant',run_state='succeeded',content=case['answer'],last_seq=1,
        execution_context=dict(version=2,mode='attachment',knowledge_base_ids=[],attachment_ids=[aid],attachment_selections=[dict(**ident)]),
        turn_context=deepcopy(context),source_references=[deepcopy(ref)])
    manifest = dict(request_id='70000000-0000-0000-0000-000000000001',client_ids=['80000000-0000-0000-0000-000000000001'],parser_overrides={})
    upload = dict(request_id=manifest['request_id'],items=[dict(client_id=manifest['client_ids'][0],filename=source['filename'],attachment=deepcopy(snapshot),error=None)])
    common = dict(schema_version=1,run_id=rid,session_id=sid,integration_commit=runtime['integration_commit'],
        namespaces=runtime['namespaces'],coordinator_message_id=runtime['coordinator_message_id'],observed_at='2026-10-28T00:00:01Z',provenance='synthetic_observation')
    logical = canonical_bytes(context['prompt_messages'])
    model = dict(common,kind='model_invocation',provenance='synthetic_model_boundary',invocation_id='synthetic-invocation-1',model=runtime['model'],
        captured_before_model_call=True,capture_phase='before_invoke',invoked=True,messages=context['prompt_messages'],
        logical_messages_sha256=digest(logical),logical_messages_bytes_base64=base64.b64encode(logical).decode())
    observations = dict(schema_version=1,profile=PROFILE,run_id=rid,model_receipts=[blob(model)],
        retrieval_receipt=blob(dict(common,kind='retrieval',kb_retrieval_calls=0,embedding_calls=0,vector_search_calls=0)),
        database_receipt=blob(dict(common,kind='database',before=dict(document_ids=['existing-document'],hidden_kb_ids=[]),after=dict(document_ids=['existing-document'],hidden_kb_ids=[]))),
        source_context_receipts=[blob(dict(common,**ident,kind='source_context',bundle=bundle,warnings=[]))],artifact_receipts=[],
        semantic_review_receipt=blob(dict(common,kind='semantic_review',verdict='pass',reviewer='synthetic-test',notes='Synthetic structure check only, no human/live semantic acceptance.')))
    raw = dict(session=dict(id=sid),upload_manifest=manifest,upload=upload,attachment=snapshot,question=question,
        submission=dict(assistant_message=dict(id=rid,session_id=sid)),run=run,context=context,source=source,
        original=deepcopy(case['original']),resources=[],observations=observations,http_journal=[])
    raw['original']['response_headers'] = {'Content-Type':'text/plain','ETag':raw['original']['etag']}
    frozen = urlencode(dict(version=ident['source_hash'],attempt_id=ident['attempt_id'],generation_id=ident['generation_id']))
    paths = [('session','POST','/api/v1/sessions',201),('upload','POST',f'/api/v1/sessions/{sid}/attachments',202),
        ('attachment','GET',f'/api/v1/sessions/{sid}/attachments/{aid}',200),('submission','POST',f'/api/v1/sessions/{sid}/questions',202),
        ('run','GET',f'/api/v1/runs/{rid}',200),('context','GET',f'/api/v1/runs/{rid}/context',200),
        ('source','GET',f'/api/v1/sessions/{sid}/attachments/{aid}/source?'+frozen,200),
        ('original','GET',f'/api/v1/sessions/{sid}/attachments/{aid}/original?'+urlencode(dict(version=ident['source_hash'])),200)]
    for key,method,path,status in paths:
        record = dict(seq=len(raw['http_journal'])+1,method=method,path=path,status_code=status,
            response_headers=raw['original']['response_headers'] if key=='original' else {'Content-Type':'application/json'},
            request_sha256=None,request_body_base64=None,_fixture_key=key)
        if key == 'submission':
            request = canonical_bytes(question)
            record.update(request_sha256=digest(request),request_body_base64=base64.b64encode(request).decode())
        if key == 'upload':
            from common import pinned_path
            line = chr(13)+chr(10)
            boundary = 'synthetic-raw-boundary'
            body = (f'--{boundary}'+line+'Content-Disposition: form-data; name="manifest"'+line+line).encode()+canonical_bytes(manifest)+(line+f'--{boundary}'+line+f'Content-Disposition: form-data; name="files"; filename="{source["filename"]}"'+line+line).encode()+pinned_path(spec['source_expectation']['path']).read_bytes()+(line+f'--{boundary}--'+line).encode()
            record.update(request_body_base64=base64.b64encode(body).decode(),request_sha256=digest(body),request_content_type='multipart/form-data; boundary='+boundary)
        raw['http_journal'].append(record)
    envelope = dict(version=1,session_id=sid,run_id=rid,seq=1,time='2026-10-28T00:00:01Z',data=dict(run_state='succeeded'))
    event = dict(event='run_finished',id=rid+':1',envelope=envelope)
    event_bytes = ('id: '+rid+':1'+chr(10)+'event: run_finished'+chr(10)+'data: '+json.dumps(envelope,ensure_ascii=False)+chr(10)*2).encode()
    raw['events'] = dict(status_code=200,body_base64=base64.b64encode(event_bytes).decode(),sha256=digest(event_bytes),events=[event],terminal_seen=True)
    raw['http_journal'].append(dict(seq=len(raw['http_journal'])+1,method='GET',path=f'/api/v1/runs/{rid}/events',status_code=200,
        response_headers={'Content-Type':'text/event-stream'},response_sha256=digest(event_bytes),response_body_base64=base64.b64encode(event_bytes).decode()))
    sync_wire(raw)
    return raw,spec,runtime
