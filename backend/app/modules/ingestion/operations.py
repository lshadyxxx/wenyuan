from copy import deepcopy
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
from app.modules.ingestion.contracts import ArtifactResponse, ParsingResponse, DraftPage, ProcessingPreview, GenerationResponse, ReprocessConfig
from app.modules.ingestion.service import enqueue_parser, schedule, attempt_snapshot
from app.processing.engines.registry import get_engine, parser_route
from app.core.parsing_errors import ParserError
from app.processing.chunking.config import resolve_config
from app.processing.normalization.pipeline import PIPELINE_VERSION
from app.modules.ingestion.generations import fingerprint, identity, saved_raw_artifact
from app.modules.chunks.views import draft_chunk


async def current_attempt(session, doc):
    query = select(ParsingAttempt).where(ParsingAttempt.document_id == doc.id)
    if doc.current_parsing_attempt_id:
        query = query.where(ParsingAttempt.id == doc.current_parsing_attempt_id)
    else:
        query = query.where(ParsingAttempt.sequence == 1)
    return await session.scalar(query)


async def parsing_response(session, doc, attempt):
    artifacts = (await session.scalars(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt.id).order_by(ParsingArtifact.name))).all()
    route = parser_route(attempt.config_snapshot, doc.format)
    return ParsingResponse(id=attempt.id,document_id=doc.id,parser=attempt.parser,phase=attempt.phase,
        sequence=attempt.sequence,previous_attempt_id=attempt.previous_attempt_id,step_id=attempt.step_id,
        is_current=attempt.id == doc.current_parsing_attempt_id or (not doc.current_parsing_attempt_id and attempt.sequence == 1),
        format=doc.format,options=route.get('options', {}),
        config_fingerprint=attempt.config_fingerprint,mineru_mode=route.get('options', {}).get('mineru_mode') if attempt.parser == 'mineru_cloud' else None,
        remote_batch_id=attempt.remote_batch_id,remote_state=attempt.remote_state,retry_count=attempt.retry_count,
        wait_started_at=attempt.wait_started_at,wait_deadline=attempt.wait_deadline,wait_windows=attempt.wait_windows,
        warnings=attempt.warnings,page_states=attempt.page_states,created_at=attempt.created_at,updated_at=attempt.updated_at,
        artifacts=[ArtifactResponse(id=a.id,name=a.name,kind=a.kind,media_type=a.media_type,size_bytes=a.size_bytes,sha256=a.sha256) for a in artifacts])


async def parsing(document_id, session):
    doc,*_ = await document_row(session,document_id)
    attempt = await current_attempt(session, doc)
    if not attempt:
        raise ApiError(404,'parsing_not_started','该文档尚未建立解析尝试')
    return await parsing_response(session, doc, attempt)


async def parsing_attempts(document_id, session):
    doc,*_ = await document_row(session,document_id)
    attempts = (await session.scalars(select(ParsingAttempt).where(
        ParsingAttempt.document_id == doc.id).order_by(ParsingAttempt.sequence))).all()
    return [await parsing_response(session, doc, attempt) for attempt in attempts]


async def reprocess_config(document_id, session):
    doc, _, task, _ = await document_row(session, document_id)
    attempt = await current_attempt(session, doc)
    if not attempt:
        raise ApiError(409, 'parsing_not_started', '原文正在登记，请稍后刷新')
    route = parser_route(attempt.config_snapshot, doc.format)
    # Rebuilds change effective chunking without mutating parser snapshots.
    generation = await session.scalar(select(ProcessingGeneration).join(
        DraftSet, DraftSet.generation_id == ProcessingGeneration.id).where(
        DraftSet.id == doc.current_draft_set_id, ProcessingGeneration.attempt_id == attempt.id)) if doc.current_draft_set_id else None
    chunking = resolve_config(generation.config_snapshot if generation else attempt.config_snapshot.get('chunking', {}))
    raw = await session.run_sync(lambda sync: saved_raw_artifact(sync, attempt.id, attempt.parser))
    pending = await session.scalar(select(TaskStep.id).where(TaskStep.task_id == task.id,
        TaskStep.status.in_(['pending', 'running']), ~TaskStep.kind.startswith('index:')).limit(1))
    options = route.get('options', {})
    return ReprocessConfig(attempt_id=attempt.id, format=doc.format, engine=attempt.parser,
        options=options, chunking=chunking, can_rebuild=raw is not None,
        config_fingerprint=fingerprint([str(attempt.id), options, chunking.model_dump()]),
        busy=task.status in {'queued', 'running', 'waiting_parser', 'awaiting_parser'} or pending is not None)


