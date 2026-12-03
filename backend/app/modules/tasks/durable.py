"""Database-owned delivery and execution state; Celery is transport, never task authority."""
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import create_engine, or_, select, update
from sqlalchemy.orm import Session

from app.modules.documents.lifecycle import visible_document_ids
from app.modules.documents.models import Document, UploadBatch
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStep
from app.modules.tasks.delivery import TaskPublisher

logger = logging.getLogger(__name__)
TASK_NAME = "wenyuan.accept_source"


def visible_task_ids():
    from app.modules.attachments.lifecycle import visible_attachment_ids
    return select(ProcessingTask.id).where(or_(
        ProcessingTask.document_id.in_(visible_document_ids()),
        ProcessingTask.attachment_id.in_(visible_attachment_ids())))


def sync_url(url: str) -> str:
    return url.replace("sqlite+aiosqlite", "sqlite+pysqlite")


class Dispatcher:
    def __init__(self, settings, publisher: TaskPublisher):
        self.settings, self.publisher = settings, publisher
        self.engine = create_engine(sync_url(settings.database_url), pool_pre_ping=True)
        self.last_recovery = None

    def close(self):
        self.engine.dispose()

    def tick(self) -> int:
        now = datetime.now(UTC)
        if self.last_recovery is None or (now - self.last_recovery).total_seconds() >= self.settings.task_recovery_seconds:
            self.recover(now)
            self.last_recovery = now
        sent = 0
        for _ in range(10):
            with Session(self.engine) as session, session.begin():
                event = session.scalar(select(TaskOutbox).where(
                    TaskOutbox.published_at.is_(None), TaskOutbox.cancelled_at.is_(None), TaskOutbox.available_at <= datetime.now(UTC))
                    .order_by(TaskOutbox.available_at).limit(1).with_for_update(skip_locked=True))
                if event is None:
                    break
                event.attempts += 1
                try:
                    step = session.get(TaskStep, event.step_id)
                    visible = session.scalar(select(ProcessingTask.id).where(
                        ProcessingTask.id == step.task_id, ProcessingTask.id.in_(visible_task_ids()))) if step else None
                    if not visible or step.status not in {'pending', 'running'}:
                        event.cancelled_at, event.last_error_code = datetime.now(UTC), None
                        continue
                    name = 'wenyuan.parse_attachment' if step.kind.startswith('attachment:') else 'wenyuan.index_chunk' if step.kind.startswith('index:') else 'wenyuan.parse_document' if (step.kind == 'parse_document' or step.kind.startswith(('reprocess:', 'parse_attempt:'))) else TASK_NAME
                    self.publisher.publish(name, str(event.step_id), str(event.id))
                except Exception:
                    # Only an error code is persisted: broker URLs and passwords never enter API responses.
                    event.last_error_code = "broker_unavailable"
                    event.available_at = datetime.now(UTC) + timedelta(seconds=min(2 ** min(event.attempts, 5), 30))
                    break
                # Mark only AFTER publishing. Crash here deliberately results in duplicate delivery.
                event.published_at = datetime.now(UTC)
                event.last_error_code = None
                sent += 1
        return sent

    def recover(self, now=None) -> int:
        now = now or datetime.now(UTC)
        count = 0
        if self.settings.indexing_enabled:
            from app.modules.indexing.service import backfill
            count += backfill(self.engine, self.settings)
        with Session(self.engine) as session, session.begin():
            from app.core.parsing_errors import ParserError
            from app.processing.engines.registry import get_engine, parser_route
            from app.modules.ingestion.service import enqueue_parser
            legacy = session.execute(select(ProcessingTask.id, Document.knowledge_base_id).join(
                Document, Document.id == ProcessingTask.document_id).where(
                ProcessingTask.status == 'awaiting_parser', ProcessingTask.document_id.in_(visible_document_ids()))
                .order_by(Document.knowledge_base_id, ProcessingTask.id).limit(100)).all()
            for task_id, kb_id in legacy:
                # Same API order: KB -> steps -> task. Recheck after acquiring
                # locks so deletion cannot race creation of a new parse step.
                kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.id == kb_id,
                    KnowledgeBase.deleted_at.is_(None)).with_for_update(skip_locked=True))
                if kb is None:
                    continue
                session.scalars(select(TaskStep).where(TaskStep.task_id == task_id)
                    .order_by(TaskStep.id).with_for_update()).all()
                task = session.scalar(select(ProcessingTask).where(ProcessingTask.id == task_id,
                    ProcessingTask.status == 'awaiting_parser', ProcessingTask.document_id.in_(visible_document_ids()))
                    .with_for_update().execution_options(populate_existing=True))
                if task is not None:
                    doc = session.get(Document, task.document_id)
                    try:
                        route = parser_route(doc.config_snapshot or task.config_snapshot or {}, doc.format)
                        parser = get_engine(route['engine'], self.settings)
                        if not parser.supports(doc.format) or parser.check_available() is not None:
                            continue
                    except ParserError:
                        continue
                    enqueue_parser(session, task)
                    task.status, task.stage = 'queued', 'waiting_parser_dispatch'
            unpublished = select(TaskOutbox.id).where(
                TaskOutbox.step_id == TaskStep.id, TaskOutbox.published_at.is_(None), TaskOutbox.cancelled_at.is_(None)).exists()
            recent_publish = select(TaskOutbox.id).where(
                TaskOutbox.step_id == TaskStep.id,
                TaskOutbox.published_at > now - timedelta(seconds=self.settings.task_lease_seconds)).exists()
            # Filter before LIMIT: recent/unpublished queue entries must not starve expired work.
            visible_tasks = visible_task_ids()
            candidates = session.scalars(select(TaskStep).where(
                TaskStep.task_id.in_(visible_tasks), ~unpublished, or_(
                    (TaskStep.status == "pending") & ~recent_publish,
                    (TaskStep.status == "running") & (TaskStep.lease_until < now)
                )
            ).order_by(TaskStep.id).limit(100).with_for_update(skip_locked=True)).all()
            for step in candidates:
                events = session.scalars(select(TaskOutbox).where(TaskOutbox.step_id == step.id).order_by(TaskOutbox.dispatch_no.desc())).all()
                if any(event.published_at is None and event.cancelled_at is None for event in events):
                    continue
                latest = events[0] if events else None
                if step.status == "pending" and latest and latest.published_at is not None and _utc(latest.published_at) + timedelta(seconds=self.settings.task_lease_seconds) > now:
                    continue
                if step.status == "running":
                    from app.modules.tasks.progress import close_previous
                    close_previous(session, step, 'lease_expired')
                    step.status, step.owner, step.lease_until = "pending", None, None
                    step.lease_epoch += 1  # Fence the dead worker before the replacement can run.
                    if not step.kind.startswith('index:'):
                        session.execute(update(ProcessingTask).where(ProcessingTask.id == step.task_id).values(
                            status="queued", stage="waiting_recovery_dispatch", updated_at=now))
                session.add(TaskOutbox(id=uuid4(), step_id=step.id, dispatch_no=(latest.dispatch_no + 1 if latest else 0)))
                count += 1
        return count


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def claim_step(engine, step_id: UUID, owner: str, lease_seconds: float):
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        future = select(TaskOutbox.id).where(TaskOutbox.step_id == step_id,
            TaskOutbox.published_at.is_(None), TaskOutbox.cancelled_at.is_(None), TaskOutbox.available_at > now).exists()
        visible_tasks = visible_task_ids()
        result = session.execute(update(TaskStep).where(TaskStep.id == step_id, TaskStep.task_id.in_(visible_tasks), or_(
            TaskStep.status == "pending", (TaskStep.status == "running") & (TaskStep.lease_until < now)
        ), ~future).values(status="running", owner=owner, lease_epoch=TaskStep.lease_epoch + 1,
                 lease_until=now + timedelta(seconds=lease_seconds), heartbeat_at=now))
        if result.rowcount != 1:
            return None
        step = session.get(TaskStep, step_id)
        from app.modules.tasks.progress import close_previous, ensure, bind
        close_previous(session, step, 'next_delivery')
        ensure(session, step, 'execution')
        bind(session, step)
        if step.kind.startswith('index:'):
            return step.lease_epoch
        task = session.get(ProcessingTask, step.task_id)
        if step.kind.startswith('attachment:'):
            from app.modules.attachments.models import Attachment, AttachmentAttempt
            item = session.get(Attachment, task.attachment_id)
            attempt = session.scalar(select(AttachmentAttempt).where(AttachmentAttempt.step_id == step.id))
            if not item or not attempt or item.current_attempt_id != attempt.id:
                raise RuntimeError('attachment_attempt_conflict')
            task.config_snapshot, task.config_fingerprint = attempt.config_snapshot, attempt.config_fingerprint
            task.status, task.stage, task.updated_at = 'running', 'parsing_attachment', now
            task.started_at = task.started_at or now
            return step.lease_epoch
        doc = session.get(Document, task.document_id)
        batch = session.get(UploadBatch, doc.batch_id)
        # Upload-time effective configuration is immutable. Later KB edits do not alter accepted inputs.
        if step.kind.startswith('parse_attempt:'):
            from app.modules.ingestion.service import attempt_for_step
            attempt = attempt_for_step(session, step)
            task.config_snapshot = attempt.config_snapshot
            task.config_fingerprint = attempt.config_fingerprint
        else:
            task.config_snapshot = doc.config_snapshot or batch.config_snapshot
            task.config_fingerprint = doc.config_fingerprint or batch.config_fingerprint
        task.status, task.stage = "running", ("parsing_document" if (step.kind == "parse_document" or step.kind.startswith(("reprocess:", "parse_attempt:"))) else "accepting_source")
        task.started_at = task.started_at or now
        task.updated_at = now
        return step.lease_epoch


