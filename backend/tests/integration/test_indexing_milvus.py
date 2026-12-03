"""Opt-in real local Milvus, disposable named collection; never external embeddings."""
from support.paths import BACKEND_ROOT
import os,json
from uuid import uuid4
import pytest
from app.core.config import Settings
from app.integrations.milvus import VectorStore
from app.modules.indexing.policy import IndexFailure,sha

def test_real_shared_schema_dense_bm25_scope_and_idempotence():
    if os.environ.get('WENYUAN_TEST_MILVUS')!='1':pytest.skip('Opt-in local Milvus integration')
    s=Settings(_env_file=None,milvus_uri=os.environ.get('WENYUAN_TEST_MILVUS_URI','http://127.0.0.1:29530'),milvus_collection='qa06_'+uuid4().hex)
    v=VectorStore(s)
    try:
        v.ensure();v.ensure()
        row={key:str(uuid4())for key in ('id','workspace_id','knowledge_base_id','document_id','chunk_id','revision_id')}
        row.update(text='国际物流退货政策 shipping policy',config_fingerprint='f'*64,input_hash=sha(b'fixture'),dense=[1.0]+[0.0]*1023)
        v.write(row);v.write(row);v.verify(row)
        assert v.client.query(v.name,filter='id == '+json.dumps(row['id']),output_fields=['count(*)'],consistency_level='Strong')[0]['count(*)']==1
        for field,query,metric in [('dense',row['dense'],'COSINE'),('sparse','退货政策','BM25')]:
            hits=v.client.search(v.name,[query],anns_field=field,filter='knowledge_base_id == '+json.dumps(str(uuid4())),limit=5,search_params={'metric_type':metric},consistency_level='Strong')
            assert not hits[0]
        bad={**row,'text':'被意外修改的正文'}
        with pytest.raises(IndexFailure,match='index_verification_failed'):v.verify(bad)
    finally:
        if v.client.has_collection(v.name):v.client.drop_collection(v.name)
        v.close()


def test_sdk_import_does_not_load_cwd_dotenv_into_process(tmp_path):
    import subprocess,sys
    from pathlib import Path
    (tmp_path/'.env').write_text('INDEXING_ENABLED=true'+chr(10),encoding='utf-8')
    env=os.environ.copy();env.pop('INDEXING_ENABLED',None);env.pop('PYTHON_DOTENV_DISABLED',None)
    env['PYTHONPATH']=str(BACKEND_ROOT)
    code="import os; import app.integrations.milvus; import pymilvus; assert 'INDEXING_ENABLED' not in os.environ"
    result=subprocess.run([sys.executable,'-c',code],cwd=tmp_path,env=env,capture_output=True,text=True)
    assert result.returncode==0,result.stderr


def test_qa_both_routes_filter_complete_shared_scope_and_config():
    if os.environ.get('WENYUAN_TEST_MILVUS') != '1':
        pytest.skip('Opt-in local Milvus integration')
    from app.core.identity import SHARED_WORKSPACE_ID
    from app.modules.indexing.policy import fingerprint
    from app.modules.qa.retrieval import search
    s = Settings(_env_file=None, milvus_uri=os.environ.get('WENYUAN_TEST_MILVUS_URI', 'http://127.0.0.1:29530'), milvus_collection='qa08_' + uuid4().hex)
    store = VectorStore(s)
    kb_a, kb_b, excluded = [str(uuid4()) for _ in range(3)]
    def row(kb, **changes):
        item = {key: str(uuid4()) for key in ('id', 'document_id', 'chunk_id', 'revision_id')}
        item.update(workspace_id=str(SHARED_WORKSPACE_ID), knowledge_base_id=kb, text='退货规则 return policy 七天',
                    input_hash=sha(b'fixture'), config_fingerprint=fingerprint(s), dense=[1.0] + [0.0] * 1023)
        return {**item, **changes}
    rows = [row(kb_a), row(kb_b), row(excluded), row(kb_a, workspace_id=str(uuid4())), row(kb_b, config_fingerprint='x' * 64)]
    try:
        store.ensure()
        for item in rows:
            store.write(item)
        routes = search(s, '退货规则 return policy', rows[0]['dense'], [kb_a, kb_b], 300)
        for hits in routes:
            assert {hit['id'] for hit in hits} == {rows[0]['id'], rows[1]['id']}
            assert {hit['entity']['knowledge_base_id'] for hit in hits} == {kb_a, kb_b}
        assert search(s, '退货规则 return policy', rows[0]['dense'], [str(uuid4())], 150) == [[], []]
    finally:
        if store.client.has_collection(store.name):
            store.client.drop_collection(store.name)
        store.close()