async def reselect(document_id, payload, settings, session, *, full_reprocess=False):
    row = await document_row(session, document_id)
    from app.modules.documents.lifecycle import lock_kb
    from app.modules.documents.validation import require_combination
    kb = await lock_kb(session, row[0].knowledge_base_id)
    row = await document_row(session, document_id)
    # Same lock order as resume and workers: KB -> steps -> task -> document.
    steps = (await session.scalars(select(TaskStep).where(TaskStep.task_id == row[2].id)
        .order_by(TaskStep.id).with_for_update().execution_options(populate_existing=True))).all()
    task = await session.scalar(select(ProcessingTask).where(ProcessingTask.id == row[2].id)
        .with_for_update().execution_options(populate_existing=True))
    doc = await session.scalar(select(Document).where(Document.id == document_id)
        .with_for_update().execution_options(populate_existing=True))
    previous = await current_attempt(session, doc)
    if not previous or previous.id != payload.expected_attempt_id:
        raise ApiError(409,'parsing_attempt_changed','当前解析尝试已变化，请刷新后重新选择')
    config = await reprocess_config(document_id, session) if full_reprocess else None
    if config and config.config_fingerprint != payload.expected_config_fingerprint:
        raise ApiError(409, 'processing_config_changed', '实际配置或草稿已变化，请刷新后重新设置')
    if payload.engine == previous.parser and not full_reprocess:
        # Retry preserves the original engine options and immutable snapshot.
        return await resume(document_id, settings, session, False)
    if task.status in {'queued','running','waiting_parser','awaiting_parser'} or any(
            step.status in {'pending','running'} and not step.kind.startswith('index:') for step in steps):
        raise ApiError(409,'parsing_busy','当前解析或草稿重建尚未结束，请等待处理结束后改选')
    require_combination(doc.format, payload.engine, settings)
    values = payload.options.model_dump(exclude_unset=True)
    allowed = {'mineru_mode'} if payload.engine == 'mineru_cloud' else {'pdf_force_scanned'} if (doc.format, payload.engine) == ('pdf','builtin') else {'xlsx_first_row_as_header'} if (doc.format, payload.engine) == ('xlsx','builtin') else set()
    if set(values) - allowed or ('mineru_mode' in values and values['mineru_mode'] is None):
        raise ApiError(422,'invalid_parser_option','解析选项不适用于所选格式与引擎')
    options = {}
    sources = {'engine': 'reparse_override'}
    if payload.engine == 'mineru_cloud':
        options['mineru_mode'] = values.get('mineru_mode', settings.mineru_default_mode)
        sources['mineru_mode'] = 'reparse_override' if 'mineru_mode' in values else 'system_default'
    if (doc.format, payload.engine) == ('pdf', 'builtin'):
        options['pdf_force_scanned'] = values.get('pdf_force_scanned', False)
        sources['pdf_force_scanned'] = 'reparse_override' if 'pdf_force_scanned' in values else 'system_default'
    if (doc.format, payload.engine) == ('xlsx', 'builtin'):
        key = 'xlsx_first_row_as_header'
        options[key] = values.get(key, kb.processing_defaults.get(key, False))
        if type(options[key]) is not bool:
            raise ApiError(422,'invalid_parser_options','xlsx_first_row_as_header 必须为布尔值')
        sources[key] = 'reparse_override' if key in values else 'knowledge_base_default' if key in kb.processing_defaults else 'system_default'
    if full_reprocess and payload.engine == previous.parser:
        options = {key: config.options.get(key, value) if key not in values else value for key, value in options.items()}
    route = {'format':doc.format,'engine':payload.engine,'options':options,'sources':sources}
    snapshot = deepcopy(previous.config_snapshot)
    if full_reprocess:
        try:
            chunking = resolve_config(config.chunking.model_dump() | payload.chunking.model_dump(exclude_unset=True)).model_dump()
        except ValueError:
            raise ApiError(422, 'invalid_chunking_config', '分块参数组合无效') from None
        parser_changed = payload.engine != previous.parser or options != config.options
        if not parser_changed and chunking == config.chunking.model_dump():
            raise ApiError(409, 'processing_config_unchanged', '配置没有变化，无需重复提交')
        if not parser_changed and config.can_rebuild:
            raise ApiError(409, 'use_saved_artifact', '仅分块配置变化，请先预览影响并从保存产物生成新分块')
        snapshot['chunking'] = chunking
    snapshot.pop('pdf_page_retry', None)
    snapshot['parser'] = route
    if 'parsers' in snapshot:
        snapshot['parsers'][doc.format] = route
    snapshot.pop('mineru_mode', None)
    if payload.engine == 'mineru_cloud':
        snapshot['mineru_mode'] = options['mineru_mode']
    parser = get_engine(payload.engine, settings)
    snapshot, digest = attempt_snapshot(snapshot, parser, settings)
    attempt_id, step_id = uuid4(), uuid4()
    step = TaskStep(id=step_id,task_id=task.id,kind='parse_attempt:'+attempt_id.hex,status='pending')
    session.add(step)
    await session.flush()
    sequence = (await session.scalar(select(func.max(ParsingAttempt.sequence)).where(ParsingAttempt.document_id == doc.id))) + 1
    attempt = ParsingAttempt(id=attempt_id,task_id=task.id,document_id=doc.id,sequence=sequence,
        previous_attempt_id=previous.id,step_id=step_id,parser=parser.name,config_snapshot=snapshot,config_fingerprint=digest)
    session.add(attempt)
    await session.flush()
    doc.current_parsing_attempt_id = attempt.id
    # Old generations and drafts stay linked to their own attempts, and remain readable.
    doc.processing_generation_id = None
    task.config_snapshot,task.config_fingerprint = snapshot,digest
    task.status,task.stage,task.error_code,task.error_message = 'queued','waiting_parser_dispatch',None,None
    task.parsed_pages = None
    task.updated_at = datetime.now(UTC)
    await session.run_sync(lambda sync:schedule(sync,step))
    await session.commit()
    return (await serialize_document(session,row)).task



