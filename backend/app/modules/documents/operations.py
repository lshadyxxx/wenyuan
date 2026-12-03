"""Document and task reads share the mutation visibility policy."""
from sqlalchemy import func, select
from app.core.errors import ApiError
from app.modules.documents.models import Document, SourceFile
from app.modules.documents.queries import document_query
from app.modules.documents.service import serialize_document
from app.modules.tasks.models import ProcessingTask


async def documents(session, knowledge_base_id, limit, offset):
    query = document_query().where(Document.knowledge_base_id == knowledge_base_id)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.execute(query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset))).all()
    return dict(items=[await serialize_document(session, row) for row in rows], total=total, limit=limit, offset=offset)


async def tasks(session, knowledge_base_id, limit, offset):
    query = document_query()
    if knowledge_base_id:
        query = query.where(Document.knowledge_base_id == knowledge_base_id)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.execute(query.order_by(ProcessingTask.created_at.desc(), ProcessingTask.id).limit(limit).offset(offset))).all()
    return dict(items=[(await serialize_document(session, row)).task for row in rows], total=total, limit=limit, offset=offset)


async def task(session, task_id):
    row = (await session.execute(document_query().where(ProcessingTask.id == task_id))).one_or_none()
    if row is None:
        raise ApiError(404, "task_not_found", "找不到该处理任务")
    return (await serialize_document(session, row)).task


async def original(session, file_id, version=None):
    row = (await session.execute(document_query().where(SourceFile.id == file_id))).one_or_none()
    if row is None:
        raise ApiError(404, "source_file_not_found", "找不到该原文件")
    doc, source, _, _ = row
    if version is not None and version != doc.sha256:
        raise ApiError(409, "source_version_changed", "原文件版本与本轮引用不一致，请保留引用正文并联系管理员核对")
    return doc, source
