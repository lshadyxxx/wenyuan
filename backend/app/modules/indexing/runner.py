"""Bounded resumable index execution. Network calls happen outside database locks."""
from contextlib import contextmanager
from datetime import UTC, datetime
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkCheck, ChunkConfirmation, ChunkRevision
from app.modules.indexing.models import ChunkIndex
from app.modules.documents.models import Document
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask, TaskStep
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.indexing.policy import fingerprint, input_tokens, sha, IndexFailure
from app.integrations.models.embedding import validate_vector
from app.modules.tasks.durable import _utc
from app.modules.tasks import progress

class StaleLease(Exception):pass

class IndexRunner:
    def __init__(self,engine,settings,embedding,store):
        self.engine,self.settings,self.embedding,self.store=engine,settings,embedding,store
    @contextmanager
    def locked(self,step_id,owner,epoch):
        with Session(self.engine)as session,session.begin():
            kb_id=session.scalar(select(Document.knowledge_base_id).join(ProcessingTask,ProcessingTask.document_id==Document.id)
                .join(TaskStep,TaskStep.task_id==ProcessingTask.id).where(TaskStep.id==step_id))
            kb=session.scalar(select(KnowledgeBase).where(KnowledgeBase.id==kb_id,
                KnowledgeBase.workspace_id==SHARED_WORKSPACE_ID,KnowledgeBase.deleted_at.is_(None)).with_for_update())
            step=session.scalar(select(TaskStep).where(TaskStep.id==step_id).with_for_update())
            if not kb or not step or step.status!='running' or step.owner!=owner or step.lease_epoch!=epoch or not step.lease_until or _utc(step.lease_until)<=datetime.now(UTC):
                raise StaleLease()
            item=session.scalar(select(ChunkIndex).where(ChunkIndex.step_id==step.id).with_for_update())
            task=session.get(ProcessingTask,step.task_id)
            doc=session.scalar(select(Document).where(Document.id==task.document_id).with_for_update())
            chunk=session.scalar(select(Chunk).where(Chunk.id==item.chunk_id).with_for_update())
            conf=session.get(ChunkConfirmation,item.confirmation_id)
            rev=session.get(ChunkRevision,item.revision_id)
            if doc.deleted_at or doc.workspace_id!=SHARED_WORKSPACE_ID:raise StaleLease()
            yield session,step,item,doc,chunk,conf,rev
    def valid(self,item,doc,chunk,conf,rev):
        if not self.settings.indexing_enabled or item.config_fingerprint!=fingerprint(self.settings):raise IndexFailure('index_configuration')
        if (chunk.confirmed_revision_id!=item.revision_id or chunk.confirmation_version!=conf.version or
            chunk.draft_set_id!=doc.current_draft_set_id):raise IndexFailure('index_target_changed')
        if sha(rev.content.encode())!=item.input_hash:raise IndexFailure('index_target_changed')
        input_tokens(rev.content,self.settings)
    def run(self,step_id,owner,epoch):
        try:
            with self.locked(step_id,owner,epoch)as(session,step,item,doc,chunk,conf,rev):
                self.valid(item,doc,chunk,conf,rev)
                item.status,item.error_code,item.updated_at='running',None,datetime.now(UTC)
                record=dict(id=str(item.id),workspace_id=str(doc.workspace_id),knowledge_base_id=str(doc.knowledge_base_id),
                    document_id=str(doc.id),chunk_id=str(chunk.id),revision_id=str(rev.id),
                    config_fingerprint=item.config_fingerprint,input_hash=item.input_hash,text=rev.content)
                vector=item.vector
                progress.begin(session,step,'embedding')
            if vector is None:
                vector=self.embedding.embed(record['text']);validate_vector(vector)
                with self.locked(step_id,owner,epoch)as(session,step,item,doc,chunk,conf,rev):
                    self.valid(item,doc,chunk,conf,rev)
                    item.vector,item.phase=vector,'embedded'
                    progress.end(session,step,'embedding',{'embedding_tokens':item.token_count})
            else:
                with self.locked(step_id,owner,epoch)as(session,step,*_) :progress.end(session,step,'embedding',{})
            record['dense']=vector
            # Upsert uses a durable per-confirmation ID; replay never creates duplicate records.
            with self.locked(step_id,owner,epoch)as(session,step,item,doc,chunk,conf,rev):
                self.valid(item,doc,chunk,conf,rev);progress.begin(session,step,'index_write')
            self.store.ensure();self.store.write(record)
            with self.locked(step_id,owner,epoch)as(session,step,item,doc,chunk,conf,rev):
                self.valid(item,doc,chunk,conf,rev);item.phase='written'
                progress.end(session,step,'index_write',{});progress.begin(session,step,'index_verify')
            self.store.verify(record)
            with self.locked(step_id,owner,epoch)as(session,step,item,doc,chunk,conf,rev):
                self.valid(item,doc,chunk,conf,rev)
                progress.end(session,step,'index_verify',{});progress.begin(session,step,'activate')
                now=datetime.now(UTC)
                item.status,item.phase,item.error_code,item.verified_at,item.updated_at='ready','verified',None,now,now
                chunk.active_revision_id,chunk.active_index_id=item.revision_id,item.id
                # enabled is independent. Indexing a disabled chunk never enables it.
                step.status,step.owner,step.lease_until='completed',None,None
                progress.end(session,step,'activate',{});progress.end(session,step,'execution',{})
        except StaleLease:return
        except IndexFailure as error:self.fail(step_id,owner,epoch,error)
        except Exception:self.fail(step_id,owner,epoch,IndexFailure('index_step_unavailable',True))
    def fail(self,step_id,owner,epoch,error):
        from app.modules.ingestion.service import schedule
        try:
            with self.locked(step_id,owner,epoch)as(session,step,item,*_):
                item.error_code,item.updated_at=error.code,datetime.now(UTC)
                progress.failure(session,step,error.code)
                if error.code=='index_target_changed':
                    item.status,step.status,step.owner,step.lease_until='cancelled','cancelled',None,None
                elif error.retryable and item.retry_count<3:
                    item.retry_count+=1;item.status='retry_wait'
                    schedule(session,step,[5,15,45][item.retry_count-1])
                    progress.sync_terminal(session,step,None)
                else:
                    item.status,step.status,step.owner,step.lease_until='failed','paused',None,None
        except StaleLease:return
