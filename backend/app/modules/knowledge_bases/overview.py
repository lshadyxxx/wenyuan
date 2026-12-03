"""Shared-workspace totals without loading document bodies or per-document requests."""
from sqlalchemy import func, or_, select

from app.modules.chunks.models import Chunk
from app.modules.documents.lifecycle import visible_document_ids
from app.modules.documents.models import Document
from app.modules.indexing.service import eligible_index_query


async def knowledge_overview(session, settings):
    documents = select(func.count()).select_from(visible_document_ids().subquery())
    searchable = select(func.count()).select_from(eligible_index_query(settings).subquery())
    pending = select(func.count()).select_from(Chunk).join(
        Document, Document.id == Chunk.document_id).where(
        Document.id.in_(visible_document_ids()),
        Chunk.draft_set_id == Document.current_draft_set_id,
        Chunk.kind == 'child',
        or_(Chunk.confirmed_revision_id.is_(None), Chunk.confirmed_revision_id != Chunk.draft_revision_id),
    )
    # One statement keeps the three totals on the same database snapshot.
    row = (await session.execute(select(
        documents.scalar_subquery().label('document_count'),
        searchable.scalar_subquery().label('searchable_chunk_count'),
        pending.scalar_subquery().label('pending_review_count'),
    ))).mappings().one()
    return dict(row)
