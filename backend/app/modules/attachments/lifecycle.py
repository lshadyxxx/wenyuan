"""Attachment visibility and cleanup share the durable task's lease fence."""
from datetime import UTC, datetime
from sqlalchemy import select, update, or_
from sqlalchemy.orm import Session
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.attachments.models import Attachment, AttachmentArtifact
from app.modules.conversations.models import QASession
from app.modules.tasks.models import ProcessingTask, TaskStep, TaskOutbox


def visible_attachment_ids():
    return select(Attachment.id).join(QASession, QASession.id == Attachment.session_id).where(Attachment.deleted_at.is_(None), Attachment.expires_at > datetime.now(UTC), QASession.deleted_at.is_(None), QASession.workspace_id == SHARED_WORKSPACE_ID)


async def delete_session_attachments(db, sid):
    """Caller owns the session lock and commit. Frozen messages are never changed."""
    now = datetime.now(UTC)
    ids = select(ProcessingTask.id).where(ProcessingTask.attachment_id.in_(select(Attachment.id).where(Attachment.session_id == sid)))
    steps = (await db.scalars(select(TaskStep).where(TaskStep.task_id.in_(ids)).order_by(TaskStep.id).with_for_update())).all()
    for step in steps:
        if step.status in {'pending', 'running', 'paused'}:
            step.status, step.owner, step.lease_until = 'cancelled', None, None
            step.lease_epoch += 1
    await db.execute(update(TaskOutbox).where(TaskOutbox.step_id.in_([s.id for s in steps]), TaskOutbox.published_at.is_(None)).values(cancelled_at=now))
    await db.execute(update(ProcessingTask).where(ProcessingTask.id.in_(ids)).values(status='cancelled', stage='attachment_deleted', updated_at=now))
    await db.execute(update(Attachment).where(Attachment.session_id == sid, Attachment.deleted_at.is_(None)).values(deleted_at=now, parse_status='deleted', updated_at=now))


def cleanup(engine, store, *, limit=100):
    """Retryable cleanup; keep immutable DB provenance and all frozen message text."""
    now, count = datetime.now(UTC), 0
    with Session(engine) as db:
        candidates = db.execute(select(Attachment.id, Attachment.session_id).join(QASession, QASession.id == Attachment.session_id).where(Attachment.cleaned_at.is_(None), or_(Attachment.expires_at <= now, Attachment.deleted_at.is_not(None), QASession.deleted_at.is_not(None))).limit(limit)).all()
    for aid, sid in candidates:
        with Session(engine) as db, db.begin():
            db.scalar(select(QASession).where(QASession.id == sid).with_for_update())
            steps = db.scalars(select(TaskStep).join(ProcessingTask, ProcessingTask.id == TaskStep.task_id).where(ProcessingTask.attachment_id == aid).order_by(TaskStep.id).with_for_update()).all()
            item = db.scalar(select(Attachment).where(Attachment.id == aid, Attachment.cleaned_at.is_(None)).with_for_update())
            if item is None:
                continue
            for step in steps:
                if step.status in {'pending', 'running', 'paused'}:
                    step.status, step.owner, step.lease_until = 'cancelled', None, None
                    step.lease_epoch += 1
            db.execute(update(TaskOutbox).where(TaskOutbox.step_id.in_([s.id for s in steps]), TaskOutbox.published_at.is_(None)).values(cancelled_at=now))
            db.execute(update(ProcessingTask).where(ProcessingTask.attachment_id == aid).values(status='cancelled', stage='attachment_expired', updated_at=now))
            item.parse_status = 'deleted' if item.deleted_at else 'expired'
            keys = [item.object_key, *db.scalars(select(AttachmentArtifact.object_key).where(AttachmentArtifact.attachment_id == aid)).all()]
            # A storage failure rolls back cleaned_at, so the next pass retries every key.
            for key in keys:
                store.remove(key)
            item.cleaned_at, item.updated_at = now, now
            count += 1
    return count