async def retry_failed_pages(document_id, expected_attempt_id, settings, session):
    row = await document_row(session, document_id)
    from app.modules.documents.lifecycle import lock_kb
    await lock_kb(session, row[0].knowledge_base_id)
    row = await document_row(session, document_id)
    # Same lock order as reselection/workers: KB -> steps -> task -> document.
    steps = (await session.scalars(select(TaskStep).where(TaskStep.task_id == row[2].id)
        .order_by(TaskStep.id).with_for_update().execution_options(populate_existing=True))).all()
    task = await session.scalar(select(ProcessingTask).where(ProcessingTask.id == row[2].id)
        .with_for_update().execution_options(populate_existing=True))
    doc = await session.scalar(select(Document).where(Document.id == document_id)
        .with_for_update().execution_options(populate_existing=True))
    previous = await current_attempt(session, doc)
    if not previous or previous.id != expected_attempt_id:
        raise ApiError(409, 'parsing_attempt_changed', '当前解析尝试已变化，请刷新后重试失败页')
    if doc.format != 'pdf' or previous.parser != 'builtin':
        raise ApiError(422, 'failed_page_retry_unavailable', '仅内置 PDF 支持只重试失败页')
    if task.status in {'queued', 'running', 'waiting_parser', 'awaiting_parser'} or any(
            step.status in {'pending', 'running'} and not step.kind.startswith('index:') for step in steps):
        raise ApiError(409, 'parsing_busy', '当前解析或草稿重建尚未结束，请等待处理结束后重试失败页')
    generation = await session.get(ProcessingGeneration, doc.processing_generation_id) if doc.processing_generation_id else None
    if (previous.phase != 'completed' or not generation or generation.attempt_id != previous.id
            or generation.status != 'completed'):
        raise ApiError(409, 'failed_page_retry_unavailable', '请先完成解析并生成待审核草稿，再重试失败页')
    from app.processing.engines.builtin.pdf import failed_pages
    from app.processing.normalization.output import ParseSegment
    try:
        pages = failed_pages([ParseSegment.model_validate(s) for s in generation.diagnostics.get('segments', [])], doc.page_count)
    except (ParserError, ValueError, TypeError):
        raise ApiError(422, 'failed_page_retry_unavailable', '当前解析结果没有可重试的失败页或页段信息不完整') from None
    from app.modules.ingestion.generations import saved_output_artifact
    if not await session.run_sync(lambda sync: saved_output_artifact(sync, previous.id, previous.parser)):
        raise ApiError(409, 'saved_artifact_missing', '找不到可复用的历史页结果，请核对解析产物')
    parser = get_engine('builtin', settings)
    reason = parser.check_available()
    if reason is not None:
        raise ApiError(503, 'parser_not_configured', reason)
    snapshot = deepcopy(previous.config_snapshot)
    snapshot['pdf_page_retry'] = {'attempt_id': str(previous.id), 'generation_id': str(generation.id), 'pages': sorted(pages)}
    snapshot, digest = attempt_snapshot(snapshot, parser, settings)
    attempt_id, step_id = uuid4(), uuid4()
    step = TaskStep(id=step_id, task_id=task.id, kind='parse_attempt:' + attempt_id.hex, status='pending')
    session.add(step)
    await session.flush()
    sequence = (await session.scalar(select(func.max(ParsingAttempt.sequence)).where(ParsingAttempt.document_id == doc.id))) + 1
    attempt = ParsingAttempt(id=attempt_id, task_id=task.id, document_id=doc.id, sequence=sequence,
        previous_attempt_id=previous.id, step_id=step_id, parser='builtin', config_snapshot=snapshot, config_fingerprint=digest)
    session.add(attempt)
    await session.flush()
    doc.current_parsing_attempt_id, doc.processing_generation_id = attempt.id, None
    task.config_snapshot, task.config_fingerprint = snapshot, digest
    task.status, task.stage, task.error_code, task.error_message = 'queued', 'waiting_parser_dispatch', None, None
    task.parsed_pages, task.updated_at = None, datetime.now(UTC)
    await session.run_sync(lambda sync: schedule(sync, step))
    await session.commit()
    return (await serialize_document(session, row)).task


