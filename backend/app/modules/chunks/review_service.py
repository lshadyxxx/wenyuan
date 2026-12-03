"""Revision review transactions. Confirmation records are the handoff to step 06."""
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from app.modules.chunks.review import canonical_hash, check_report
from app.modules.chunks.contracts import CheckResponse, ConfirmResponse, ReviewResponse
from app.modules.chunks.models import Chunk, ChunkCheck, ChunkConfirmation, ChunkRevision, DraftSet
from app.modules.documents.models import Document, SourceFile, UploadBatch
from app.modules.ingestion.models import ProcessingGeneration
from app.modules.documents.lifecycle import lock_kb, visible_document_ids
from app.core.errors import ApiError
from app.modules.chunks.views import draft_chunk
from app.processing.normalization.source import valid_source_location
from app.processing.normalization.output import ParseSegment


MISSING_CONTENT_CODE = 'partial_parse_missing_content'


def missing_segments(generation):
    # The draft's own generation is authoritative; captions/chunk counts never
    # repair extraction failures, and a newer document generation is irrelevant.
    return deepcopy([segment for segment in (generation.diagnostics.get('segments', []) if generation else [])
                     if segment.get('status') == 'failed'])


def missing_content_label(segment):
    loc = segment['locator']
    kind = loc['kind']
    if kind == 'page':
        return f"第 {loc['page']} 页"
    if kind == 'sheet_row':
        return f"工作表「{loc['sheet']}」第 {loc['row']} 行"
    if kind == 'slide':
        return f"第 {loc['slide']} 张幻灯片（{'备注' if loc['part'] == 'notes' else '可见内容'}）"
    if kind == 'image':
        return f"资源「{loc['resource']}」"
    if kind == 'block':
        return f"第 {loc['block_index'] + 1} 块"
    if kind == 'line':
        return f"第 {loc['line_start']}–{loc['line_end']} 行"
    return f"JSON 路径 {loc['path']}"


def with_parse_evidence(report, generation):
    failed = missing_segments(generation)
    if not failed:
        return report
    report = deepcopy(report)
    report['missing_segments'] = failed
    report['parse_generation_id'] = str(generation.id)
    report['checks'].append({'code': MISSING_CONTENT_CODE, 'severity': 'warning',
        'message': '部分解析成功，缺失：' + '；'.join(missing_content_label(s) for s in failed)
                   + '。图片描述不能代替缺失正文；须明确接受缺失内容后仅确认成功部分。'})
    report['warning_count'] += 1
    if not report['blocker_count']:
        report['status'] = 'warnings'
    report['evidence_fingerprint'] = canonical_hash({
        'review_evidence': report['evidence_fingerprint'],
        'parse_generation_id': report['parse_generation_id'], 'missing_segments': failed})
    report['fingerprint'] = canonical_hash({
        'review_fingerprint': report['fingerprint'],
        'evidence_fingerprint': report['evidence_fingerprint'], 'checks': report['checks']})
    return report


async def document_gate(session, document_id):
    doc = await session.scalar(select(Document).where(Document.id == document_id, Document.id.in_(visible_document_ids())))
    if doc is None:
        raise ApiError(404, 'document_not_found', '找不到该文档')
    await lock_kb(session, doc.knowledge_base_id)
    doc = await session.scalar(select(Document).where(Document.id == document_id, Document.id.in_(visible_document_ids()))
        .with_for_update().execution_options(populate_existing=True))
    if doc is None:
        raise ApiError(404, 'document_not_found', '找不到该文档')
    return doc


async def chunk_gate(session, chunk_id):
    document_id = await session.scalar(select(Chunk.document_id).where(Chunk.id == chunk_id))
    if document_id is None:
        raise ApiError(404, 'chunk_not_found', '找不到该分块')
    doc = await document_gate(session, document_id)
    chunk = await session.scalar(select(Chunk).where(Chunk.id == chunk_id).with_for_update().execution_options(populate_existing=True))
    return doc, chunk


def editable(doc, chunk):
    if chunk.kind != 'child':
        raise ApiError(422, 'parent_read_only', '父级上下文只读，请操作子分块')
    if doc.current_draft_set_id != chunk.draft_set_id:
        raise ApiError(409, 'draft_set_changed', '当前草稿集合已变化；历史草稿仅供查看，请打开当前草稿')


