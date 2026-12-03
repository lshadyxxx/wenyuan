"""Opt-in PostgreSQL concurrency checks using a disposable schema, no cloud calls."""
from support.generations_postgres import world
from support.chat35_migration_baseline import migration_baseline
from concurrent.futures import ThreadPoolExecutor
from support import scenarios_generations as scenarios


def test_concurrent_identical_rebuilds_publish_one_identity(world):
    doc,_,runner=scenarios.completed(world)
    url='/api/v1/documents/'+doc['id']
    payload={'chunking':{'child_size':128}}
    info=world[0].post(url+'/processing/preview',json=payload).json()
    payload['preview_token']=info['preview_token']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:world[0].post(url+'/processing/rebuild',json=payload),range(2)))
    assert [r.status_code for r in results]==[202,202]
    assert results[0].json()['id']==results[1].json()['id']
    assert len(world[0].get(url+'/generations').json())==2

def test_concurrent_distinct_rebuilds_serialize_on_document(world):
    doc,_,_=scenarios.completed(world)
    url='/api/v1/documents/'+doc['id']
    payloads=[]
    for size in [128,160]:
        payload={'chunking':{'child_size':size}}
        info=world[0].post(url+'/processing/preview',json=payload).json()
        payloads.append({**payload,'preview_token':info['preview_token']})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda p:world[0].post(url+'/processing/rebuild',json=p),payloads))
    assert sorted(r.status_code for r in results)==[202,409]
    assert next(r for r in results if r.status_code==409).json()['code']=='processing_busy'

def test_persisted_failure_does_not_switch_current(world):
    scenarios.failed_rebuild_keeps_old_edits_and_disabled_until_explicit_retry(world)

def test_expired_worker_cannot_publish_in_postgresql(world):
    scenarios.late_rebuild_worker_cannot_switch_and_recovery_uses_same_generation(world)

def test_legacy_migration_preserves_all_ids_and_backfills_current(migration_baseline):
    old = migration_baseline('0003_parsing_drafts')
    old.upgrade_preserving_records()
    with old.client() as client:
        url = '/api/v1/documents/' + str(old.ids['document'])
        response = client.get(url + '/chunks')
        assert response.status_code == 200, response.text
        after = response.json()
        assert after['draft_set_id'] == str(old.ids['draft'])
        assert {item['id'] for item in after['items']} == {str(old.ids['child'])}
        assert {item['id'] for item in after['parents']} == {str(old.ids['parent'])}
        assert after['items'][0]['parent_id'] == str(old.ids['parent'])
        for item in after['items'] + after['parents']:
            assert item['revision_id'] == str(old.ids[item['kind'] + '_revision'])
            assert item['content'] == '退货规则：商品签收后七天内可申请退货。'
        assert after['generation_id'] and after['is_current']
        generations = client.get(url + '/generations').json()
        assert len(generations) == 1 and generations[0]['pipeline_version'] == 'legacy-result-v0'
        assert generations[0]['is_current']
