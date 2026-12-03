from support.review import reviewed, check, confirmation, save
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkRevision, ChunkConfirmation
from app.modules.documents.models import Document
from support.parsing import world


def test_edit_creates_immutable_revision_checks_and_preserves_old_pointers(world):
    doc,page,chunk=reviewed(world)
    original=chunk['content']
    with Session(world[2]) as session,session.begin():
        c=session.get(Chunk,UUID(chunk['id']));c.confirmed_revision_id=c.active_revision_id=c.draft_revision_id;c.enabled=False
    result=save(world,chunk,'更新后的退货规则：商品签收后十四天内可申请退货。😀')
    assert result.status_code==200,result.text
    fresh=result.json()['chunk']
    assert fresh['revision']==2 and fresh['edit_version']==2 and fresh['enabled'] is False
    assert fresh['confirmed_revision_id']==fresh['active_revision_id']==chunk['revision_id']
    assert fresh['searchable'] is False and fresh['precise_location'] is False
    assert fresh['source_locations']==chunk['source_locations']
    with Session(world[2]) as session:
        assert session.get(ChunkRevision,UUID(chunk['revision_id'])).content==original
        assert len(session.scalars(select(ChunkRevision).where(ChunkRevision.chunk_id==UUID(chunk['id']))).all())==2
    stale=save(world,chunk,'不能覆盖')
    assert stale.status_code==409 and stale.json()['code']=='version_conflict'
    assert world[0].get('/api/v1/chunks/'+chunk['id']).json()['content']==fresh['content']
    same=save(world,fresh,fresh['content'])
    assert same.json()['chunk']['revision_id']==fresh['revision_id']


def test_checked_current_revision_confirms_idempotently_without_index_or_toggle(world):
    _,_,chunk=reviewed(world)
    row=check(world,chunk); payload=confirmation(row,True)
    url='/api/v1/chunks/'+chunk['id']
    toggle=world[0].patch(url+'/enabled',json={'enabled':False,'expected_toggle_version':1})
    assert toggle.status_code==200 and toggle.json()['toggle_version']==2
    result=world[0].post(url+'/confirm',json=payload)
    assert result.status_code==200,result.text
    assert result.json()['state']=='confirmed_pending_index' and result.json()['indexed'] is False
    assert result.json()['chunk']['enabled'] is False and result.json()['chunk']['active_revision_id'] is None
    assert world[0].post(url+'/confirm',json=payload).json()==result.json()
    assert world[0].patch(url+'/enabled',json={'enabled':True,'expected_toggle_version':1}).status_code==409
    with Session(world[2]) as session:
        saved=session.scalar(select(ChunkConfirmation))
        assert saved.revision_id==UUID(chunk['revision_id']) and saved.check_id==UUID(row['check']['id'])
        assert len(session.scalars(select(ChunkConfirmation)).all())==1
    new=save(world,chunk,'新的草稿修改后仍不能取代之前已确认的目标修订。').json()['chunk']
    assert new['confirmed_revision_id']==chunk['revision_id'] and not new['enabled']


def test_old_check_cannot_approve_new_content_or_new_model_config(world):
    _,_,chunk=reviewed(world)
    row=check(world,chunk);old=confirmation(row,True)
    fresh=save(world,chunk,'这是新增的内容，旧检查报告绝不能批准此正文。').json()['chunk']
    url='/api/v1/chunks/'+chunk['id']+'/confirm'
    assert world[0].post(url,json=old).status_code==409
    forged={**old,'revision_id':fresh['revision_id'],'expected_edit_version':fresh['edit_version']}
    assert world[0].post(url,json=forged).json()['code']=='check_stale'
    current=check(world,fresh);world[4].embedding_model_max_input_bytes=9000
    rejected=world[0].post(url,json=confirmation(current,True))
    assert rejected.status_code==409 and rejected.json()['code']=='check_stale'
    current=check(world,fresh)
    assert world[0].post(url,json=confirmation(current,True)).status_code==200


def test_missing_page_warns_requires_exact_acceptance_and_does_not_invent_page(world):
    _,_,chunk=reviewed(world,mapped=False)
    row=check(world,chunk)
    assert row['chunk']['source_locations']==[]
    assert 'source_page_not_reliably_mapped' in [i['code'] for i in row['check']['checks']]
    url='/api/v1/chunks/'+chunk['id']+'/confirm'
    result=world[0].post(url,json=confirmation(row))
    assert result.status_code==422 and result.json()['code']=='warnings_not_accepted'
    assert world[0].post(url,json=confirmation(row,True)).status_code==200


