from support import scenarios_generations as scenarios
from support.generations import completed, request_rebuild
from app.worker.delivery import CeleryPublisher
from uuid import UUID
from sqlalchemy.orm import Session
from support.parsing import world, prepare, tick


def test_sample_http_and_persisted_draft_use_identical_processed_text_and_config(world):
    from support.parsing import archive
    doc,step,provider,runner=prepare(world)
    provider.result=archive(text='# 配送😀\n'+('验货后发货。\n'*240))
    provider.states=['done']
    tick(world,step,runner);tick(world,step,runner)
    url='/api/v1/documents/'+doc['id']
    generation=world[0].get(url+'/generations').json()[0]
    artifacts=world[0].get(url+'/parsing').json()['artifacts']
    artifact=next(a for a in artifacts if a['name']=='generations/'+generation['id']+'/parsed_document.json')
    processed=world[0].get(url+'/artifacts/'+artifact['id']).json()
    sample=world[0].post('/api/v1/chunking/preview',json={
        'text':processed['markdown'],'overrides':generation['chunking']})
    assert sample.status_code==200,sample.text
    sample=sample.json()
    page=world[0].get(url+'/chunks?limit=100').json()
    assert page['total']==len(sample['chunks'])
    assert page['core_version']==sample['core_version']
    parents={p['id']:i for i,p in enumerate(page['parents'])}
    def fields(chunk):
        return {'seq':chunk['seq'],'start':chunk['source_start'],'end':chunk['source_end'],
            'content':chunk['content'],'context_header':chunk['context_header'],
            'parent_index':parents.get(chunk['parent_id'])}
    assert [fields(c) for c in page['parents']]==sample['parents']
    assert [fields(c) for c in page['items']]==sample['chunks']
    assert {k:generation['diagnostics'][k] for k in sample['diagnostics']}==sample['diagnostics']
    assert all(not c['searchable'] for c in page['items'])
    assert provider.creates==provider.uploads==provider.downloads==1

def test_explicit_rebuild_is_idempotent_and_old_draft_is_retrievable(world):
    doc,provider,runner = completed(world)
    url = '/api/v1/documents/'+doc['id']
    old = world[0].get(url+'/chunks').json()
    preview = world[0].post(url+'/processing/preview',json={}).json()
    assert preview.get('input_sha256') and preview['current_draft_set_id'] == old['draft_set_id']
    assert preview['provider_call_required'] is False
    accepted = world[0].post(url+'/processing/rebuild',json={'preview_token':preview['preview_token']})
    assert accepted.status_code == 202, accepted.text
    generation = accepted.json()
    assert world[0].post(url+'/processing/rebuild',json={'preview_token':preview['preview_token']}).json()['id'] == generation['id']
    # Same version/config already produced the initial generation: no duplicate drafts.
    assert generation['draft_set_id'] == old['draft_set_id']
    changed = world[0].post(url+'/processing/preview',json={'chunking':{'chunk_size':256}}).json()
    rebuilt = world[0].post(url+'/processing/rebuild',json={'preview_token':changed['preview_token'],'chunking':{'chunk_size':256}})
    assert rebuilt.status_code == 202,rebuilt.text
    fresh = rebuilt.json()
    assert fresh['id'] != generation['id']
    assert world[0].get(url+'/chunks').json()['draft_set_id'] == old['draft_set_id']
    with Session(world[2]) as session:
        step_id = UUID(fresh['step_id'])
    tick(world,step_id,runner)
    new = world[0].get(url+'/chunks').json()
    assert new['draft_set_id'] != old['draft_set_id']
    assert not set(c['id'] for c in new['items']) & set(c['id'] for c in old['items'])
    history = world[0].get(url+'/chunks?draft_set_id='+old['draft_set_id']).json()
    assert history['items'] == old['items'] and history['is_current'] is False
    assert provider.creates == provider.uploads == provider.downloads == 1


def test_failed_rebuild_keeps_old_edits_and_disabled_until_explicit_retry(world):
    scenarios.failed_rebuild_keeps_old_edits_and_disabled_until_explicit_retry(world)

def test_rebuild_preview_rejects_changed_state_and_concurrent_distinct_work(world):
    from app.modules.chunks.models import Chunk
    doc,_,runner=completed(world)
    url='/api/v1/documents/'+doc['id']
    payload={'chunking':{'child_size':128}}
    preview=world[0].post(url+'/processing/preview',json=payload).json()
    old=world[0].get(url+'/chunks').json()
    with Session(world[2]) as session,session.begin():
        session.get(Chunk,UUID(old['items'][0]['id'])).enabled=False
    response=world[0].post(url+'/processing/rebuild',json={**payload,'preview_token':preview['preview_token']})
    assert response.status_code==409 and response.json()['code']=='processing_preview_stale'
    _,first=request_rebuild(world,doc)
    different={'chunking':{'child_size':160}}
    preview=world[0].post(url+'/processing/preview',json=different).json()
    conflict=world[0].post(url+'/processing/rebuild',json={**different,'preview_token':preview['preview_token']})
    assert conflict.status_code==409 and conflict.json()['code']=='processing_busy'

