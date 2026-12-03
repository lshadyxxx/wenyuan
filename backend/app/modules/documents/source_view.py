"""Hash-verified extraction previews pinned to one parsing attempt."""
from uuid import UUID
import anyio
from sqlalchemy import select
from app.core.errors import ApiError
from app.modules.documents.models import SourceFile
from app.modules.documents.queries import document_query
from app.modules.ingestion.models import ParsingAttempt, ParsingArtifact, ProcessingGeneration
from app.modules.ingestion.generations import read_saved
from app.processing.normalization.output import deserialize_output


async def source_view(db, file_id, version, generation_id, attempt_id, store, settings):
    row = (await db.execute(document_query().where(SourceFile.id == file_id))).one_or_none()
    if row is None:
        raise ApiError(404, 'source_file_not_found', '找不到该原文件')
    doc, source, _, _ = row
    if version != doc.sha256:
        raise ApiError(409, 'source_version_changed', '原件版本与预览不一致')
    if generation_id:
        generation = await db.scalar(select(ProcessingGeneration).where(
            ProcessingGeneration.id == generation_id, ProcessingGeneration.document_id == doc.id,
            ProcessingGeneration.status == 'completed'))
        if not generation or (attempt_id and attempt_id != generation.attempt_id):
            raise ApiError(404, 'source_view_not_found', '找不到该来源代次')
        attempt_id = generation.attempt_id
    chosen = attempt_id or doc.current_parsing_attempt_id
    attempt = await db.scalar(select(ParsingAttempt).where(ParsingAttempt.id == chosen, ParsingAttempt.document_id == doc.id)) if chosen else None
    if attempt is None:
        raise ApiError(404, 'source_view_not_found', '此原件尚无可核验的解析预览')
    artifacts = (await db.scalars(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt.id))).all()
    envelope = next((item for item in artifacts if item.name == '__parsed_output.json'), None)
    if envelope is None:
        raise ApiError(404, 'source_view_not_found', '此历史尝试未保存可核验的结构预览，请核对采用文字或下载原件')
    if envelope.size_bytes > min(settings.parser_max_expanded_bytes * 2, 128 * 1024 * 1024):
        raise ApiError(413, 'source_view_too_large', '解析预览超过读取上限，请下载原件核对')
    try:
        data = await anyio.to_thread.run_sync(read_saved, store, dict(bucket=envelope.bucket, key=envelope.object_key, size=envelope.size_bytes, sha256=envelope.sha256))
        output = await anyio.to_thread.run_sync(deserialize_output, data)
    except Exception:
        raise ApiError(503, 'source_view_integrity_failed', '解析预览暂不可读取或校验失败') from None
    manifest = None
    if 'source-manifest.json' in output.artifacts:
        try:
            from app.processing.normalization.result import validate_output_manifest
            checked = await anyio.to_thread.run_sync(lambda: validate_output_manifest(
                output, expected_original_sha256=doc.sha256, settings=settings))
            manifest = checked.model_dump(mode='json')
        except Exception:
            raise ApiError(409, 'source_manifest_invalid', '来源清单与原件不一致，不能用当前结构替代历史位置') from None
    by_name = {item.name: item for item in artifacts}
    resources = []
    for name, content in output.resources.items():
        item = by_name.get('files/' + name)
        if item is not None:
            import hashlib
            if item.size_bytes != len(content) or item.sha256 != hashlib.sha256(content).hexdigest():
                raise ApiError(409, 'source_manifest_invalid', '来源图片与冻结产物不一致')
            resources.append(dict(reference=name, url=f'/api/v1/documents/{doc.id}/artifacts/{item.id}', sha256=item.sha256, media_type=item.media_type))
    if sum(len(unit.text) for unit in output.units) > settings.parser_max_text_codepoints:
        raise ApiError(413, 'source_view_too_large', '解析预览文字超过上限，请下载原件核对')
    return dict(source_file_id=source.id, source_version=doc.sha256, document_id=doc.id,
        attempt_id=attempt.id, generation_id=generation_id, format=doc.format,
        current=attempt.id == doc.current_parsing_attempt_id,
        units=[dict(text=unit.text, locator=unit.locator.model_dump(exclude_none=True)) for unit in output.units],
        segments=[segment.model_dump(exclude_none=True) for segment in output.segments],
        diagnostics=[item.model_dump(exclude_none=True) for item in output.diagnostics],
        warnings=output.warnings, manifest=manifest, resources=resources)