@pytest.mark.parametrize('text,limit,expected',[('  ',8192,'empty_content'),('x'*8193,8192,'embedding_input_too_large'),
    ('中'*21846,100000,'milvus_text_too_large'),('正常可保存的正文，但模型限额尚未核定。',0,'embedding_limit_unconfigured')], ids=['empty','model-bound','milvus-bound','unconfigured'])
def test_blockers_cannot_be_accepted_away(world,text,limit,expected):
    _,_,chunk=reviewed(world)
    world[4].embedding_model_max_input_bytes=limit
    row=save(world,chunk,text).json()
    assert expected in [i['code'] for i in row['check']['checks'] if i['severity']=='blocker']
    response=world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(row,True))
    assert response.status_code==422 and response.json()['code']=='review_blocked'
    with Session(world[2]) as session: assert session.scalar(select(ChunkConfirmation)) is None


def test_empty_body_does_not_report_embedding_overflow(world, tmp_path):
    from support.indexing import configured
    _, _, chunk = reviewed(world)
    configured(world, tmp_path)
    row = save(world, chunk, ' \n\t').json()
    blockers = [item['code'] for item in row['check']['checks'] if item['severity'] == 'blocker']
    assert blockers == ['empty_content']
    assert 'embedding_token_count' not in [item['code'] for item in row['check']['checks']]
    response = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(row, True))
    assert response.status_code == 422 and response.json()['code'] == 'review_blocked'


def test_duplicate_warning_is_same_result_only_and_sibling_edit_invalidates_check(world):
    doc,page,chunk=reviewed(world,text='配送规则。'*200)
    other=page['items'][1]
    first=save(world,chunk,'同一份结果中完全重复的配送规则正文，需要明确接受。').json()
    second=save(world,other,first['chunk']['content']).json()
    assert 'duplicate_content' in [i['code'] for i in second['check']['checks']]
    response=world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(first,True))
    assert response.status_code==409 and response.json()['code']=='check_stale'
    latest=check(world,first['chunk'])
    duplicate=next(i for i in latest['check']['checks'] if i['code']=='duplicate_content')
    assert duplicate['related_chunk_ids']==[other['id']]


def test_batch_reports_partial_results_and_rejects_cross_document_scope(world):
    doc,page,chunk=reviewed(world,text='配送规则。'*240)
    rows=[save(world,c,text).json() for c,text in zip(page['items'][:3],[
        '正常完整可用的配送规则正文，达到最低长度并且保留来源。','', '短正文'])]
    # Build reports together after all writes, so every report sees the same duplicate scope.
    response=world[0].post('/api/v1/documents/'+doc['id']+'/review?limit=100',json={
        'draft_set_id':page['draft_set_id'],'chunk_ids':[r['chunk']['id'] for r in rows]})
    assert response.status_code==200,response.text
    rows=response.json()['items']
    payload={'draft_set_id':page['draft_set_id'],'items':[dict(chunk_id=r['chunk']['id'],**confirmation(r)) for r in rows]}
    result=world[0].post('/api/v1/documents/'+doc['id']+'/confirm',json=payload)
    assert result.status_code==200,result.text
    assert [r['status'] for r in result.json()['results']]==['confirmed','rejected','rejected']
    payload['items'][2]=dict(chunk_id=rows[2]['chunk']['id'],**confirmation(rows[2],True))
    result=world[0].post('/api/v1/documents/'+doc['id']+'/confirm',json=payload)
    assert result.json()['results'][2]['status']=='confirmed'
    bad={**payload,'items':[{**payload['items'][0],'chunk_id':str(uuid4())}]}
    assert world[0].post('/api/v1/documents/'+doc['id']+'/confirm',json=bad).json()['results'][0]['code']=='invalid_review_scope'
    assert world[0].post('/api/v1/documents/'+doc['id']+'/confirm',json={**payload,'items':[payload['items'][0]]*2}).status_code==422
    with Session(world[2]) as session:
        assert all(c.active_revision_id is None for c in session.scalars(select(Chunk)))
        assert len(session.scalars(select(ChunkConfirmation)).all())==2


