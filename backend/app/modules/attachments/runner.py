"""Independent attachment state machine over existing parsers and task leases."""
import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import quote
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.errors import ApiError
from app.core.parsing_errors import ParserError
from app.modules.attachments.models import Attachment, AttachmentBatch, AttachmentAttempt, AttachmentGeneration, AttachmentArtifact
from app.modules.attachments.storage import read_verified
from app.modules.attachments.lifecycle import visible_attachment_ids
from app.modules.conversations.models import QASession
from app.modules.tasks.models import ProcessingTask, TaskStep
from app.modules.tasks.durable import _utc
from app.modules.ingestion.service import LeaseLost, schedule
from app.processing.engines.registry import get_engine
from app.processing.engines import ParserInput
from app.processing.engines.errors import public_error_message
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.normalization.result import artifact_metadata, validate_output_manifest
from app.processing.normalization.pipeline import process_result


class AttachmentRunner:
    def __init__(self, engine, settings, store, client=None):
        self.engine, self.settings, self.store, self.client = engine, settings, store, client

    def change(self, step_id, owner, epoch, callback):
        with Session(self.engine) as db, db.begin():
            sid = db.scalar(select(Attachment.session_id).join(ProcessingTask, ProcessingTask.attachment_id == Attachment.id).join(TaskStep, TaskStep.task_id == ProcessingTask.id).where(TaskStep.id == step_id))
            gate = db.scalar(select(QASession).where(QASession.id == sid, QASession.deleted_at.is_(None)).with_for_update())
            step = db.scalar(select(TaskStep).where(TaskStep.id == step_id).with_for_update())
            if gate is None or not step or step.status != 'running' or step.owner != owner or step.lease_epoch != epoch or _utc(step.lease_until) <= datetime.now(UTC):
                raise LeaseLost()
            task = db.get(ProcessingTask, step.task_id)
            item = db.scalar(select(Attachment).where(Attachment.id == task.attachment_id, Attachment.id.in_(visible_attachment_ids())))
            attempt = db.scalar(select(AttachmentAttempt).where(AttachmentAttempt.step_id == step.id))
            if not item or not attempt or item.current_attempt_id != attempt.id:
                raise LeaseLost()
            generation = db.scalar(select(AttachmentGeneration).where(AttachmentGeneration.attempt_id == attempt.id))
            result = callback(db, step, task, item, attempt, generation)
            from app.modules.tasks.progress import sync_terminal
            if step.status != 'running':
                sync_terminal(db, step, task)
            task.updated_at = item.updated_at = attempt.updated_at = datetime.now(UTC)
            return result

    def run(self, step_id, owner, epoch):
        try:
            self.run_inner(step_id, owner, epoch)
        except LeaseLost:
            return
        except Exception as error:
            if isinstance(error, ApiError) and error.status_code == 503:
                error = ParserError('parser_step_unavailable', '对象存储暂时不可用。', True)
            elif not isinstance(error, (ApiError, ParserError)):
                error = ParserError('parser_step_unavailable', '解析步骤暂时不可用。', True)
            self.fail(step_id, owner, epoch, error)

    def run_inner(self, step_id, owner, epoch):
        def prepare(db, step, task, item, attempt, generation):
            from app.processing.normalization.pipeline import PIPELINE_VERSION
            if generation.pipeline_version != PIPELINE_VERSION:
                raise ParserError('processing_version_changed', '处理版本已改变，请创建新尝试。')
            item.parse_status, generation.status = 'parsing', 'parsing'
            from app.modules.tasks.progress import begin
            begin(db, step, 'parse_local' if attempt.parser != 'mineru_cloud' else 'poll_provider')
            task.status, task.stage = 'running', 'parsing_attachment'
            return dict(aid=item.id, sid=item.session_id, id=attempt.id, gid=generation.id, filename=item.filename, format=item.format, parser=attempt.parser, bucket=item.bucket, object_key=item.object_key, size_bytes=item.size_bytes, source_hash=item.source_hash, snapshot=attempt.config_snapshot, phase=attempt.phase, remote_batch_id=attempt.remote_batch_id, upload_url=attempt.upload_url, result_url=attempt.result_url, deadline=attempt.wait_deadline, batch_id=item.batch_id)
        info = self.change(step_id, owner, epoch, prepare)
        mutate = lambda fn: self.change(step_id, owner, epoch, fn)
        source_data = read_verified(self.store, type('Source', (), info)())
        source = ParserInput(source_data, info['filename'], info['format'], info['snapshot'].get('page_count'), info['snapshot']['parser'].get('options', {}), info['snapshot'])
        with Session(self.engine) as db:
            saved = db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.attempt_id == info['id'], AttachmentArtifact.name == '__parsed_output.json'))
            envelope = read_verified(self.store, saved) if saved else None
        if envelope:
            output = deserialize_output(envelope)
        else:
            from app.integrations.models.vision import VisionClient
            parser = get_engine(info['parser'], self.settings, client=self.client, vision_client=VisionClient(self.settings))
            try:
                if not parser.supports(info['format']) or parser.check_available() is not None:
                    raise ParserError('parser_not_configured', '所选解析引擎尚未就绪。')
                if parser.kind == 'local':
                    parser.preserve_no_text_output = True
                    from app.processing.engines.local import parse_local
                    mutate(lambda db, st, t, i, a, g: setattr(a, 'phase', 'parsing_local'))
                    output = parse_local(parser, source, min(self.settings.parser_local_timeout_seconds, info['snapshot']['parser_runtime']['local_timeout_seconds']))
                    if info['format'] == 'markdown':
                        output = self.bind_batch(output, info)
                else:
                    if parser.client is None:
                        from app.integrations.mineru import MinerUClient
                        parser.client = MinerUClient(self.settings)
                    output = self.remote(info, source, parser, mutate, step_id, owner, epoch)
                    if output is None:
                        return
            finally:
                if parser.kind == 'remote' and self.client is None and getattr(parser, 'client', None) is not None:
                    close = getattr(parser.client, 'close', None)
                    if close:
                        close()
            if (len(output.markdown) > self.settings.parser_max_text_codepoints
                    or len(output.files) > self.settings.parser_max_archive_files
                    or sum(map(len, output.files.values())) > self.settings.parser_max_expanded_bytes
                    or len(output.raw_artifact.data) > self.settings.parser_max_zip_bytes):
                raise ParserError('archive_budget_exceeded', '解析产物超出处理上限。')
            reserved = {'__parsed_output.json', '__context.json', output.raw_artifact.name}
            if reserved.intersection(output.files):
                raise ParserError('artifact_identity_conflict', '解析资源使用了保留产物名。')
            validate_output_manifest(output, original_data=source_data, expected_original_sha256=info['source_hash'], settings=self.settings)
            self.artifact(info, output.raw_artifact.name, output.raw_artifact.data, 'parser_raw', output.raw_artifact.media_type, step_id, owner, epoch)
            self.artifact(info, '__parsed_output.json', serialize_output(output), 'parsed_output', 'application/json', step_id, owner, epoch)
        mutate(lambda db, st, t, i, a, g: setattr(a, 'phase', 'result_available'))
        self.build(info, output, step_id, owner, epoch)

    def bind_batch(self, output, info):
        from app.processing.engines.batch_resources import bind_batch_resources
        with Session(self.engine) as db:
            batch = db.get(AttachmentBatch, info['batch_id'])
            ids = [UUID(row['attachment']['id']) for row in batch.results if row.get('attachment')] if batch else []
            rows = db.scalars(select(Attachment).where(Attachment.id.in_(ids), Attachment.session_id == info['sid'], Attachment.id.in_(visible_attachment_ids()), Attachment.format.in_(['png', 'jpg', 'gif', 'bmp', 'tiff', 'webp']))).all()
            files = [dict(filename=r.filename, source_size=r.size_bytes, source_hash=r.source_hash, bucket=r.bucket, key=r.object_key) for r in rows]
        def read(item):
            raw = type('Original', (), {**item, 'object_key': item['key'], 'size_bytes': item['source_size']})()
            try:
                return read_verified(self.store, raw)
            except ApiError as error:
                raise ParserError('source_integrity_failed', '同批图片原件校验失败。') from error
        return bind_batch_resources(output, files, read, self.settings)

    def remote(self, info, source, parser, mutate, step_id, owner, epoch):
        phase = info['phase']
        if phase in {'submitting', 'submission_unknown'}:
            raise ParserError('submission_outcome_unknown', '远端创建结果不明，需人工核对。')
        if phase in {'uploading', 'upload_unknown'}:
            raise ParserError('upload_outcome_unknown', '远端上传结果不明，仅可恢复查询已知任务。')
        if phase == 'preparing':
            mutate(lambda db, st, t, i, a, g: setattr(a, 'phase', 'submitting'))
            remote_id, url = parser.create(info['id'], info['filename'], source.options.get('mineru_mode'))
            def prepared(db, st, t, i, a, g):
                a.remote_batch_id, a.upload_url, a.phase = remote_id, url, 'prepared'
            mutate(prepared)
            info.update(remote_batch_id=remote_id, upload_url=url)
            phase = 'prepared'
        if phase == 'prepared':
            mutate(lambda db, st, t, i, a, g: setattr(a, 'phase', 'uploading'))
            parser.upload(info['upload_url'], source.content)
            def uploaded(db, st, t, i, a, g):
                a.phase, a.upload_url = 'waiting', None
                a.wait_started_at = datetime.now(UTC)
                a.wait_deadline = a.wait_started_at + timedelta(seconds=self.settings.mineru_wait_seconds)
                t.status, t.stage = 'waiting_parser', 'waiting_attachment_provider'
                schedule(db, st, self.settings.mineru_poll_seconds)
            mutate(uploaded)
            return None
        if phase == 'waiting':
            if info['deadline'] and _utc(info['deadline']) <= datetime.now(UTC):
                raise ParserError('parser_wait_timeout', '等待解析超时，可继续查询原任务。')
            identity = UUID(info['snapshot'].get('remote_attempt_id', str(info['id'])))
            status = parser.poll(info['remote_batch_id'], identity, info['filename'])
            if status['state'] == 'failed':
                raise ParserError('provider_parse_failed', '供应商解析失败。')
            if status['state'] != 'done':
                def waiting(db, st, t, i, a, g):
                    a.remote_state = status['state']
                    t.status, t.stage = 'waiting_parser', 'waiting_attachment_provider'
                    schedule(db, st, self.settings.mineru_poll_seconds)
                mutate(waiting)
                return None
            url = status.get('full_zip_url')
            if not isinstance(url, str) or not 1 <= len(url) <= 16000:
                raise ParserError('provider_missing_artifact', '没有可获取的完整解析产物。')
            def available(db, st, t, i, a, g):
                a.phase, a.result_url, a.remote_state = 'result_available', url, 'done'
            mutate(available)
            info['result_url'] = url
            phase = 'result_available'
        if phase != 'result_available':
            raise ParserError('parser_step_unavailable', '解析阶段不支持自动恢复。')
        with Session(self.engine) as db:
            raw = db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.attempt_id == info['id'], AttachmentArtifact.name == '__raw_result.zip'))
            data = read_verified(self.store, raw) if raw else None
        if data is None:
            data = parser.download(info['result_url'])
            self.artifact(info, '__raw_result.zip', data, 'parser_raw', 'application/zip', step_id, owner, epoch)
        return parser.to_output(data, source)

    def artifact(self, info, name, data, kind, media, step_id, owner, epoch):
        from app.processing.normalization.result import safe_name
        safe_name(name)
        digest = hashlib.sha256(data).hexdigest()
        def write(db, step, task, item, attempt, generation):
            old = db.scalar(select(AttachmentArtifact).where(AttachmentArtifact.attempt_id == attempt.id, AttachmentArtifact.name == name))
            if old:
                if old.sha256 != digest or old.size_bytes != len(data):
                    raise ParserError('artifact_identity_conflict', '拒绝覆盖不同的历史产物。')
                read_verified(self.store, old)
                return
            key = f'attachments/{item.session_id}/{item.id}/{attempt.id}/{hashlib.sha256(name.encode()).hexdigest()}/{digest}'
            self.store.put_artifact(key, BytesIO(data), len(data), media)
            db.add(AttachmentArtifact(id=uuid4(), attachment_id=item.id, attempt_id=attempt.id, generation_id=generation.id, name=name, kind=kind, media_type=media, bucket=item.bucket, object_key=key, size_bytes=len(data), sha256=digest))
        self.change(step_id, owner, epoch, write)

    def build(self, info, output, step_id, owner, epoch):
        from app.processing.normalization.pipeline import image_targets
        body = output.markdown
        for start, end, _, _ in reversed(image_targets(body)):
            body = body[:start] + body[end:]
        no_text = not body.strip() and not any(s.status == 'failed' for s in output.segments)
        if not body.strip() and not no_text:
            failed = next(s for s in output.segments if s.status == 'failed')
            raise ParserError(failed.error_code or 'recognition_failed', '没有可用识别文字。', True)
        base = f'/api/v1/sessions/{info["sid"]}/attachments/{info["aid"]}/resources/'
        query = f'?version={info["source_hash"]}&attempt_id={info["id"]}&generation_id={info["gid"]}'
        result = dict(markdown='', locations=[], resources=[]) if no_text else process_result(output, info['snapshot'].get('page_count'), self.settings, lambda name: base + quote(name, safe='/') + query)
        missing = [s.model_dump(mode='json', exclude_none=True) for s in output.segments if s.status == 'failed' or s.provider_status == 'unverified']
        limitations = sorted(set([*output.warnings, *[d.code for d in output.diagnostics if d.severity != 'info']]))
        if not no_text and (not result['locations'] or any(v.get('partial') for v in result['locations'])):
            limitations.append('source_location_incomplete')
        coverage = dict(complete=not missing and not limitations and not no_text, total_units=len(output.segments), available_units=0 if no_text else sum(s.status == 'ok' and s.provider_status != 'unverified' for s in output.segments), missing=missing, limitations=limitations)
        status = 'no_text_content' if no_text else 'partially_ready' if missing or limitations else 'ready'
        diagnostics = [d.model_dump(mode='json', exclude_none=True) for d in output.diagnostics]
        manifest = validate_output_manifest(output, expected_original_sha256=info['source_hash'], settings=self.settings)
        for resource in result['resources']:
            name = resource.get('name')
            if name in output.resources:
                resource['sha256'] = hashlib.sha256(output.resources[name]).hexdigest()
                resource['media_type'] = artifact_metadata(name, output.resources[name])[1]
        bundle = dict(text=result['markdown'], content_hash=hashlib.sha256(result['markdown'].encode()).hexdigest(), locations=result['locations'], units=[u.model_dump(mode='json', exclude_none=True) for u in output.units], segments=[s.model_dump(mode='json', exclude_none=True) for s in output.segments], diagnostics=diagnostics, resources=result['resources'], manifest=manifest.model_dump(mode='json') if manifest else None)
        for name, data in output.files.items():
            kind, media, _ = artifact_metadata(name, data)
            self.artifact(info, name, data, 'resource' if name in output.resources else kind, media, step_id, owner, epoch)
        self.artifact(info, '__context.json', json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode(), 'context', 'application/json', step_id, owner, epoch)
        def publish(db, step, task, item, attempt, generation):
            # Publication is fenced; immutable generations are never overwritten on retry.
            generation.status, generation.coverage, generation.diagnostics = status, coverage, diagnostics
            generation.completed_at = datetime.now(UTC)
            item.parse_status, item.coverage, item.diagnostics, item.error = status, coverage, diagnostics, {}
            attempt.phase = 'completed'
            from app.modules.tasks.progress import end
            end(db, step, 'parse_local' if attempt.parser != 'mineru_cloud' else 'poll_provider', {'source_bytes': item.size_bytes, 'saved_artifacts': len(output.files) + 3})
            task.status, task.stage = 'completed', 'attachment_' + status
            task.error_code = task.error_message = None
            step.status, step.owner, step.lease_until = 'completed', None, None
        self.change(step_id, owner, epoch, publish)

    def fail(self, step_id, owner, epoch, error):
        from app.modules.tasks.progress import failure
        from app.modules.tasks.progress import safe_error
        code = 'source_integrity_failed' if isinstance(error, ApiError) else safe_error(error.code) if isinstance(error, ParserError) else 'parser_step_unavailable'
        def fail(db, step, task, item, attempt, generation):
            nonlocal code
            if attempt.phase in {'submitting', 'submission_unknown'}:
                attempt.phase, code = 'submission_unknown', 'submission_outcome_unknown'
            elif attempt.phase in {'uploading', 'upload_unknown'}:
                attempt.phase, code = 'upload_unknown', 'upload_outcome_unknown'
            elif isinstance(error, ParserError) and error.retryable and attempt.retry_count < self.settings.parser_retry_limit:
                attempt.retry_count += 1
                schedule(db, step, min(5 * 2 ** (attempt.retry_count - 1), 60))
                task.status, task.stage = 'queued', 'retrying_attachment'
                return
            value = dict(code=code, message=public_error_message(code))
            item.parse_status, item.error = 'failed', value
            generation.status, generation.error = 'failed', value
            attempt.error = value
            task.status, task.stage, task.error_code, task.error_message = 'failed', code, code, value['message']
            step.status, step.owner, step.lease_until = 'paused', None, None
            failure(db, step, code, paused=True)
        try:
            self.change(step_id, owner, epoch, fail)
        except LeaseLost:
            pass
