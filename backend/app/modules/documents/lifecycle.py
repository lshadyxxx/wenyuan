"""Resource visibility and local execution revocation. Object bytes are retained."""
import hashlib
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.modules.chunks.models import Chunk
from app.modules.indexing.models import ChunkIndex
from app.modules.documents.models import Document
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.ingestion.models import ProcessingGeneration
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStage, TaskStep
from app.core.identity import SHARED_WORKSPACE_ID
from app.core.errors import ApiError


def visible_document_ids():
    # Used by workers as well as API reads; a queued broker message grants no authority.
    return select(Document.id).join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id).where(
        Document.workspace_id == SHARED_WORKSPACE_ID, Document.deleted_at.is_(None),
        KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID, KnowledgeBase.deleted_at.is_(None))


async def lock_kb(session, kb_id, *, include_deleted=False):
    query = select(KnowledgeBase).where(KnowledgeBase.id == kb_id, KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID)
    if not include_deleted:
        query = query.where(KnowledgeBase.deleted_at.is_(None))
    kb = await session.scalar(query.with_for_update().execution_options(populate_existing=True))
    if kb is None:
        raise ApiError(404, 'knowledge_base_not_found', '找不到该知识库')
    return kb


async def deletion_scope(session, kb):
    ids = (await session.scalars(select(Document.id).where(
        Document.knowledge_base_id == kb.id, Document.workspace_id == SHARED_WORKSPACE_ID,
        Document.deleted_at.is_(None)).order_by(Document.id))).all()
    state = '|'.join([str(kb.id), str(kb.edit_version), str(kb.config_version), *(str(i) for i in ids)])
    return ids, hashlib.sha256(state.encode()).hexdigest()


async def revoke_documents(session, ids, now):
    if not ids:
        return
    task_ids = select(ProcessingTask.id).where(ProcessingTask.document_id.in_(ids))
    # Match worker order: step -> task -> document. API writers first lock the KB.
    steps = (await session.scalars(select(TaskStep).where(TaskStep.task_id.in_(task_ids))
        .order_by(TaskStep.id).with_for_update().execution_options(populate_existing=True))).all()
    for step in steps:
        if step.status in {'pending', 'running', 'paused'}:
            step.status, step.owner, step.lease_until = 'cancelled', None, None
            step.lease_epoch += 1
    await session.flush()
    # Cancellation is explicit; published_at remains evidence of actual broker delivery.
    await session.execute(update(TaskOutbox).where(
        TaskOutbox.step_id.in_(select(TaskStep.id).where(TaskStep.task_id.in_(task_ids))),
        TaskOutbox.published_at.is_(None), TaskOutbox.cancelled_at.is_(None)).values(cancelled_at=now))
    await session.execute(update(TaskStage).where(TaskStage.task_id.in_(task_ids),
        TaskStage.status.in_(['pending', 'running', 'waiting', 'paused'])).values(
        status='cancelled', reason_code='resource_deleted', finished_at=now, updated_at=now))
    await session.execute(update(ProcessingTask).where(ProcessingTask.id.in_(task_ids),
        ProcessingTask.status != 'awaiting_review').values(
        status='cancelled', stage='resource_deleted', error_code=None, error_message=None, updated_at=now))
    await session.execute(update(ChunkIndex).where(ChunkIndex.chunk_id.in_(select(Chunk.id).where(Chunk.document_id.in_(ids))),
        ChunkIndex.status.in_(['queued','running','retry_wait','failed'])).values(status='cancelled',error_code='index_target_changed',updated_at=now))
    await session.execute(update(Document).where(Document.id.in_(ids), Document.deleted_at.is_(None)).values(deleted_at=now))
    await session.execute(update(ProcessingGeneration).where(ProcessingGeneration.document_id.in_(ids),
        ProcessingGeneration.status.in_(['queued', 'running'])).values(
        status='cancelled', error_code='resource_deleted', completed_at=now))


async def delete_document(session, document_id):
    kb_id = await session.scalar(select(Document.knowledge_base_id).where(
        Document.id == document_id, Document.workspace_id == SHARED_WORKSPACE_ID))
    if kb_id is None:
        raise ApiError(404, 'document_not_found', '找不到该文档')
    kb = await lock_kb(session, kb_id, include_deleted=True)
    doc = await session.scalar(select(Document).where(Document.id == document_id).execution_options(populate_existing=True))
    if doc.deleted_at is None and kb.deleted_at is None:
        await revoke_documents(session, [doc.id], datetime.now(UTC))
    await session.commit()