async def chunks(document_id, session, settings, limit, offset, draft_set_id):
    doc,source,_,_ = await document_row(session,document_id)
    drafts = await session.scalar(select(DraftSet).where(DraftSet.document_id == document_id,DraftSet.id == (draft_set_id or doc.current_draft_set_id)))
    if draft_set_id and not drafts:
        raise ApiError(404,'draft_set_not_found','找不到该文档的草稿代次')
    base = dict(document_id=doc.id,filename=doc.filename,source_file_id=source.id,draft_set_id=drafts.id if drafts else None,
        generation_id=drafts.generation_id if drafts else None,is_current=bool(drafts and drafts.id == doc.current_draft_set_id),core_version=drafts.core_version if drafts else None,warnings=drafts.warnings if drafts else [],limit=limit,offset=offset)
    if not drafts:
        return DraftPage(**base,items=[],parents=[],total=0)
    query = select(Chunk,ChunkRevision).join(ChunkRevision,ChunkRevision.id == Chunk.draft_revision_id).where(Chunk.draft_set_id == drafts.id,Chunk.kind == 'child')
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.execute(query.order_by(Chunk.seq).limit(limit).offset(offset))).all()
    parent_ids = {row[0].parent_id for row in rows if row[0].parent_id}
    parents = (await session.execute(select(Chunk,ChunkRevision).join(ChunkRevision,ChunkRevision.id == Chunk.draft_revision_id)
        .where(Chunk.id.in_(parent_ids),Chunk.draft_set_id == drafts.id,Chunk.kind == 'parent').order_by(Chunk.seq))).all() if parent_ids else []
    from app.modules.indexing.service import eligible_records
    active_ids=[row[0].active_index_id for row in rows if row[0].active_index_id]
    eligible={i.chunk_id for i in await session.run_sync(lambda sync:eligible_records(sync,active_ids,[doc.knowledge_base_id],settings))} if active_ids else set()
    from app.modules.indexing.service import projection_states
    states=await session.run_sync(lambda sync:projection_states(sync,[row[0] for row in rows],settings))
    result = DraftPage(**base,items=[draft_chunk(row,row[0].id in eligible,states.get(row[0].id)) for row in rows],parents=[draft_chunk(row) for row in parents],total=total)
    from app.modules.chunks.locator_compat import legacy_docx_blocks, corrected_locations
    from app.modules.chunks.views import SourceLocation
    if await legacy_docx_blocks(session, doc, drafts):
        for item in [*result.items, *result.parents]:
            item.source_locations = [SourceLocation.model_validate(loc) for loc in
                corrected_locations([loc.model_dump() for loc in item.source_locations])]
    return result