def expected_head(chunk, revision_id, edit_version):
    if chunk.draft_revision_id != revision_id or chunk.edit_version != edit_version:
        raise ApiError(409, 'version_conflict', '分块已被其他操作更新；请读取最新修订后比较，当前输入仍可保留',
                       {'revision_id': str(chunk.draft_revision_id), 'edit_version': chunk.edit_version})


async def review_context(session, doc, draft_set_id):
    drafts = await session.get(DraftSet, draft_set_id)
    source = await session.scalar(select(SourceFile).where(SourceFile.id == drafts.source_file_id, SourceFile.document_id == doc.id))
    generation = await session.get(ProcessingGeneration, drafts.generation_id) if drafts.generation_id else None
    batch = await session.get(UploadBatch, doc.batch_id)
    config = generation.config_snapshot if generation else batch.config_snapshot['chunking']
    siblings = (await session.execute(select(Chunk.id, Chunk.seq, ChunkRevision.content).join(
        ChunkRevision, ChunkRevision.id == Chunk.draft_revision_id).where(Chunk.draft_set_id == draft_set_id,
        Chunk.kind == 'child').order_by(Chunk.seq))).all()
    return drafts, source, config, [(str(c), seq, body) for c, seq, body in siblings], generation


async def report_for(session, doc, chunk, revision, settings, context=None):
    drafts, source, config, siblings, generation = context or await review_context(session, doc, chunk.draft_set_id)
    target = config['child_size'] if config['parent_child_enabled'] else config['chunk_size']
    # Only this revision's own source locations are usable; never borrow another generation.
    valid_locations = [loc for loc in revision.source_locations if valid_source_location(loc, doc.page_count)]
    report = check_report(content=revision.content, source_locations=valid_locations,
        source_warnings=revision.warnings, source_available=source is not None, source_file_id=str(drafts.source_file_id),
        target_codepoints=target, review_version=1, sibling_bodies=[row for row in siblings if row[0] != str(chunk.id)], settings=settings)
    report = with_parse_evidence(report, generation)
    previous = await session.scalar(select(ChunkCheck).where(ChunkCheck.revision_id == revision.id,
        ChunkCheck.evidence_fingerprint == report['evidence_fingerprint'],
        ChunkCheck.config_fingerprint == report['config_fingerprint'], ChunkCheck.body_hash == report['body_hash'],
        ChunkCheck.rules_version == report['rules_version']).order_by(ChunkCheck.created_at.desc()).limit(1))
    if previous and previous.report == report:
        consumed = await session.scalar(select(ChunkConfirmation).where(ChunkConfirmation.check_id == previous.id))
        # Reverting model settings must create a new approval target, not reuse an obsolete confirmation.
        if consumed is None or consumed.version == chunk.confirmation_version:
            return previous
    record = ChunkCheck(id=uuid4(), revision_id=revision.id, body_hash=report['body_hash'],
        rules_version=report['rules_version'], config_fingerprint=report['config_fingerprint'],
        evidence_fingerprint=report['evidence_fingerprint'], report=report, created_at=datetime.now(UTC))
    session.add(record)
    await session.flush()
    return record


def serialize_check(record, missing=None):
    report = deepcopy(record.report)
    if missing:
        for issue in report['checks']:
            if issue['code'] == MISSING_CONTENT_CODE:
                issue['message'] = ('部分解析成功，缺失：' + '；'.join(missing_content_label(s) for s in missing)
                    + '。图片描述不能代替缺失正文；须明确接受缺失内容后仅确认成功部分。')
    return CheckResponse(id=record.id, revision_id=record.revision_id, created_at=record.created_at, **report)


async def project_chunk(session,doc,chunk,revision,settings):
    from app.modules.indexing.service import eligible_records
    eligible=bool(await session.run_sync(lambda sync:eligible_records(sync,[chunk.active_index_id],[doc.knowledge_base_id],settings))) if chunk.active_index_id else False
    from app.modules.indexing.service import projection_states
    states=await session.run_sync(lambda sync:projection_states(sync,[chunk],settings))
    result = draft_chunk((chunk,revision),eligible,states.get(chunk.id))
    drafts = await session.get(DraftSet, chunk.draft_set_id)
    generation = await session.get(ProcessingGeneration, drafts.generation_id) if drafts.generation_id else None
    from app.modules.chunks.locator_compat import legacy_docx_blocks, corrected_locations
    from app.modules.chunks.views import SourceLocation
    missing = missing_segments(generation)
    if await legacy_docx_blocks(session, doc, drafts):
        result.source_locations = [SourceLocation.model_validate(loc) for loc in
            corrected_locations([loc.model_dump() for loc in result.source_locations])]
        missing = corrected_locations(missing)
    result.missing_segments = [ParseSegment.model_validate(segment) for segment in missing]
    return result


