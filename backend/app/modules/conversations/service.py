from datetime import UTC, datetime
from uuid import UUID
from sqlalchemy import select, or_, and_
from app.modules.conversations.models import QASession, Message
from app.modules.chunks.locator_compat import project_message
from app.core.identity import SHARED_WORKSPACE_ID
from app.core.errors import ApiError


async def create_session(db, title):
    item = QASession(title=title, principal_id=db.info.get('principal_id'), memory_subject_id=db.info.get('principal_id'))
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


async def get_session(db, sid, lock=False):
    query = select(QASession).where(QASession.id == sid, QASession.workspace_id == SHARED_WORKSPACE_ID,
                                    QASession.deleted_at.is_(None))
    if 'principal_id' in db.info:
        query = query.where(QASession.principal_id == db.info['principal_id'])
    item = await db.scalar(query.with_for_update() if lock else query)
    if not item:
        raise ApiError(404, 'session_not_found', '对话不存在')
    return item


def page_cursor(stamp, identifier):
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.isoformat() + '|' + str(identifier)


def decode_cursor(cursor):
    try:
        stamp, identifier = cursor.rsplit('|', 1)
        stamp, identifier = datetime.fromisoformat(stamp), UUID(identifier)
        if stamp.tzinfo is None:
            raise ValueError()
        return stamp, identifier
    except (ValueError, TypeError):
        raise ApiError(422, 'invalid_cursor', '分页游标无效，请重新读取。') from None


async def sessions(db, limit, cursor, title=''):
    query = select(QASession).where(QASession.workspace_id == SHARED_WORKSPACE_ID, QASession.deleted_at.is_(None))
    if 'principal_id' in db.info:
        query = query.where(QASession.principal_id == db.info['principal_id'])
    if title:
        query = query.where(QASession.title.icontains(title, autoescape=True))
    if cursor:
        stamp, identifier = decode_cursor(cursor)
        query = query.where(or_(QASession.updated_at < stamp, and_(QASession.updated_at == stamp, QASession.id < identifier)))
    rows = (await db.scalars(query.order_by(QASession.updated_at.desc(), QASession.id.desc()).limit(limit + 1))).all()
    selected = rows[:limit]
    return {'items': selected, 'next_cursor': page_cursor(selected[-1].updated_at, selected[-1].id) if len(rows) > limit else None}


async def messages(db, sid, limit, cursor, order='asc'):
    await get_session(db, sid)
    query = select(Message).where(Message.session_id == sid)
    if cursor:
        stamp, identifier = decode_cursor(cursor)
        query = query.where(or_(Message.created_at < stamp, and_(Message.created_at == stamp, Message.id < identifier)) if order == 'desc'
            else or_(Message.created_at > stamp, and_(Message.created_at == stamp, Message.id > identifier)))
    ordering = (Message.created_at.desc(), Message.id.desc()) if order == 'desc' else (Message.created_at, Message.id)
    rows = (await db.scalars(query.order_by(*ordering).limit(limit + 1))).all()
    selected = rows[:limit]
    next_cursor = page_cursor(selected[-1].created_at, selected[-1].id) if len(rows) > limit else None
    # Keep keyset pagination on the bounded primary rows; companion attempts do not move its cursor.
    user_ids = {row.id if row.role == 'user' else row.user_message_id for row in selected}
    user_ids.discard(None)
    related = (await db.scalars(select(Message).where(Message.session_id == sid,
        or_(Message.id.in_(user_ids), Message.user_message_id.in_(user_ids)))
        .order_by(Message.created_at, Message.id))).all() if user_ids else []
    selected_ids = {row.id for row in selected}
    return {'items': [await project_message(db, row) for row in (reversed(selected) if order == 'desc' else selected)],
            'related_items': [await project_message(db, row) for row in related if row.id not in selected_ids],
            'next_cursor': next_cursor}


async def delete_session(db, sid):
    """Soft delete under the session gate; caller can compose the transaction."""
    item = await get_session(db, sid, lock=True)
    from app.modules.attachments.lifecycle import delete_session_attachments
    await delete_session_attachments(db, sid)
    from app.modules.memory.service import revoke_session_sources
    await revoke_session_sources(db, sid)
    from app.modules.skill_runtime.models import SkillTask, SkillInteraction
    from sqlalchemy import update
    current_tasks = select(SkillTask.id).where(SkillTask.session_id == sid)
    await db.execute(update(SkillInteraction).where(SkillInteraction.task_id.in_(current_tasks),
        SkillInteraction.status == 'pending').values(status='superseded'))
    await db.execute(update(SkillTask).where(SkillTask.session_id == sid).values(status='closed'))
    await db.execute(update(Message).where(Message.session_id == sid,
        Message.run_state.in_(('queued','running','stopping'))).values(run_state='cancelled',
        cancel_requested_at=datetime.now(UTC),lease_until=None,lease_epoch=Message.lease_epoch+1,
        error={'code':'session_deleted','message':'会话已删除，执行已停止。'}))
    item.deleted_at = item.updated_at = datetime.now(UTC)
    await db.commit()
