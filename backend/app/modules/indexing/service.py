"""Transactional indexing handoff and business eligibility. Never trusts a vector hit alone."""
from datetime import UTC, datetime
from uuid import uuid4, UUID
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkCheck, ChunkConfirmation, ChunkRevision, DraftSet
from app.modules.indexing.models import ChunkIndex
from app.processing.normalization.source import valid_source_location
from app.modules.documents.models import Document, SourceFile, UploadBatch
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStep
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.ingestion.models import ProcessingGeneration
from app.modules.documents.lifecycle import visible_document_ids
from app.modules.indexing.policy import fingerprint, input_tokens, sha, IndexFailure

def enqueue(session, confirmation, settings):
    if not settings.indexing_enabled:return None
    existing=session.scalar(select(ChunkIndex).where(ChunkIndex.confirmation_id==confirmation.id))
    if existing:return existing
    chunk=session.get(Chunk,confirmation.chunk_id)
    revision=session.get(ChunkRevision,confirmation.revision_id)
    count=input_tokens(revision.content,settings)
    task=session.scalar(select(ProcessingTask).where(ProcessingTask.document_id==chunk.document_id))
    step=TaskStep(id=uuid4(),task_id=task.id,kind='index:'+str(confirmation.id),status='pending')
    session.add(step);session.flush()
    item=ChunkIndex(id=uuid4(),chunk_id=chunk.id,revision_id=revision.id,confirmation_id=confirmation.id,
        step_id=step.id,config_fingerprint=fingerprint(settings),input_hash=sha(revision.content.encode()),token_count=count)
    session.add(item)
    session.add(TaskOutbox(id=uuid4(),step_id=step.id,dispatch_no=0))
    session.flush()
    return item

def backfill(engine,settings):
    if not settings.indexing_enabled:return 0
    from app.modules.chunks.review import RULES_VERSION, check_report
    from app.modules.chunks.review_service import with_parse_evidence
    count=0
    with Session(engine)as session:
        ids=session.scalars(select(ChunkConfirmation.id).join(Chunk,Chunk.id==ChunkConfirmation.chunk_id).where(
            Chunk.document_id.in_(visible_document_ids()),Chunk.confirmed_revision_id==ChunkConfirmation.revision_id,
            Chunk.confirmation_version==ChunkConfirmation.version,
            ~select(ChunkIndex.id).where(ChunkIndex.confirmation_id==ChunkConfirmation.id).exists()).limit(100)).all()
    for cid in ids:
        with Session(engine)as session,session.begin():
            conf=session.get(ChunkConfirmation,cid);chunk=session.get(Chunk,conf.chunk_id)
            doc=session.get(Document,chunk.document_id)
            kb=session.scalar(select(KnowledgeBase).where(KnowledgeBase.id==doc.knowledge_base_id,
                KnowledgeBase.deleted_at.is_(None)).with_for_update())
            if not kb:continue
            session.refresh(doc);session.refresh(chunk)
            if doc.deleted_at or chunk.draft_set_id!=doc.current_draft_set_id or chunk.confirmation_version!=conf.version:continue
            check=session.get(ChunkCheck,conf.check_id);rev=session.get(ChunkRevision,conf.revision_id)
            # Reconfirm when deployment/review policy changed. No silent approval under new limits.
            if check.rules_version!=RULES_VERSION or check.body_hash!=sha(rev.content.encode()):continue
            if check.report.get('index_config_fingerprint')!=fingerprint(settings):continue
            drafts=session.get(DraftSet,chunk.draft_set_id)
            source=session.scalar(select(SourceFile).where(SourceFile.id==drafts.source_file_id,SourceFile.document_id==doc.id))
            generation=session.get(ProcessingGeneration,drafts.generation_id) if drafts.generation_id else None
            config=generation.config_snapshot if generation else session.get(UploadBatch,doc.batch_id).config_snapshot['chunking']
            siblings=session.execute(select(Chunk.id,Chunk.seq,ChunkRevision.content).join(ChunkRevision,ChunkRevision.id==Chunk.draft_revision_id)
                .where(Chunk.draft_set_id==drafts.id,Chunk.kind=='child',Chunk.id!=chunk.id).order_by(Chunk.seq)).all()
            report=check_report(content=rev.content,source_locations=[loc for loc in rev.source_locations if valid_source_location(loc, doc.page_count)],source_warnings=rev.warnings,source_available=source is not None,
                source_file_id=str(drafts.source_file_id),target_codepoints=config['child_size']if config['parent_child_enabled']else config['chunk_size'],
                review_version=1,sibling_bodies=[(str(c),seq,body)for c,seq,body in siblings],settings=settings)
            report=with_parse_evidence(report,generation)
            if report!=check.report or report['blocker_count']:continue
            required=sorted(i['code']for i in report['checks']if i['severity']=='warning')
            if sorted(conf.accepted_warning_codes)!=required:continue
            try:enqueue(session,conf,settings);count+=1
            except IndexFailure:continue
    return count

def eligible_records(session, record_ids, knowledge_base_ids, settings):
    """Bounded PG post-filter for future retrieval. Old active stays usable during reindex."""
    ids=[]
    for value in list(record_ids)[:1000]:
        try:ids.append(UUID(str(value)))
        except (ValueError,TypeError):pass
    return session.scalars(eligible_index_query(settings).where(
        ChunkIndex.id.in_(ids), KnowledgeBase.id.in_(knowledge_base_ids))).all()


def eligible_index_query(settings):
    """Shared eligibility for retrieval and workspace totals; no candidate limit."""
    return select(ChunkIndex).join(Chunk, Chunk.active_index_id == ChunkIndex.id).join(
        Document, Document.id == Chunk.document_id).join(
        KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id).where(
        ChunkIndex.status == 'ready', ChunkIndex.verified_at.is_not(None),
        Chunk.active_revision_id == ChunkIndex.revision_id, Chunk.enabled.is_(True), Chunk.kind == 'child',
        ChunkIndex.config_fingerprint == fingerprint(settings), Document.id.in_(visible_document_ids()),
        KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID)


def projection_states(session,chunks,settings):
    ids=[c.id for c in chunks]
    indexes=session.scalars(select(ChunkIndex).where(ChunkIndex.chunk_id.in_(ids)).order_by(ChunkIndex.created_at.desc(),ChunkIndex.id.desc())).all() if ids else []
    latest={}
    for item in indexes:latest.setdefault(item.chunk_id,item)
    result={}
    for c in chunks:
        item=latest.get(c.id)
        state='awaiting_configuration' if c.confirmed_revision_id else 'unconfirmed'
        if item:
            state=item.status
            if item.config_fingerprint!=fingerprint(settings):state='configuration_changed'
            if item.revision_id!=c.confirmed_revision_id:state='superseded'
        result[c.id]=state
    return result
