from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from sqlalchemy import select, func
from app.core.errors import ApiError
from app.modules.documents.queries import document_row
from app.modules.documents.service import serialize_document
from app.modules.documents.models import Document
from app.modules.chunks.models import Chunk, ChunkRevision, DraftSet
from app.modules.ingestion.models import ParsingArtifact, ParsingAttempt, ProcessingGeneration
from app.modules.tasks.models import ProcessingTask, TaskStep
from app.modules.ingestion.contracts import ArtifactResponse, ParsingResponse, DraftPage, ProcessingPreview, GenerationResponse
from app.modules.ingestion.service import enqueue_parser, schedule
from app.integrations.mineru import configured
from app.processing.chunking.config import resolve_config
from app.processing.normalization.pipeline import PIPELINE_VERSION
from app.modules.ingestion.generations import fingerprint, identity
from app.modules.chunks.views import draft_chunk
from app.modules.tasks.models import TaskStage
from app.modules.tasks.views import ExecutionResponse, StageResponse, TaskTimeline
from app.modules.tasks.durable import _utc
from app.modules.tasks.progress import safe_counts, safe_error
from app.processing.engines.errors import public_error_message
from app.modules.indexing.policy import ERRORS as INDEX_ERRORS
from app.modules.documents.queries import document_query


def stage_response(item, now, ceiling=None):
    end = item.finished_at or ceiling or now
    return StageResponse(id=item.id, parent_id=item.parent_id, retry_of_id=item.retry_of_id,
        name=item.name, status=item.status, reason_code=item.reason_code,
        error_code=safe_error(item.error_code) if item.error_code else None,
        error_message=INDEX_ERRORS.get(item.error_code,public_error_message(safe_error(item.error_code))) if item.error_code else None,
        counts=safe_counts(item.counts), started_at=item.started_at, finished_at=item.finished_at,
        duration_ms=max(0, int((_utc(end)-_utc(item.started_at)).total_seconds()*1000)) if item.started_at else None)



async def timeline(task_id,generation_id,limit,offset,session):
    row = (await session.execute(document_query().where(ProcessingTask.id == task_id))).one_or_none()
    if row is None:
        raise ApiError(404, 'task_not_found', '找不到该处理任务')
    doc = row[0]
    if generation_id and not await session.scalar(select(ProcessingGeneration.id).where(
            ProcessingGeneration.id == generation_id, ProcessingGeneration.document_id == doc.id)):
        raise ApiError(404, 'generation_not_found', '找不到该文档的处理代次')
    roots = select(TaskStage).where(TaskStage.task_id == task_id, TaskStage.parent_id.is_(None))
    if generation_id:
        roots = roots.where(TaskStage.generation_id == generation_id)
    total = await session.scalar(select(func.count()).select_from(roots.subquery()))
    items = (await session.scalars(roots.order_by(TaskStage.created_at.desc(), TaskStage.id).limit(limit).offset(offset))).all()
    children = (await session.scalars(select(TaskStage).where(TaskStage.parent_id.in_([r.id for r in items]))
        .order_by(TaskStage.position, TaskStage.created_at, TaskStage.id))).all() if items else []
    steps = {s.id:s for s in (await session.scalars(select(TaskStep).where(TaskStep.task_id == task_id))).all()}
    now = datetime.now(UTC)
    executions = []
    for item in items:
        step = steps[item.step_id]
        expired = bool(step.status == 'running' and step.lease_epoch == item.lease_epoch and
            step.lease_until and _utc(step.lease_until) <= now and item.status == 'running')
        ceiling = step.lease_until if expired else None
        executions.append(ExecutionResponse(**stage_response(item, now, ceiling).model_dump(), step_id=step.id,
            kind='index_chunk' if step.kind.startswith('index:') else 'reprocess_saved' if step.kind.startswith('reprocess:') else 'parse_document' if step.kind.startswith('parse_attempt:') else step.kind,
            lease_epoch=item.lease_epoch, lease_expired=expired, attempt_id=item.attempt_id,
            generation_id=item.generation_id,
            children=[stage_response(c, now, ceiling) for c in children if c.parent_id == item.id]))
    # A completed pre-instrumentation step has no root; report the gap instead
    # of reconstructing a timeline from its last updated_at.
    recorded_steps = set((await session.scalars(select(TaskStage.step_id).where(TaskStage.task_id == task_id).distinct())).all())
    historical_generations = set((await session.scalars(select(ProcessingGeneration.id).where(
        ProcessingGeneration.document_id == doc.id, ProcessingGeneration.status == 'completed'))).all())
    recorded_generations = set((await session.scalars(select(TaskStage.generation_id).where(
        TaskStage.task_id == task_id, TaskStage.generation_id.is_not(None)).distinct())).all())
    incomplete = any(s.status in {'completed', 'paused'} and s.id not in recorded_steps for s in steps.values())
    return TaskTimeline(task=(await serialize_document(session, row)).task,
        current_draft_set_id=doc.current_draft_set_id, active_generation_id=doc.processing_generation_id,
        executions=executions, total=total, limit=limit, offset=offset,
        history_incomplete=incomplete or bool(historical_generations - recorded_generations), observed_at=now)
