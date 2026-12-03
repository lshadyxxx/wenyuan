"""Knowledge-base operations and transaction ownership, independent of HTTP."""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_bases.contracts import ProcessingDefaults
from app.modules.knowledge_bases.models import KnowledgeBase
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.documents.lifecycle import deletion_scope, lock_kb, revoke_documents
from app.core.errors import ApiError
from app.modules.chunks.configuration import validated_config


async def create_knowledge_base(
    session: AsyncSession, *, name: str, description: str, processing_defaults: ProcessingDefaults,
) -> KnowledgeBase:
    validated_config(processing_defaults.chunk_overrides())
    existing = await session.scalar(
        select(KnowledgeBase.id).where(
            KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
            KnowledgeBase.name == name,
            KnowledgeBase.deleted_at.is_(None),
        )
    )
    if existing:
        raise ApiError(409, "knowledge_base_name_conflict", "已存在同名知识库")

    knowledge_base = KnowledgeBase(
        id=uuid4(),
        workspace_id=SHARED_WORKSPACE_ID,
        name=name,
        description=description,
        type="document",
        processing_defaults=processing_defaults.model_dump(exclude_unset=True),
        config_version=1,
    )
    session.add(knowledge_base)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        duplicate = await session.scalar(
            select(KnowledgeBase.id).where(
                KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
                KnowledgeBase.name == name,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        if duplicate:
            raise ApiError(409, "knowledge_base_name_conflict", "已存在同名知识库") from None
        raise
    await session.refresh(knowledge_base)
    return knowledge_base


async def list_knowledge_bases(
    session: AsyncSession,
) -> list[KnowledgeBase]:
    result = await session.scalars(
        select(KnowledgeBase)
        .where(
            KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
            KnowledgeBase.deleted_at.is_(None),
        )
        .order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.name.asc())
    )
    return list(result)


async def get_knowledge_base(
    knowledge_base_id: UUID,
    session: AsyncSession,
) -> KnowledgeBase:
    knowledge_base = await session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
            KnowledgeBase.deleted_at.is_(None),
        )
    )
    if knowledge_base is None:
        raise ApiError(404, "knowledge_base_not_found", "找不到该知识库")
    return knowledge_base


async def update_processing_defaults(
    session: AsyncSession, knowledge_base: KnowledgeBase, *,
    overrides: ProcessingDefaults, expected_config_version: int,
) -> KnowledgeBase:
    validated_config(overrides.chunk_overrides())
    sparse = overrides.model_dump(exclude_unset=True)
    # Compare-and-swap in SQL, not a vulnerable read/check/write sequence.
    result = await session.execute(
        update(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base.id,
            KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID,
            KnowledgeBase.deleted_at.is_(None),
            KnowledgeBase.config_version == expected_config_version,
        ).values(
            processing_defaults=sparse,
            config_version=KnowledgeBase.config_version + 1,
            updated_at=datetime.now(UTC),
        ).execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await session.rollback()
        raise ApiError(409, "processing_config_conflict", "配置已更新，请读取最新配置后重新保存；本地输入不会被覆盖")
    await session.commit()
    await session.refresh(knowledge_base)
    return knowledge_base


async def update_knowledge_base(
    knowledge_base_id: UUID, session: AsyncSession, *,
    name: str, description: str, expected_edit_version: int,
) -> KnowledgeBase:
    kb = await lock_kb(session, knowledge_base_id)
    if kb.edit_version != expected_edit_version:
        raise ApiError(409, 'knowledge_base_edit_conflict', '知识库信息已更新，请读取最新版本后重新保存；本地输入不会被覆盖')
    kb.name, kb.description = name, description
    kb.edit_version += 1
    kb.updated_at = datetime.now(UTC)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        duplicate = await session.scalar(select(KnowledgeBase.id).where(
            KnowledgeBase.workspace_id == SHARED_WORKSPACE_ID, KnowledgeBase.deleted_at.is_(None),
            KnowledgeBase.name == name, KnowledgeBase.id != knowledge_base_id))
        if duplicate:
            raise ApiError(409, 'knowledge_base_name_conflict', '已存在同名知识库') from None
        raise
    await session.refresh(kb)
    return kb


async def preview_deletion(knowledge_base_id: UUID, session: AsyncSession):
    kb = await lock_kb(session, knowledge_base_id)
    ids, token = await deletion_scope(session, kb)
    return dict(knowledge_base_id=kb.id, name=kb.name, document_count=len(ids), preview_token=token)


async def delete_knowledge_base(session, kb_id, expected_token):
    kb = await lock_kb(session, kb_id, include_deleted=True)
    if kb.deleted_at is None:
        ids, token = await deletion_scope(session, kb)
        if token != expected_token:
            raise ApiError(409, 'deletion_scope_changed', '知识库信息或文档范围已变化，请重新查看删除范围并确认')
        now = datetime.now(UTC)
        await revoke_documents(session, ids, now)
        kb.deleted_at, kb.updated_at = now, now
    await session.commit()