@pytest.mark.parametrize('delete_kb',[False,True])
def test_deleted_resources_reject_every_review_operation(world,delete_kb):
    doc,page,chunk=reviewed(world,text='退货规则。'*200);row=check(world,chunk)
    if delete_kb:
        kb='/api/v1/knowledge-bases/'+doc['knowledge_base_id']
        token=world[0].get(kb+'/deletion-preview').json()['preview_token']
        assert world[0].request('DELETE',kb,json={'preview_token':token}).status_code==204
    else: assert world[0].delete('/api/v1/documents/'+doc['id']).status_code==204
    assert save(world,chunk,'删除之后不得恢复资格').status_code==404
    url='/api/v1/chunks/'+chunk['id']
    assert world[0].get(url).status_code==404
    assert world[0].post(url+'/check',json={'revision_id':chunk['revision_id'],'expected_edit_version':1}).status_code==404
    assert world[0].post(url+'/confirm',json=confirmation(row,True)).status_code==404
    assert world[0].patch(url+'/enabled',json={'enabled':True,'expected_toggle_version':1}).status_code==404
    assert world[0].post('/api/v1/documents/'+doc['id']+'/review',json={'draft_set_id':page['draft_set_id']}).status_code==404


def test_parent_is_read_only_and_historical_set_cannot_be_confirmed(world):
    doc,page,chunk=reviewed(world,text='退货规则。'*200);row=check(world,chunk)
    assert save(world,page['parents'][0],'父级不可编辑').json()['code']=='parent_read_only'
    # Switch the current pointer to simulate a completed replacement generation.
    with Session(world[2]) as session,session.begin():
        session.get(Document,UUID(doc['id'])).current_draft_set_id=uuid4()
    assert save(world,chunk,'历史不可改').json()['code']=='draft_set_changed'
    assert world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(row,True)).status_code==409
    assert world[0].get('/api/v1/documents/'+doc['id']+'/chunks?draft_set_id='+page['draft_set_id']).status_code==200


def test_missing_source_association_is_a_blocker_and_endpoint_change_stales_report(world):
    _, page, chunk = reviewed(world)
    row = check(world, chunk)
    world[4].embedding_model_base_url = 'https://different-provider.example/v1'
    url = '/api/v1/chunks/' + chunk['id']
    assert world[0].post(url + '/confirm', json=confirmation(row, True)).json()['code'] == 'check_stale'
    from app.modules.chunks.models import DraftSet
    with Session(world[2]) as session, session.begin():
        session.get(DraftSet, UUID(page['draft_set_id'])).source_file_id = uuid4()
    current = check(world, chunk)
    assert 'source_unavailable' in [i['code'] for i in current['check']['checks'] if i['severity'] == 'blocker']
    assert world[0].post(url + '/confirm', json=confirmation(current, True)).json()['code'] == 'review_blocked'


def test_invalid_unicode_unknown_fields_and_oversized_edit_do_not_change_head(world):
    _, _, chunk = reviewed(world)
    for content in ['x' * 200001, chr(0)]:
        assert save(world, chunk, content).status_code == 422
    import json
    invalid = json.dumps({'expected_revision_id':chunk['revision_id'],'expected_edit_version':1,'content':chr(0xD800)}, ensure_ascii=True)
    assert world[0].post('/api/v1/chunks/' + chunk['id'] + '/revisions', content=invalid, headers={'Content-Type':'application/json'}).status_code == 422
    response = world[0].post('/api/v1/chunks/' + chunk['id'] + '/revisions', json={
        'expected_revision_id': chunk['revision_id'], 'expected_edit_version': 1, 'content': 'valid', 'enabled': True})
    assert response.status_code == 422
    current = world[0].get('/api/v1/chunks/' + chunk['id']).json()
    assert current['revision_id'] == chunk['revision_id'] and current['edit_version'] == 1


def test_duplicate_normalization_is_exact_and_checks_survive_new_api_process(world):
    doc, page, chunk = reviewed(world, text='配送规则。' * 200)
    first = save(world, chunk, '  配送规则：同一结果内需人工核对。' + chr(13) + chr(10) + '第二行正文。  ').json()['chunk']
    second = save(world, page['items'][1], '配送规则：同一结果内需人工核对。' + chr(10) + '第二行正文。').json()
    assert 'duplicate_content' in [issue['code'] for issue in second['check']['checks']]
    checked = check(world, first)
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app(world[4])) as restarted:
        from support.accounts import login_admin
        login_admin(restarted)
        url = '/api/v1/chunks/' + chunk['id']
        assert restarted.get(url).json()['content'] == first['content']
        response = restarted.post(url + '/confirm', json=confirmation(checked, True))
        assert response.status_code == 200, response.text
        assert response.json()['chunk']['confirmed_revision_id'] == first['revision_id']
    with Session(world[2]) as session:
        saved = session.scalar(select(ChunkConfirmation).where(ChunkConfirmation.chunk_id == UUID(chunk['id'])))
        assert saved.check_id == UUID(checked['check']['id'])
        assert 'duplicate_content' in saved.accepted_warning_codes
