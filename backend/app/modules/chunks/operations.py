from sqlalchemy import select
from app.modules.chunks.models import Chunk, ChunkRevision
from app.modules.chunks.contracts import ConfirmResponse, ReviewResponse
from app.modules.chunks.review_service import chunk_gate, document_gate, editable, expected_head, inspect_chunk, save_revision, confirm_revision, project_chunk, review_context
from app.core.errors import ApiError
from app.modules.chunks.contracts import ReviewPage, BatchConfirmResult, BatchConfirmResponse


async def get_chunk(chunk_id, settings, session):
    doc, chunk = await chunk_gate(session, chunk_id)
    revision = await session.get(ChunkRevision, chunk.draft_revision_id)
    return await project_chunk(session,doc,chunk,revision,settings)



async def edit_chunk(chunk_id,payload,settings,session):
    doc, chunk = await chunk_gate(session, chunk_id)
    result = await save_revision(session, doc, chunk, payload, settings)
    await session.commit()
    return result



async def check_chunk(chunk_id,payload,settings,session):
    doc, chunk = await chunk_gate(session, chunk_id)
    editable(doc, chunk)
    expected_head(chunk, payload.revision_id, payload.expected_edit_version)
    result = await inspect_chunk(session, doc, chunk, settings)
    await session.commit()
    return result



async def confirm_chunk(chunk_id,payload,settings,session):
    doc, chunk = await chunk_gate(session, chunk_id)
    result = await confirm_revision(session, doc, chunk, payload, settings)
    await session.commit()
    return result



async def toggle_chunk(chunk_id,payload,settings,session):
    doc, chunk = await chunk_gate(session, chunk_id)
    editable(doc, chunk)
    if chunk.toggle_version != payload.expected_toggle_version:
        raise ApiError(409, 'toggle_version_conflict', '分块启停状态已变化，请刷新后重新选择')
    if chunk.enabled != payload.enabled:
        chunk.enabled = payload.enabled
        chunk.toggle_version += 1
    revision = await session.get(ChunkRevision, chunk.draft_revision_id)
    await session.flush()
    result = await project_chunk(session,doc,chunk,revision,settings)
    await session.commit()
    return result



async def review_document(document_id,payload,settings,session,limit,offset):
    doc = await document_gate(session, document_id)
    if doc.current_draft_set_id != payload.draft_set_id:
        raise ApiError(409, 'draft_set_changed', '当前草稿集合已变化，请刷新后重新检查')
    query = select(Chunk).where(Chunk.document_id == doc.id, Chunk.draft_set_id == payload.draft_set_id, Chunk.kind == 'child')
    if payload.chunk_ids is not None:
        query = query.where(Chunk.id.in_(payload.chunk_ids))
    all_chunks = (await session.scalars(query.order_by(Chunk.seq))).all()
    if payload.chunk_ids and len(all_chunks) != len(set(payload.chunk_ids)):
        raise ApiError(422, 'invalid_review_scope', '所选分块不属于当前文档草稿')
    context = await review_context(session, doc, payload.draft_set_id)
    items = [await inspect_chunk(session, doc, chunk, settings, context) for chunk in all_chunks[offset:offset+limit]]
    await session.commit()
    return ReviewPage(document_id=doc.id, draft_set_id=payload.draft_set_id,total=len(all_chunks),offset=offset,limit=limit,items=items)



async def confirm_document(document_id,payload,settings,session):
    doc = await document_gate(session, document_id)
    if doc.current_draft_set_id != payload.draft_set_id:
        raise ApiError(409, 'draft_set_changed', '当前草稿集合已变化，请刷新确认范围')
    chunks = {c.id:c for c in (await session.scalars(select(Chunk).where(Chunk.document_id == doc.id,
        Chunk.draft_set_id == payload.draft_set_id, Chunk.kind == 'child', Chunk.id.in_([i.chunk_id for i in payload.items]))
        .order_by(Chunk.id).with_for_update())).all()}
    context = await review_context(session, doc, payload.draft_set_id)
    results = []
    for item in payload.items:
        try:
            if item.chunk_id not in chunks:
                raise ApiError(422, 'invalid_review_scope', '分块不属于本次文档草稿范围')
            result = await confirm_revision(session, doc, chunks[item.chunk_id], item, settings, context)
            results.append(BatchConfirmResult(chunk_id=item.chunk_id,revision_id=item.revision_id,status='confirmed',
                message='已确认；索引状态以持久化索引任务为准',confirmation=result))
        except ApiError as error:
            results.append(BatchConfirmResult(chunk_id=item.chunk_id,revision_id=item.revision_id,status='rejected',
                code=error.code,message=error.message))
    await session.commit()
    return BatchConfirmResponse(document_id=doc.id,draft_set_id=payload.draft_set_id,results=results)