def heartbeat(engine, step_id, owner, epoch, lease_seconds):
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        result = session.execute(update(TaskStep).where(TaskStep.id == step_id, TaskStep.status == "running",
            TaskStep.owner == owner, TaskStep.lease_epoch == epoch, TaskStep.lease_until > now).values(
            heartbeat_at=now, lease_until=now + timedelta(seconds=lease_seconds)))
        return result.rowcount == 1


def finish_acceptance(engine, step_id, owner, epoch, queue_parser=False):
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        # Creating the next step must share the KB gate with upload, recovery,
        # retry and deletion. Otherwise a step inserted while deletion waits
        # for accept_source can escape its initial locked-step snapshot.
        kb_id = session.scalar(select(Document.knowledge_base_id).join(
            ProcessingTask, ProcessingTask.document_id == Document.id).join(
            TaskStep, TaskStep.task_id == ProcessingTask.id).where(TaskStep.id == step_id))
        kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.id == kb_id,
            KnowledgeBase.deleted_at.is_(None)).with_for_update()) if kb_id else None
        if kb is None:
            return False
        result = session.execute(update(TaskStep).where(TaskStep.id == step_id, TaskStep.status == "running",
            TaskStep.owner == owner, TaskStep.lease_epoch == epoch, TaskStep.lease_until > now).values(
            status="completed", owner=None, lease_until=None, heartbeat_at=now))
        if result.rowcount != 1:
            return False
        step = session.get(TaskStep, step_id)
        task = session.get(ProcessingTask, step.task_id)
        task.status, task.stage, task.updated_at = 'awaiting_parser', 'waiting_parser_integration', now
        if queue_parser:
            from app.modules.ingestion.service import enqueue_parser
            enqueue_parser(session, task)
            task.status, task.stage = 'queued', 'waiting_parser_dispatch'
        from app.modules.tasks.progress import end, sync_terminal
        end(session, step, 'execution', {'received_files': task.received_files})
        sync_terminal(session, step, task)
        return True