def test_late_rebuild_worker_cannot_switch_and_recovery_uses_same_generation(world):
    scenarios.late_rebuild_worker_cannot_switch_and_recovery_uses_same_generation(world)

def test_bound_images_are_private_and_cross_document_access_is_rejected(world):
    from io import BytesIO
    from PIL import Image
    from support.parsing import archive
    from support.documents import upload
    doc,step,provider,runner=prepare(world)
    image=BytesIO();Image.new('RGB',(120,120)).save(image,format='PNG')
    provider.result=archive(text='说明正文。\n\n![商品图](images/good.png)',extra={'images/good.png':image.getvalue(),'fake.svg':b'<svg onload="alert(1)"/>'})
    provider.states=['done']
    tick(world,step,runner);tick(world,step,runner)
    url='/api/v1/documents/'+doc['id']
    generation=world[0].get(url+'/generations').json()[0]
    resource=next(r for r in generation['resources'] if r['state']=='stored')
    target=resource['url']
    reference=resource.get('reference')
    assert isinstance(reference,str) and reference.startswith('resource://') and len(reference)==33
    body=world[0].get(url+'/chunks').json()['items'][0]['content']
    assert resource['reference'] in body and target not in body
    response=world[0].get(target)
    assert response.status_code==200 and response.content==image.getvalue()
    assert response.headers['content-type']=='image/png'
    assert response.headers['x-content-type-options']=='nosniff'
    assert response.headers['cache-control'].startswith('private')
    other=upload(world,allow_duplicates=True).json()['documents'][0]
    assert world[0].get(target.replace(doc['id'],other['id'])).status_code==404
    artifacts=world[0].get(url+'/parsing').json()['artifacts']
    svg=next(a for a in artifacts if a['name']=='files/fake.svg')
    raw=world[0].get(url+'/artifacts/'+svg['id'])
    assert raw.status_code==200 and raw.headers['content-type']=='application/octet-stream'
    assert raw.headers['content-disposition'].startswith('attachment')
    old=world[0].get(url+'/chunks').json()
    _,fresh=request_rebuild(world,doc)
    tick(world,UUID(fresh['step_id']),runner)
    rebuilt=world[0].get(url+'/generations').json()[0]
    binding=next(r for r in rebuilt['resources'] if r['state']=='stored')
    assert binding['reference']==resource['reference'] and binding['url']!=target
    assert world[0].get(binding['url']).content==image.getvalue()
    assert world[0].get(target).content==image.getvalue()
    assert world[0].get(binding['url'].replace(rebuilt['id'],generation['id'])).status_code==404
    assert world[0].get(url+'/chunks?draft_set_id='+old['draft_set_id']).json()['items']==old['items']
    assert provider.creates==provider.uploads==provider.downloads==1

def test_initial_processing_failure_has_failed_generation_and_can_resume(world):
    doc,step,provider,runner=prepare(world)
    provider.states=['done']
    tick(world,step,runner)
    world[1].fail_at=world[1].put_count+3
    tick(world,step,runner)
    generations=world[0].get('/api/v1/documents/'+doc['id']+'/generations').json()
    assert generations and generations[0]['status']=='failed'
    assert generations[0]['draft_set_id'] is None
    tick(world,step,runner)
    assert world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()['draft_set_id']

def test_existing_retry_resumes_failed_saved_processing_without_provider_config(world):
    doc,provider,runner=completed(world)
    url,generation=request_rebuild(world,doc)
    world[1].fail_at=world[1].put_count+1
    tick(world,UUID(generation['step_id']),runner)
    world[4].mineru_api_key=''
    retry=world[0].post(url+'/parsing/retry')
    assert retry.status_code==200,retry.text
    tick(world,UUID(generation['step_id']),runner)
    assert world[0].get(url+'/generations').json()[0]['status']=='completed'
    assert provider.creates==provider.uploads==provider.downloads==1

def test_rebuild_outbox_dispatches_parser_worker_and_reports_local_stage(world):
    from support.documents import Broker
    from app.modules.tasks.durable import Dispatcher
    doc,_,runner=completed(world)
    _,generation=request_rebuild(world,doc)
    broker=Broker();dispatcher=Dispatcher(world[4],CeleryPublisher(broker))
    try:
        assert dispatcher.tick() >= 1
    finally:dispatcher.close()
    sends=[args for args,kwargs in broker.sent if kwargs.get('args')==[generation['step_id']]]
    assert sends==[('wenyuan.parse_document',)]