async def resume(document_id, settings, session, continuing, recovering=False):
    row = await document_row(session,document_id)
    from app.modules.documents.lifecycle import lock_kb
    await lock_kb(session, row[0].knowledge_base_id)
    row = await document_row(session, document_id)
    # Match worker locking order: step before task. Concurrent continuation must not deadlock a late worker.
    steps = (await session.scalars(select(TaskStep).where(TaskStep.task_id == row[2].id).order_by(TaskStep.id).with_for_update())).all()
    step = next((value for value in steps if value.kind == 'parse_document'),None)
    task = await session.scalar(select(ProcessingTask).where(ProcessingTask.id == row[2].id).with_for_update().execution_options(populate_existing=True))
    doc = await session.scalar(select(Document).where(Document.id == document_id).with_for_update().execution_options(populate_existing=True))
    attempt = await current_attempt(session, doc)
    if attempt and attempt.step_id:
        step = next((value for value in steps if value.id == attempt.step_id), None)
    generation = await session.get(ProcessingGeneration,doc.processing_generation_id) if doc.processing_generation_id else None
    if generation and generation.step_id and generation.pipeline_version != 'legacy-result-v0':
        saved_step = await session.get(TaskStep,generation.step_id)
        if saved_step.kind.startswith('reprocess:'):
            if generation.status == 'completed':
                raise ApiError(409,'drafts_already_created','已生成草稿，不重复处理')
            if generation.status in {'running','queued'}:
                return (await serialize_document(session,row)).task
            generation.status,generation.error_code = 'queued',None
            await session.run_sync(lambda sync:schedule(sync,saved_step))
            task.status,task.stage,task.error_code,task.error_message = 'queued','waiting_processing_dispatch',None,None
            await session.commit()
            return (await serialize_document(session,row)).task
    try:
        route = parser_route(attempt.config_snapshot if attempt else (doc.config_snapshot or task.config_snapshot), doc.format)
        parser = get_engine(attempt.parser if attempt else route['engine'], settings)
    except ParserError as error:
        raise ApiError(422,error.code,'所选解析引擎未接入') from None
    if parser.kind == 'local' and (continuing or recovering):
        raise ApiError(409,'no_remote_task','本地解析没有可继续查询或核对补传的远端任务')
    if not attempt or attempt.phase not in {'result_available', 'completed'}:
        reason = parser.check_available()
        if reason is not None:
            raise ApiError(503,'parser_not_configured',reason)
    if task.status == 'awaiting_review':
        raise ApiError(409,'drafts_already_created','已生成草稿，不重复解析原文')
    if task.status in {'running','queued','waiting_parser'}:
        return (await serialize_document(session,row)).task
    if recovering:
        if not attempt or not attempt.remote_batch_id or not attempt.upload_url or attempt.phase != 'upload_unknown':
            raise ApiError(409,'upload_recovery_unavailable','仅上传结果不明且保留原上传关联的任务可核对补传')
        attempt.phase = 'verify_upload'
    if attempt and attempt.phase in {'submitting','submission_unknown','uploading','upload_unknown'}:
        if not continuing or not attempt.remote_batch_id:
            raise ApiError(409,'provider_outcome_unknown','提交结果不明；不能重建远端任务，有远端关联时可继续查询')
        # An explicit continuation may query a known remote task, never repeat its PUT.
        attempt.phase = 'waiting'
    if continuing and (not attempt or not attempt.remote_batch_id):
        raise ApiError(409,'no_remote_task','没有可继续查询的远端任务')
    if attempt and continuing and attempt.phase != 'result_available':
        now = datetime.now(UTC)
        attempt.phase = 'waiting'
        attempt.wait_deadline = now+timedelta(seconds=settings.mineru_wait_seconds)
        attempt.wait_windows = [*attempt.wait_windows,{'started_at':now.isoformat(),'deadline':attempt.wait_deadline.isoformat()}]
    if step is None:
        await session.run_sync(lambda sync: enqueue_parser(sync,task))
    else:
        await session.run_sync(lambda sync: schedule(sync,step))
    if attempt:
        attempt.retry_count = 0
    task.status,task.stage,task.error_code,task.error_message = 'queued','waiting_parser_dispatch',None,None
    task.updated_at = datetime.now(UTC)
    await session.commit()
    return (await serialize_document(session,row)).task



