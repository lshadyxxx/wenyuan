"""Document-scoped reads shared by parsing and HTTP entry points."""
from sqlalchemy import select

from app.modules.documents.models import Document, SourceFile, UploadBatch
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask
from app.core.identity import SHARED_WORKSPACE_ID
from app.core.errors import ApiError


def document_query():
    return (select(Document, SourceFile, ProcessingTask, UploadBatch)
            .join(SourceFile, SourceFile.document_id == Document.id)
            .join(ProcessingTask, ProcessingTask.document_id == Document.id)
            .join(UploadBatch, UploadBatch.id == Document.batch_id)
            .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
            .where(Document.deleted_at.is_(None), Document.workspace_id == SHARED_WORKSPACE_ID,
                   KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID, KnowledgeBase.deleted_at.is_(None)))


async def document_row(session,document_id):
    row = (await session.execute(document_query().where(Document.id == document_id))).one_or_none()
    if row is None:
        raise ApiError(404,'document_not_found','找不到该文档')
    return row
