from datetime import UTC, datetime, timedelta
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.modules.indexing.models import ChunkIndex
from app.modules.tasks.models import TaskOutbox
from app.modules.indexing.policy import sha, IndexFailure
from app.modules.indexing.runner import IndexRunner
from app.modules.tasks.durable import claim_step
from support.review import world, reviewed, check, confirmation


class Embedding:
    def __init__(self):self.calls=0;self.fail=False
    def embed(self,text):
        self.calls+=1
        if self.fail:raise IndexFailure('embedding_unavailable',True)
        return [1.0]+[0.0]*1023


class Store:
    def __init__(self):self.rows={};self.writes=0;self.fail=False;self.after_write=None
    def ensure(self):pass
    def write(self,row):
        self.writes+=1;self.rows[row['id']]=row
        if self.after_write:self.after_write()
    def verify(self,row):
        if self.fail:raise IndexFailure('index_verification_failed',True)
        assert self.rows[row['id']]==row


def configured(world,tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers, processors
    t=Tokenizer(models.WordLevel({'[UNK]':0,'[CLS]':1,'[SEP]':2},unk_token='[UNK]'))
    t.pre_tokenizer=pre_tokenizers.Whitespace()
    t.post_processor=processors.TemplateProcessing(single='[CLS] $A [SEP]',special_tokens=[('[CLS]',1),('[SEP]',2)])
    path=tmp_path/'tokenizer.json';t.save(str(path))
    s=world[4];s.indexing_enabled=True;s.milvus_uri='http://milvus.test:19530'
    s.embedding_tokenizer_model='model.test';s.embedding_model_name='model.test';s.embedding_model_base_url='https://model.test/v1';s.embedding_model_api_key='fake-key'
    s.embedding_tokenizer_path=str(path);s.embedding_tokenizer_sha256=sha(path.read_bytes());s.embedding_model_max_tokens=8192
    return s


def confirmed(world,tmp_path,text=None):
    doc,_,chunk=reviewed(world,**({'text':text}if text else {}));configured(world,tmp_path)
    result=world[0].post('/api/v1/chunks/'+chunk['id']+'/confirm',json=confirmation(check(world,chunk),True))
    assert result.status_code==200,result.text
    with Session(world[2])as session:item=session.scalar(select(ChunkIndex));sid=item.step_id
    return doc,chunk,sid


def run(world,sid,embedding,store):
    with Session(world[2])as session,session.begin():
        session.execute(update(TaskOutbox).where(TaskOutbox.step_id==sid).values(published_at=datetime.now(UTC),available_at=datetime.now(UTC)-timedelta(seconds=1)))
    epoch=claim_step(world[2],sid,'index-test',60);assert epoch is not None
    IndexRunner(world[2],world[4],embedding,store).run(sid,'index-test',epoch)
    return epoch


def state(world,chunk):return world[0].get('/api/v1/chunks/'+chunk['id']+'/indexing').json()
