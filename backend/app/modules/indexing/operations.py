from sqlalchemy import select
from app.modules.chunks.models import Chunk
from app.modules.indexing.models import ChunkIndex
from app.modules.tasks.models import TaskStep
from app.modules.chunks.review_service import chunk_gate, document_gate, editable
from app.modules.indexing.views import IndexStatus, DocumentIndexStatus
from app.modules.indexing.policy import fingerprint, ERRORS
from app.modules.indexing.service import eligible_records
from app.core.errors import ApiError


async def status_for(session,doc,chunk,settings):
    item=await session.scalar(select(ChunkIndex).where(ChunkIndex.chunk_id==chunk.id).order_by(ChunkIndex.created_at.desc(),ChunkIndex.id.desc()).limit(1))
    eligible=bool(await session.run_sync(lambda sync:eligible_records(sync,[chunk.active_index_id],[doc.knowledge_base_id],settings))) if chunk.active_index_id else False
    status='unconfirmed' if not chunk.confirmed_revision_id else 'awaiting_configuration'
    if item:
        status=item.status
        if item.config_fingerprint!=fingerprint(settings):status='configuration_changed'
        if item.revision_id!=chunk.confirmed_revision_id:status='superseded'
    return IndexStatus(chunk_id=chunk.id,index_id=item.id if item else None,revision_id=item.revision_id if item else None,
        active_revision_id=chunk.active_revision_id,status=status,phase=item.phase if item else None,
        retry_count=item.retry_count if item else 0,token_count=item.token_count if item else None,
        error_code=item.error_code if item else None,error_message=ERRORS.get(item.error_code) if item else None,
        enabled=chunk.enabled,searchable=eligible,updated_at=item.updated_at if item else None,
        can_retry=bool(item and status=='failed' and settings.indexing_enabled and item.revision_id==chunk.confirmed_revision_id
            and doc.current_draft_set_id==chunk.draft_set_id))



async def retry_index(chunk_id,payload,settings,session):
    doc,chunk=await chunk_gate(session,chunk_id);editable(doc,chunk)

    current=await status_for(session,doc,chunk,settings)
    if not current.can_retry or current.index_id!=payload.index_id:
        raise ApiError(409,'index_retry_stale','索引状态或配置已变化，请刷新；配置改变时需要重新检查并确认')
    item=await session.get(ChunkIndex,payload.index_id)
    step=await session.get(TaskStep,item.step_id)
    from app.modules.ingestion.service import schedule
    await session.run_sync(lambda sync:schedule(sync,step))
    item.status,item.error_code,item.retry_count='queued',None,0
    await session.commit()
    return await status_for(session,doc,chunk,settings)



async def document_index(document_id,settings,session):
    doc=await document_gate(session,document_id)
    rows=(await session.execute(select(Chunk,ChunkIndex).outerjoin(ChunkIndex,(ChunkIndex.chunk_id==Chunk.id)&
        (ChunkIndex.revision_id==Chunk.confirmed_revision_id)).where(Chunk.document_id==doc.id,
        Chunk.draft_set_id==doc.current_draft_set_id,Chunk.kind=='child'))).all()
    # Multiple confirmations of one revision must not multiply counts.
    latest={}
    for chunk,item in rows:
        if chunk.id not in latest or (item and (not latest[chunk.id][1] or item.created_at>latest[chunk.id][1].created_at)):latest[chunk.id]=(chunk,item)
    total=len(latest);confirmed=sum(bool(c.confirmed_revision_id) for c,i in latest.values())
    pending_review=sum(c.confirmed_revision_id!=c.draft_revision_id or c.confirmed_revision_id is None for c,i in latest.values())
    ready=sum(bool(i and i.status=='ready' and i.config_fingerprint==fingerprint(settings)) for c,i in latest.values())
    failed=sum(bool(i and i.status=='failed') for c,i in latest.values())
    ids=[c.active_index_id for c,i in latest.values() if c.active_index_id]
    searchable=len(await session.run_sync(lambda sync:eligible_records(sync,ids,[doc.knowledge_base_id],settings)))
    return DocumentIndexStatus(document_id=doc.id,total=total,confirmed=confirmed,pending_review=pending_review,ready=ready,searchable=searchable,
        failed=failed,pending=confirmed-ready-failed,status='ready' if total and ready==total else 'partial' if ready else 'failed' if failed else 'pending')
