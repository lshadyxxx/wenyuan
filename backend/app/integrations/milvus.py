"""One shared collection; PostgreSQL remains the business eligibility authority."""
import json
import os

# PyMilvus calls load_dotenv() on import. Settings alone owns the root .env;
# disable implicit SDK loading while retaining pydantic-settings' explicit dotenv_values read.
os.environ['PYTHON_DOTENV_DISABLED'] = '1'
from app.core.indexing import DIMENSION, IndexFailure

FIELDS=('id','workspace_id','knowledge_base_id','document_id','chunk_id','revision_id','config_fingerprint','input_hash','text','dense','sparse')
class VectorStore:
    def __init__(self,settings):
        from pymilvus import MilvusClient
        self.client=MilvusClient(uri=settings.milvus_uri,token=settings.milvus_token,
            timeout=settings.index_request_timeout_seconds)
        self.name=settings.milvus_collection
        self.timeout=settings.index_request_timeout_seconds
    def ensure(self, read_only=False):
        from pymilvus import DataType, Function, FunctionType, MilvusClient
        try:
            if not self.client.has_collection(self.name):
                if read_only:return False
                schema=MilvusClient.create_schema(auto_id=False,enable_dynamic_field=False)
                for field in FIELDS[:6]:
                    schema.add_field(field,DataType.VARCHAR,max_length=36,is_primary=field=='id')
                for field in ('config_fingerprint','input_hash'):
                    schema.add_field(field,DataType.VARCHAR,max_length=64)
                schema.add_field('text',DataType.VARCHAR,max_length=65535,enable_analyzer=True,
                    analyzer_params={'tokenizer':'icu','filter':['lowercase']},enable_match=True)
                schema.add_field('dense',DataType.FLOAT_VECTOR,dim=DIMENSION)
                schema.add_field('sparse',DataType.SPARSE_FLOAT_VECTOR)
                schema.add_function(Function(name='text_bm25',input_field_names=['text'],output_field_names=['sparse'],function_type=FunctionType.BM25))
                indexes=self.client.prepare_index_params()
                indexes.add_index('dense',index_type='HNSW',metric_type='COSINE',params={'M':16,'efConstruction':200})
                indexes.add_index('sparse',index_type='SPARSE_INVERTED_INDEX',metric_type='BM25',params={'inverted_index_algo':'DAAT_MAXSCORE'})
                try:
                    self.client.create_collection(self.name,schema=schema,index_params=indexes,consistency_level='Strong')
                except Exception:
                    if not self.client.has_collection(self.name):raise
            info=self.client.describe_collection(self.name)
            fields={f['name']:f for f in info['fields']}
            if set(fields)!=set(FIELDS) or int(fields['dense'].get('params',{}).get('dim',0))!=DIMENSION or int(fields['text'].get('params',{}).get('max_length',0))!=65535:
                raise IndexFailure('milvus_schema_mismatch')
            for name in FIELDS[:8]:
                if int(fields[name]['type'])!=int(DataType.VARCHAR):raise IndexFailure('milvus_schema_mismatch')
            if not fields['id'].get('is_primary') or str(fields['text'].get('params',{}).get('enable_analyzer')).lower()!='true':
                raise IndexFailure('milvus_schema_mismatch')
            functions=info.get('functions',[])
            if not any(f.get('input_field_names')==['text'] and f.get('output_field_names')==['sparse'] for f in functions):
                raise IndexFailure('milvus_schema_mismatch')
            if int(fields['dense']['type'])!=int(DataType.FLOAT_VECTOR) or int(fields['sparse']['type'])!=int(DataType.SPARSE_FLOAT_VECTOR):
                raise IndexFailure('milvus_schema_mismatch')
            analyzer=fields['text'].get('params',{}).get('analyzer_params','{}')
            if isinstance(analyzer,str):analyzer=json.loads(analyzer)
            if analyzer!={'tokenizer':'icu','filter':['lowercase']}:raise IndexFailure('milvus_schema_mismatch')
            for field,metric in [('dense','COSINE'),('sparse','BM25')]:
                index=self.client.describe_index(self.name,field)
                if index.get('metric_type')!=metric:raise IndexFailure('milvus_schema_mismatch')
            if not read_only:self.client.load_collection(self.name)
            return True
        except IndexFailure:raise
        except Exception:raise IndexFailure('milvus_unavailable',True) from None
    def write(self,record):
        try:self.client.upsert(self.name,[record],timeout=self.timeout)
        except Exception:raise IndexFailure('milvus_unavailable',True) from None
    def verify(self,record):
        try:
            rows=self.client.get(self.name,[record['id']],output_fields=list(FIELDS[:-1]),consistency_level='Strong',timeout=self.timeout)
            if len(rows)!=1 or any(rows[0].get(k)!=v for k,v in record.items() if k!='dense'):
                raise IndexFailure('index_verification_failed',True)
            vector=rows[0].get('dense',[])
            if len(vector)!=DIMENSION or any(abs(a-b)>1e-5 for a,b in zip(vector,record['dense'])):
                raise IndexFailure('index_verification_failed',True)
            scope=' and '.join(k+' == '+json.dumps(record[k]) for k in ('id','workspace_id','knowledge_base_id'))
            for field,data,metric in [('dense',record['dense'],'COSINE'),('sparse',record['text'],'BM25')]:
                hits=self.client.search(self.name,[data],anns_field=field,filter=scope,limit=1,
                    search_params={'metric_type':metric},consistency_level='Strong',timeout=self.timeout)
                if not hits or not hits[0] or hits[0][0]['id']!=record['id']:
                    raise IndexFailure('index_verification_failed',True)
        except IndexFailure:raise
        except Exception:raise IndexFailure('milvus_unavailable',True) from None
    def close(self):self.client.close()
