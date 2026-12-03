"""Small, transaction-local recorder. Call only while holding the step fence.

No supplier payload, exception text, object key or business text is accepted.
Each delivery gets its own epoch; successful publication closes its evidence
in the same transaction. Evidence never drives task or generation state.
"""
from datetime import UTC, datetime
from uuid import uuid5

from sqlalchemy import select

from app.modules.ingestion.models import ParsingAttempt, ProcessingGeneration
from app.modules.tasks.models import TaskStage

LOCAL_STAGES = ('structure', 'tables', 'image_binding', 'source_mapping', 'chunking', 'save_artifacts', 'save_drafts')
COUNTS = frozenset('''received_files source_bytes archive_files zip_bytes artifact_bytes markdown_codepoints layout_blocks
    source_pages reported_pages image_files readable_image_files unreadable_image_files
    html_tables tables_converted_gfm tables_retained_html image_references bound_image_references
    referenced_image_files filtered_image_references missing_image_references unreadable_image_references
    unsafe_image_references external_image_references unsupported_image_references mapped_blocks bbox_blocks
    parents children located_children partial_children unknown_children saved_artifacts saved_bytes
    stored_images saved_parents saved_children extracted_pages total_pages embedding_tokens'''.split())
NAMES = frozenset(('parse_local', 'execution', 'submit_provider', 'upload_provider', 'verify_provider_upload', 'poll_provider', 'provider_wait',
    'embedding', 'index_write', 'index_verify', 'activate', 'retry_delay', 'download_artifacts', 'read_saved_result', *LOCAL_STAGES))


def safe_counts(values):
    return {key: value for key, value in values.items()
        if key in COUNTS and type(value) is int and 0 <= value <= 2**53 - 1}


def safe_error(code):
    # Only locally defined identifiers are accepted; unknown exceptions get a
    # fixed identifier, never their message or a supplier's arbitrary string.
    from app.processing.engines.errors import ERROR_CODES
    from app.modules.indexing.policy import ERRORS
    return code if code in ERROR_CODES or code in ERRORS else 'parser_step_unavailable'


def stage_id(step, name):
    return uuid5(step.id, f'{step.lease_epoch}:{name}')


def ensure(session, step, name, *, pending=False, position=0):
    if name not in NAMES:
        raise ValueError('Unknown processing stage')
    item = session.get(TaskStage, stage_id(step, name))
    if item is None:
        previous = session.scalar(select(TaskStage).where(TaskStage.step_id == step.id,
            TaskStage.name == name, TaskStage.lease_epoch < step.lease_epoch)
            .order_by(TaskStage.lease_epoch.desc()).limit(1))
        item = TaskStage(id=stage_id(step, name), task_id=step.task_id, step_id=step.id,
            lease_epoch=step.lease_epoch, name=name, position=position,
            parent_id=None if name == 'execution' else stage_id(step, 'execution'),
            retry_of_id=previous.id if previous and previous.status in {'failed', 'paused', 'interrupted'} else None,
            status='pending' if pending else 'running', started_at=None if pending else datetime.now(UTC), counts={})
        session.add(item)
        session.flush()
    return item


def declare_local(session, step):
    for position, name in enumerate(LOCAL_STAGES, 20):
        ensure(session, step, name, pending=True, position=position)


def begin(session, step, name):
    item = ensure(session, step, name, position=10)
    item.status, item.started_at, item.finished_at = 'running', datetime.now(UTC), None
    item.updated_at = item.started_at
    return item


def checkpoint(session, step, name, counts):
    item = ensure(session, step, name)
    item.counts, item.updated_at = safe_counts(counts), datetime.now(UTC)


def end(session, step, name, counts):
    item = ensure(session, step, name)
    now = datetime.now(UTC)
    item.status, item.finished_at, item.updated_at = 'completed', now, now
    item.counts = safe_counts(counts)


def close_previous(session, step, reason):
    now = datetime.now(UTC)
    for item in session.scalars(select(TaskStage).where(TaskStage.step_id == step.id,
            TaskStage.status.in_(['running', 'waiting', 'pending']))).all():
        if item.status == 'waiting' and reason == 'next_delivery':
            item.status = 'failed' if item.error_code else 'completed'
            item.reason_code = 'scheduled_wait_elapsed'
        else:
            item.status = 'cancelled' if item.status == 'pending' else 'interrupted'
            item.reason_code = 'lease_expired'
        item.finished_at, item.updated_at = now, now


def bind(session, step, attempt=None):
    if step.kind.startswith('attachment:'):
        # TaskStage foreign keys belong to document parsing; attachment provenance
        # is retained by AttachmentAttempt.step_id and AttachmentGeneration.
        return
    from app.modules.ingestion.service import attempt_for_step
    attempt = attempt or attempt_for_step(session, step)
    generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
    if step.kind.startswith('index:'):
        from app.modules.indexing.models import ChunkIndex
        from app.modules.chunks.models import Chunk, DraftSet
        generation=session.scalar(select(ProcessingGeneration).join(DraftSet,DraftSet.generation_id==ProcessingGeneration.id)
            .join(Chunk,Chunk.draft_set_id==DraftSet.id).join(ChunkIndex,ChunkIndex.chunk_id==Chunk.id).where(ChunkIndex.step_id==step.id))
    if generation is not None:
        attempt = session.get(ParsingAttempt, generation.attempt_id)
    rows = session.scalars(select(TaskStage).where(TaskStage.step_id == step.id, TaskStage.lease_epoch == step.lease_epoch)).all()
    for item in rows:
        if attempt:
            item.attempt_id = attempt.id
        if generation:
            item.generation_id = generation.id


def failure(session, step, code, *, paused=False):
    now = datetime.now(UTC)
    rows = session.scalars(select(TaskStage).where(TaskStage.step_id == step.id, TaskStage.lease_epoch == step.lease_epoch)).all()
    for item in rows:
        if item.status in {'running', 'waiting'}:
            item.status = 'paused' if paused else 'failed'
            item.error_code = safe_error(code)
            item.finished_at, item.updated_at = now, now
        elif item.status == 'pending':
            item.status, item.reason_code = 'cancelled', 'upstream_failed'
            item.finished_at, item.updated_at = now, now


def sync_terminal(session, step, task):
    root = ensure(session, step, 'execution')
    now = datetime.now(UTC)
    if step.status == 'pending':
        root.status, root.finished_at, root.updated_at = 'waiting', None, now
        wait = ensure(session, step, 'retry_delay' if root.error_code else 'provider_wait', position=90)
        wait.status, wait.updated_at = 'waiting', now
    elif step.status == 'completed':
        root.status, root.finished_at, root.updated_at = 'completed', now, now
    elif step.status == 'paused' and root.status == 'running':
        root.status, root.finished_at, root.updated_at = 'paused', now, now
