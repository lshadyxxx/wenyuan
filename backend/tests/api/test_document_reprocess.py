"""Full reprocessing is distinct from retry and saved-artifact rebuild."""
from uuid import UUID, uuid4
from sqlalchemy import delete
from sqlalchemy.orm import Session
from support.documents import world
from support.parsing import prepare, tick
from support.generations import request_rebuild
from app.modules.ingestion.models import ParsingArtifact

def completed(world):
    doc, step, provider, runner = prepare(world)
    provider.states = ['done']
    tick(world, step, runner)
    tick(world, step, runner)
    return doc, step, provider, runner

def details(world, doc):
    response = world[0].get(f"/api/v1/documents/{doc['id']}/parsing")
    assert response.status_code == 200, response.text
    return response.json()

def config(world, doc):
    r = world[0].get(f"/api/v1/documents/{doc['id']}/parsing/config")
    assert r.status_code == 200, r.text
    return r.json()

def reprocess(world, doc, actual=None, **changes):
    actual = actual or config(world, doc)
    payload = dict(engine=actual['engine'], options=actual['options'], chunking=actual['chunking'], expected_attempt_id=actual['attempt_id'], expected_config_fingerprint=actual['config_fingerprint'])
    payload.update(changes)
    return world[0].post(f"/api/v1/documents/{doc['id']}/parsing/reprocess", json=payload)

def test_same_engine_reprocess_changes_options_and_preserves_history(world):
    doc, _, provider, runner = completed(world)
    old = details(world, doc)
    page = world[0].get(f"/api/v1/documents/{doc['id']}/chunks").json()
    old_config = config(world, doc)
    chunking = {**old_config['chunking'], 'child_size': 128, 'languages': ['zh'], 'separators': ['。']}
    r = reprocess(world, doc, options={'mineru_mode': 'pipeline'}, chunking=chunking)
    assert r.status_code == 200, r.text
    new = details(world, doc)
    assert new['id'] != old['id'] and new['sequence'] == 2 and new['mineru_mode'] == 'pipeline'
    assert new['previous_attempt_id'] == old['id'] and new['step_id'] != old['step_id']
    assert config(world, doc)['chunking'] == chunking
    assert config(world, doc)['busy']
    assert reprocess(world, doc, old_config, options={'mineru_mode': 'pipeline'}).status_code == 409
    tick(world, UUID(new['step_id']), runner); tick(world, UUID(new['step_id']), runner)
    assert provider.creates == 2
    historical = world[0].get(f"/api/v1/documents/{doc['id']}/chunks", params={'draft_set_id': page['draft_set_id']}).json()
    assert historical['items'] == page['items'] and not historical['is_current']
    current = world[0].get(f"/api/v1/documents/{doc['id']}/chunks").json()
    assert all(not c['confirmed_revision_id'] for c in current['items'])
    assert world[0].get(f"/api/v1/documents/{doc['id']}/artifacts/{old['artifacts'][0]['id']}").status_code == 200

def test_rebuilt_actual_config_and_no_change_or_wrong_endpoint(world):
    doc, _, provider, runner = completed(world)
    old = config(world, doc)
    assert reprocess(world, doc).json()['code'] == 'processing_config_unchanged'
    r = reprocess(world, doc, chunking={'child_size': 128})
    assert r.status_code == 409 and r.json()['code'] == 'use_saved_artifact'
    _, gen = request_rebuild(world, doc, {'child_size': 128})
    tick(world, UUID(gen['step_id']), runner)
    actual = config(world, doc)
    assert actual['chunking']['child_size'] == 128 and actual['can_rebuild'] and not actual['busy']
    assert actual['config_fingerprint'] != old['config_fingerprint']
    assert provider.creates == 1
    r = reprocess(world, doc, old, options={'mineru_mode':'pipeline'})
    assert r.status_code == 409 and r.json()['code'] == 'processing_config_changed'
    r = reprocess(world, doc, options={'mineru_mode':'pipeline'})
    assert r.status_code == 200, r.text
    assert config(world, doc)['chunking']['child_size'] == 128

def test_without_saved_artifact_chunk_change_reparses_source(world):
    doc, _, _, _ = completed(world)
    with Session(world[2]) as session, session.begin():
        session.execute(delete(ParsingArtifact).where(ParsingArtifact.attempt_id == UUID(details(world, doc)['id'])))
    actual = config(world, doc)
    assert not actual['can_rebuild']
    r = reprocess(world, doc, chunking={'child_size':128})
    assert r.status_code == 200, r.text
    assert details(world, doc)['sequence'] == 2

def test_full_reprocess_validation_busy_invalid_options_and_scoping(world):
    doc, step, provider, runner = prepare(world)
    tick(world,step,runner)
    r = reprocess(world, doc, options={'mineru_mode':'pipeline'})
    assert r.status_code == 409 and r.json()['code'] == 'parsing_busy'
    provider.states=['done']; tick(world,step,runner)
    for changes in ({'options':{'mineru_mode':'auto'}}, {'options':{'pdf_force_scanned':True}}, {'chunking':{'parent_size':128,'child_size':256}}, {'chunking':{'unknown':True}}):
        r = reprocess(world, doc, **changes)
        assert r.status_code == 422, r.text
    assert details(world, doc)['sequence'] == 1
    url = f"/api/v1/documents/{doc['id']}"
    assert world[0].get(url,params={'knowledge_base_id':doc['knowledge_base_id']}).status_code == 200
    assert world[0].get(url,params={'knowledge_base_id':str(uuid4())}).status_code == 404
    assert world[0].delete(url).status_code == 204
    assert world[0].get(url).status_code == 404
    assert world[0].get(url+'/parsing/config').status_code == 404