async def preview_data(document_id, payload, session):
    doc,_,task,_ = await document_row(session,document_id)
    attempt = await current_attempt(session, doc)
    raw = await session.run_sync(lambda sync: saved_raw_artifact(sync, attempt.id, attempt.parser)) if attempt else None
    if not raw:
        raise ApiError(409,'saved_artifact_missing','尚无可重建的保存产物，不会重新调用解析供应商')
    try:
        config = resolve_config(attempt.config_snapshot['chunking'] | payload.chunking.model_dump(exclude_unset=True)).model_dump()
    except ValueError:
        raise ApiError(422,'invalid_chunking_config','分块参数组合无效') from None
    current = doc.current_draft_set_id
    chunks = (await session.scalars(select(Chunk).where(Chunk.draft_set_id == current,Chunk.kind == 'child'))).all() if current else []
    stats = dict(current_children=len(chunks),edited_children=sum(c.edit_version > 1 for c in chunks),
        confirmed_children=sum(c.confirmed_revision_id is not None for c in chunks),active_children=sum(c.active_revision_id is not None for c in chunks),
        disabled_children=sum(not c.enabled for c in chunks))
    # Include every historical toggle/revision: a change after preview invalidates
    # the token, even when the old chunk isn't in the current draft set.
    revision_state = (await session.execute(select(Chunk.id,Chunk.edit_version,Chunk.enabled,Chunk.draft_revision_id,Chunk.confirmed_revision_id,Chunk.active_revision_id)
        .where(Chunk.document_id == doc.id).order_by(Chunk.id))).all()
    token = fingerprint([identity(attempt.id,raw.sha256,config),str(current),[[str(v) for v in row] for row in revision_state]])
    warnings = ['old_drafts_preserved','new_drafts_require_review']
    if any(not row[2] for row in revision_state):
        warnings.append('replacement_disabled_requires_review')
    return ProcessingPreview(document_id=doc.id,attempt_id=attempt.id,input_artifact_id=raw.id,input_sha256=raw.sha256,
        pipeline_version=PIPELINE_VERSION,config_fingerprint=fingerprint(config),chunking=config,current_draft_set_id=current,
        **stats,preview_token=token,warnings=warnings),doc,attempt,task



async def serialize_generation(session,generation,doc):
    draft_id = await session.scalar(select(DraftSet.id).where(DraftSet.generation_id == generation.id))
    from app.modules.chunks.locator_compat import legacy_docx_attempt, corrected_locations
    diagnostics = deepcopy(generation.diagnostics)
    if await legacy_docx_attempt(session, doc, generation.attempt_id):
        for key in ('segments', 'parse_diagnostics'):
            if key in diagnostics:
                diagnostics[key] = corrected_locations(diagnostics[key])
    return GenerationResponse(id=generation.id,document_id=doc.id,attempt_id=generation.attempt_id,step_id=generation.step_id,
        status=generation.status,pipeline_version=generation.pipeline_version,input_sha256=generation.input_sha256,config_fingerprint=generation.config_fingerprint,
        chunking=generation.config_snapshot,draft_set_id=draft_id,is_current=draft_id is not None and draft_id == doc.current_draft_set_id,
        error_code=generation.error_code,warnings=generation.warnings,resources=generation.resources,diagnostics=diagnostics,
        created_at=generation.created_at,completed_at=generation.completed_at)