async def inspect_chunk(session, doc, chunk, settings, context=None):
    revision = await session.get(ChunkRevision, chunk.draft_revision_id)
    report = await report_for(session, doc, chunk, revision, settings, context)
    projected = await project_chunk(session,doc,chunk,revision,settings)
    return ReviewResponse(chunk=projected, check=serialize_check(report, [s.model_dump() for s in projected.missing_segments]))


async def save_revision(session, doc, chunk, payload, settings):
    editable(doc, chunk)
    expected_head(chunk, payload.expected_revision_id, payload.expected_edit_version)
    old = await session.get(ChunkRevision, chunk.draft_revision_id)
    # Retrying a successful save with old version cannot silently create another revision.
    if payload.content != old.content:
        revision = ChunkRevision(id=uuid4(), chunk_id=chunk.id, revision=old.revision + 1, content=payload.content,
            context_header=old.context_header, source_start=old.source_start, source_end=old.source_end,
            source_locations=deepcopy(old.source_locations), warnings=list(old.warnings))
        session.add(revision)
        await session.flush()
        chunk.draft_revision_id = revision.id
        chunk.edit_version += 1
        await session.flush()
    return await inspect_chunk(session, doc, chunk, settings)


async def confirm_revision(session, doc, chunk, payload, settings, context=None):
    editable(doc, chunk)
    expected_head(chunk, payload.revision_id, payload.expected_edit_version)
    record = await session.get(ChunkCheck, payload.check_id)
    if record is None or record.revision_id != payload.revision_id:
        raise ApiError(409, 'check_stale', '检查报告不属于当前正文，请重新检查并查看结果')
    revision = await session.get(ChunkRevision, payload.revision_id)
    current = await report_for(session, doc, chunk, revision, settings, context)
    if current.id != record.id:
        raise ApiError(409, 'check_stale', '检查依据或模型限制配置已变化，请重新检查并查看结果')
    if record.report.get('missing_segments') and not payload.accept_missing_content:
        from app.modules.chunks.locator_compat import legacy_docx_blocks, corrected_locations
        missing = record.report['missing_segments']
        drafts = await session.get(DraftSet, chunk.draft_set_id)
        if await legacy_docx_blocks(session, doc, drafts):
            missing = corrected_locations(missing)
        raise ApiError(422, 'missing_content_not_accepted',
            '部分解析成功，不能整篇完整确认入库；缺失：'
            + '；'.join(missing_content_label(s) for s in missing)
            + '。请明确接受缺失内容后，仅确认成功部分入库。',
            {'missing_segments': missing})
    if record.report['blocker_count']:
        raise ApiError(422, 'review_blocked', '该修订存在阻断项，请修正后重新检查')
    required = {issue['code'] for issue in record.report['checks']
                if issue['severity'] == 'warning' and issue['code'] != MISSING_CONTENT_CODE}
    supplied = set(payload.accepted_warning_codes)
    if record.report.get('missing_segments'):
        supplied.discard(MISSING_CONTENT_CODE)
    if supplied != required:
        raise ApiError(422, 'warnings_not_accepted', '请逐项查看并明确接受本修订的全部警告', {'required_warning_codes': sorted(required)})
    # This reserved acceptance is recorded only after the strict explicit flag
    # passed the gate; the immutable check_id binds it to the missing list.
    if record.report.get('missing_segments'):
        required.add(MISSING_CONTENT_CODE)
    confirmation = await session.scalar(select(ChunkConfirmation).where(ChunkConfirmation.check_id == record.id))
    if confirmation is None:
        chunk.confirmation_version += 1
        confirmation = ChunkConfirmation(id=uuid4(), chunk_id=chunk.id, revision_id=revision.id, check_id=record.id,
            version=chunk.confirmation_version, accepted_warning_codes=sorted(required))
        session.add(confirmation)
        chunk.confirmed_revision_id = revision.id
        await session.flush()
    from app.modules.indexing.service import enqueue
    await session.run_sync(lambda sync: enqueue(sync, confirmation, settings))
    # Never touch enabled, draft head, or active_revision_id here.
    return ConfirmResponse(chunk=await project_chunk(session,doc,chunk,revision,settings), confirmation_id=confirmation.id,
                           confirmation_version=confirmation.version)