async def rebuild(document_id,payload,session):
    row = await document_row(session,document_id)
    from app.modules.documents.lifecycle import lock_kb
    await lock_kb(session, row[0].knowledge_base_id)
    row = await document_row(session, document_id)
    # Use the worker's lock order (step -> document); lock existing steps before
    # adding another so concurrent API requests cannot enqueue distinct work.
    await session.scalars(select(TaskStep).where(TaskStep.task_id == row[2].id).order_by(TaskStep.id).with_for_update())
    doc = await session.scalar(select(Document).where(Document.id == document_id).with_for_update().execution_options(populate_existing=True))
    info,doc,attempt,task = await preview_data(document_id,payload,session)
    key = identity(attempt.id,info.input_sha256,info.chunking.model_dump())
    generation = await session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.identity == key))
    # Completed/inflight duplicate submissions remain idempotent even after
    # publication made the original impact preview stale.
    if generation and generation.status in {'completed','running','queued'}:
        return await serialize_generation(session,generation,doc)
    if info.preview_token != payload.preview_token:
        raise ApiError(409,'processing_preview_stale','原产物、配置或草稿已变化，请重新预览影响')
    busy = await session.scalar(select(TaskStep.id).where(TaskStep.task_id == task.id,
        TaskStep.kind != 'accept_source',TaskStep.status.in_(['running','pending'])).limit(1))
    if busy:
        raise ApiError(409,'processing_busy','该文档正在处理，请等待完成或恢复后再重建')
    if generation is None:
        generation = ProcessingGeneration(id=uuid4(),identity=key,document_id=doc.id,attempt_id=attempt.id,
            pipeline_version=PIPELINE_VERSION,input_sha256=info.input_sha256,config_fingerprint=info.config_fingerprint,config_snapshot=info.chunking.model_dump())
        session.add(generation)
        await session.flush()
        step = TaskStep(id=uuid4(),task_id=task.id,kind='reprocess:'+generation.id.hex,status='pending')
        session.add(step);await session.flush()
        generation.step_id = step.id
    else:
        step = await session.get(TaskStep,generation.step_id)
    await session.run_sync(lambda sync:schedule(sync,step))
    generation.status,generation.error_code = 'queued',None
    doc.processing_generation_id = generation.id
    task.status,task.stage,task.error_code,task.error_message = 'queued','waiting_processing_dispatch',None,None
    task.updated_at = datetime.now(UTC)
    await session.commit()
    return await serialize_generation(session,generation,doc)



async def generations(document_id,session):
    doc,*_ = await document_row(session,document_id)
    items = (await session.scalars(select(ProcessingGeneration).where(ProcessingGeneration.document_id == doc.id).order_by(ProcessingGeneration.created_at.desc()))).all()
    return [await serialize_generation(session,item,doc) for item in items]


async def artifact(session, document_id, artifact_id):
    await document_row(session, document_id)
    item = await session.scalar(select(ParsingArtifact).join(ParsingAttempt, ParsingAttempt.id == ParsingArtifact.attempt_id)
        .where(ParsingAttempt.document_id == document_id, ParsingArtifact.id == artifact_id))
    if not item:
        raise ApiError(404, 'artifact_not_found', '找不到该文档的解析产物')
    return item


async def generation_resource(session, document_id, generation_id, resource_id):
    from app.modules.ingestion.models import GenerationResource
    await document_row(session, document_id)
    row = (await session.execute(select(GenerationResource, ParsingArtifact).join(ProcessingGeneration, ProcessingGeneration.id == GenerationResource.generation_id)
        .join(ParsingArtifact, ParsingArtifact.id == GenerationResource.artifact_id).where(
            ProcessingGeneration.document_id == document_id, ProcessingGeneration.id == generation_id, ProcessingGeneration.status == 'completed',
            GenerationResource.id == resource_id))).one_or_none()
    if not row:
        raise ApiError(404, 'resource_not_found', '找不到该文档代次的图片资源')
    resource, item = row
    if resource.media_type not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/bmp', 'image/tiff'}:
        raise ApiError(415, 'unsafe_resource_type', '不允许内联显示该资源类型')
    return resource, item
