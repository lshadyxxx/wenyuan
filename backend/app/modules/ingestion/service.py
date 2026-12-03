"""Database-fenced, short parser steps; no worker waits for a remote job."""
import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.documents.models import Document, SourceFile
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.ingestion.models import ParsingArtifact, ParsingAttempt
from app.modules.tasks.models import ProcessingTask, TaskOutbox, TaskStep
from app.core.parsing_errors import ParserError
from app.processing.engines.errors import public_error_message
from app.processing.engines.registry import get_engine, parser_route
from app.integrations.models.vision import VisionClient
from app.processing.engines import ParserInput
from app.processing.normalization.output import serialize_output
from app.processing.normalization.result import artifact_metadata
from app.modules.tasks.durable import _utc


class LeaseLost(Exception):
    pass


def locked(session, step_id, owner, epoch):
    step = session.scalar(select(TaskStep).where(TaskStep.id == step_id).with_for_update())
    if not step or step.status != 'running' or step.owner != owner or step.lease_epoch != epoch or _utc(step.lease_until) <= datetime.now(UTC):
        raise LeaseLost()
    task = session.get(ProcessingTask, step.task_id)
    from app.modules.documents.lifecycle import visible_document_ids
    if session.scalar(select(Document.id).where(Document.id == task.document_id, Document.id.in_(visible_document_ids()))) is None:
        raise LeaseLost()
    return step, task


def schedule(session, step, delay=0):
    latest = session.scalar(select(func.max(TaskOutbox.dispatch_no)).where(TaskOutbox.step_id == step.id))
    session.add(TaskOutbox(id=uuid4(), step_id=step.id, dispatch_no=(latest + 1 if latest is not None else 0),
        available_at=datetime.now(UTC) + timedelta(seconds=delay)))
    step.status, step.owner, step.lease_until = 'pending', None, None


def enqueue_parser(session, task):
    step = session.scalar(select(TaskStep).where(TaskStep.task_id == task.id, TaskStep.kind == 'parse_document'))
    if step is None:
        step = TaskStep(id=uuid4(),task_id=task.id,kind='parse_document',status='pending')
        session.add(step)
        session.flush()
        schedule(session,step)
    return step


def attempt_for_step(session, step):
    """Resolve execution evidence, never choose an arbitrary attempt for a task."""
    from app.modules.ingestion.models import ProcessingGeneration
    generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
    if generation is not None:
        return session.get(ParsingAttempt, generation.attempt_id)
    if step.kind.startswith('parse_attempt:'):
        return session.scalar(select(ParsingAttempt).where(
            ParsingAttempt.id == UUID(step.kind.split(':', 1)[1]),
            ParsingAttempt.task_id == step.task_id, ParsingAttempt.step_id == step.id))
    # The original parse_document and pre-migration single-attempt data stay sequence 1.
    if step.kind in {'parse_document', 'accept_source'}:
        return session.scalar(select(ParsingAttempt).where(
            ParsingAttempt.task_id == step.task_id, ParsingAttempt.sequence == 1))
    legacy = session.scalars(select(ParsingAttempt).where(ParsingAttempt.task_id == step.task_id).limit(2)).all()
    return legacy[0] if len(legacy) == 1 else None


def attempt_snapshot(snapshot, parser, settings):
    runtime = {
        'adapter_version': getattr(parser, 'adapter_version', parser.name + '-v1'),
        'max_zip_bytes': settings.parser_max_zip_bytes,
        'max_expanded_bytes': settings.parser_max_expanded_bytes,
        'max_archive_files': settings.parser_max_archive_files,
        'max_text_codepoints': settings.parser_max_text_codepoints,
    }
    if parser.kind == 'local':
        runtime['local_timeout_seconds'] = settings.parser_local_timeout_seconds
    else:
        runtime['max_pages'] = settings.mineru_max_pages
        route = snapshot.get('parser') or {}
        if parser.name == 'mineru_cloud' and route.get('format') in {'png', 'jpg'}:
            from app.processing.engines.mineru.figure_ocr import policy
            runtime['figure_ocr'] = policy(settings)
    effective = {**snapshot, 'parser_runtime': runtime}
    digest = hashlib.sha256(json.dumps(effective,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return effective, digest


class ParserRunner:
    def __init__(self, engine, settings, store, client=None):
        self.engine,self.settings,self.store,self.client = engine,settings,store,client

    def _change(self, step_id, owner, epoch, callback):
        with Session(self.engine) as session, session.begin():
            step, task = locked(session,step_id,owner,epoch)
            attempt = attempt_for_step(session, step)
            doc = session.get(Document, task.document_id)
            if attempt and doc.current_parsing_attempt_id and doc.current_parsing_attempt_id != attempt.id:
                raise LeaseLost()
            result = callback(session,step,task,attempt)
            from app.modules.tasks.progress import bind, sync_terminal
            attempt = attempt_for_step(session, step)
            bind(session, step, attempt)
            if step.status != 'running':
                sync_terminal(session, step, task)
            task.updated_at = datetime.now(UTC)
            if attempt:
                attempt.updated_at = task.updated_at
            return result

    @contextmanager
    def stage(self, step_id, owner, epoch, name):
        from app.modules.tasks.progress import begin, end, checkpoint
        def starting(s, st, t, a):
            begin(s, st, name)
            t.stage = name
        self._change(step_id, owner, epoch, starting)
        counts = {}
        try:
            yield counts
        except Exception:
            try:
                self._change(step_id, owner, epoch, lambda s, st, t, a: checkpoint(s, st, name, counts))
            except LeaseLost:
                pass
            raise
        self._change(step_id, owner, epoch, lambda s, st, t, a: end(s, st, name, counts))

    def run(self, step_id, owner, epoch):
        try:
            self._run(step_id,owner,epoch)
        except LeaseLost:
            return
        except ParserError as error:
            self._failure(step_id,owner,epoch,error)
        except Exception:
            self._failure(step_id,owner,epoch,ParserError('parser_step_unavailable','解析步骤暂时失败，已保留原文与已取得的任务关联',True))

    def _run(self, step_id, owner, epoch):
        with Session(self.engine) as session:
            step = session.get(TaskStep,step_id)
            rebuilding = step is not None and step.kind.startswith('reprocess:')
        if rebuilding:
            from app.modules.ingestion.generations import run_saved
            run_saved(self,step_id,owner,epoch)
            return
        def prepare(session,step,task,attempt):
            doc = session.get(Document,task.document_id)
            kb = session.get(KnowledgeBase,doc.knowledge_base_id)
            if not kb or kb.deleted_at is not None:
                raise ParserError('document_unavailable','原文所属知识库不可用')
            route = parser_route(attempt.config_snapshot if attempt else (doc.config_snapshot or task.config_snapshot), doc.format)
            parser_name = attempt.parser if attempt else route['engine']
            parser = get_engine(parser_name, self.settings, client=self.client, vision_client=VisionClient(self.settings))
            if attempt is None:
                snapshot, fingerprint = attempt_snapshot(doc.config_snapshot or task.config_snapshot, parser, self.settings)
                attempt = ParsingAttempt(id=uuid4(),task_id=task.id,document_id=doc.id,parser=parser.name,step_id=step.id,
                    config_snapshot=snapshot,config_fingerprint=fingerprint)
                session.add(attempt)
                session.flush()
            if attempt.step_id is None:
                attempt.step_id = step.id
            doc.current_parsing_attempt_id = attempt.id
            if attempt.sequence > 1:
                task.config_snapshot, task.config_fingerprint = attempt.config_snapshot, attempt.config_fingerprint
            source = session.scalar(select(SourceFile).where(SourceFile.document_id == doc.id))
            return dict(id=attempt.id,document_id=doc.id,phase=attempt.phase,batch_id=attempt.remote_batch_id,
                upload_url=attempt.upload_url,result_url=attempt.result_url,filename=doc.filename,
                page_count=doc.page_count,source_size=doc.size_bytes,source_hash=doc.sha256,
                bucket=source.bucket,key=source.object_key,mode=route.get('options', {}).get('mineru_mode', attempt.config_snapshot.get('mineru_mode')),
                parser=attempt.parser,format=doc.format,options=route.get('options', {}),snapshot=attempt.config_snapshot,
                upload_batch_id=doc.batch_id,
                deadline=attempt.wait_deadline)
        info = self._change(step_id,owner,epoch,prepare)
        parser = get_engine(info['parser'], self.settings, client=self.client, vision_client=VisionClient(self.settings))
        if not parser.supports(info['format']):
            raise ParserError('unsupported_parser_format','所选引擎不支持该格式')
        # Replaying saved results does not require live dependencies or credentials.
        if info['phase'] not in {'result_available', 'completed'}:
            if parser.check_available() is not None:
                raise ParserError('parser_not_configured','所选引擎尚未就绪')
        if parser.kind == 'local':
            self._run_local(step_id, owner, epoch, info, parser)
        else:
            if parser.client is None:
                from app.integrations.mineru import MinerUClient
                parser.client = MinerUClient(self.settings)
            self._run_remote(step_id, owner, epoch, info, parser)

    def _read_source(self, info):
        body = self.store.open(info['bucket'], info['key'], 0, info['source_size'])
        try:
            content = body.read(info['source_size'] + 1)
        finally:
            body.close(); body.release_conn()
        if len(content) != info['source_size'] or hashlib.sha256(content).hexdigest() != info['source_hash']:
            raise ParserError('source_integrity_failed','原文件读取不完整或校验失败')
        return content

    def _read_batch_resource(self, info):
        from minio.error import S3Error
        from urllib3.exceptions import HTTPError
        try:
            return self._read_source(info)
        except (S3Error, HTTPError):
            # An unavailable optional original is a diagnostic, never an OCR
            # failure or a reason to discard the already parsed Markdown body.
            return b''

    def _parser_input(self, info):
        # Read immutable original bytes only when structural conversion needs
        # them. Historical PDF replay keeps its existing ZIP-only behavior.
        content = self._read_source(info) if info['format'] != 'pdf' else b''
        return ParserInput(content, info['filename'], info['format'], info['page_count'],
            info['options'], info['snapshot'])

    def _run_local(self, step_id, owner, epoch, info, parser):
        from app.processing.engines.local import parse_local
        from app.modules.ingestion.generations import build_generation, read_saved, saved_output_artifact, saved_output
        # The envelope is also written before processing: storage/normalization
        # retries must replay the acquired evidence rather than parse again.
        with Session(self.engine) as session:
            saved = saved_output_artifact(session, info['id'], info['parser'])
            item = dict(bucket=saved.bucket, key=saved.object_key, size=saved.size_bytes, sha256=saved.sha256) if saved else None
        if item:
            with self.stage(step_id, owner, epoch, 'read_saved_result') as counts:
                data = read_saved(self.store, item)
                counts['artifact_bytes'] = len(data)
                output = saved_output(data, '__parsed_output.json', None, self.settings)
        else:
            self._change(step_id,owner,epoch,lambda s,st,t,a: setattr(a,'phase','parsing_local'))
            with self.stage(step_id, owner, epoch, 'parse_local') as counts:
                content = self._read_source(info)
                counts.update(source_bytes=len(content), received_files=1)
                source = ParserInput(content, info['filename'], info['format'], info['page_count'], info['options'], info['snapshot'])
                timeout = min(self.settings.parser_local_timeout_seconds,
                    info['snapshot']['parser_runtime']['local_timeout_seconds'])
                retry = info['snapshot'].get('pdf_page_retry')
                if retry and info['parser'] == 'builtin' and info['format'] == 'pdf':
                    from app.processing.engines.builtin.pdf import FailedPageRetry
                    previous = self._retry_page_output(step_id, owner, epoch, retry)
                    parser = FailedPageRetry(self.settings, previous, retry['pages'], parser.vision_client)
                output = parse_local(parser, source, timeout)
                if info['format'] == 'markdown':
                    from app.processing.engines.batch_resources import bind_batch_resources
                    with Session(self.engine) as session:
                        rows = session.execute(select(Document, SourceFile).join(
                            SourceFile, SourceFile.document_id == Document.id).where(
                            Document.batch_id == info['upload_batch_id'],
                            Document.deleted_at.is_(None), Document.format.in_(['png', 'jpg']))).all()
                        files = [dict(filename=doc.filename, source_size=doc.size_bytes,
                            source_hash=doc.sha256, bucket=original.bucket, key=original.object_key)
                            for doc, original in rows]
                    output = bind_batch_resources(output, files, self._read_batch_resource, self.settings)
            # Persist exact raw bytes and the common replay envelope.
            self._artifact(step_id,owner,epoch,info,output.raw_artifact.name,output.raw_artifact.data,kind='parser_raw',media=output.raw_artifact.media_type)
            self._artifact(step_id,owner,epoch,info,'__parsed_output.json',serialize_output(output),'parsed_output','application/json')
        self._change(step_id,owner,epoch,lambda s,st,t,a: setattr(a,'phase','result_available'))
        build_generation(self,step_id,owner,epoch,info,output)

    def _retry_page_output(self, step_id, owner, epoch, retry):
        from app.modules.ingestion.generations import read_saved, saved_output, saved_output_artifact, saved_raw_artifact
        def lookup(session, step, task, attempt):
            previous = session.get(ParsingAttempt, attempt.previous_attempt_id)
            from app.modules.ingestion.models import ProcessingGeneration
            generation = session.get(ProcessingGeneration, UUID(retry['generation_id']))
            if (not previous or str(previous.id) != retry['attempt_id'] or previous.document_id != task.document_id
                    or previous.parser != 'builtin' or not generation or generation.attempt_id != previous.id
                    or generation.status != 'completed'):
                raise ParserError('invalid_layout', '失败页重试的历史结果关联无效')
            items = [saved_output_artifact(session, previous.id, previous.parser), saved_raw_artifact(session, previous.id, previous.parser)]
            if not all(items):
                raise ParserError('saved_artifact_missing', '找不到可复用的历史页结果')
            return [dict(bucket=a.bucket, key=a.object_key, size=a.size_bytes, sha256=a.sha256) for a in items]
        envelope, raw = self._change(step_id, owner, epoch, lookup)
        output = saved_output(read_saved(self.store, envelope), '__parsed_output.json', None, self.settings)
        if read_saved(self.store, raw) != output.raw_artifact.data:
            raise ParserError('artifact_integrity_failed', '历史原始产物与解析产出不匹配')
        return output

    def _run_remote(self, step_id, owner, epoch, info, parser):
        if info['format'] == 'pdf' and (type(info['page_count']) is not int or info['page_count'] > self.settings.mineru_max_pages):
            raise ParserError('unsupported_parser_format','PDF 页数超出此路径限制')
        phase = info['phase']
        if phase == 'preparing':
            def submitting(session,step,task,attempt):
                attempt.phase,task.stage = 'submitting','submitting_parser'
            self._change(step_id,owner,epoch,submitting)
            # A failed or interrupted POST may have created a remote task. Never auto-submit it twice.
            with self.stage(step_id, owner, epoch, 'submit_provider'):
                batch_id,url = parser.create(info['id'],info['filename'],info['mode'])
            def submitted(session,step,task,attempt):
                attempt.remote_batch_id,attempt.upload_url,attempt.phase = batch_id,url,'prepared'
                task.stage = 'uploading_to_parser'
            self._change(step_id,owner,epoch,submitted)
            info.update(batch_id=batch_id,upload_url=url)
            phase = 'prepared'
        if phase in {'submitting','submission_unknown'}:
            raise ParserError('submission_outcome_unknown','远端提交结果不明，已暂停；请核对供应商任务，不会自动重复提交')
        if phase in {'uploading','upload_unknown'}:
            raise ParserError('upload_outcome_unknown','文件上传结果不明，已保留远端任务；请核对后继续查询，不会重新上传')
        if phase == 'verify_upload':
            with self.stage(step_id, owner, epoch, 'verify_provider_upload'):
                item = parser.poll(info['batch_id'], info['id'], info['filename'])
                if item['state'] == 'failed':
                    raise ParserError('provider_parse_failed', public_error_message('provider_parse_failed'))
                if item['state'] == 'waiting-file':
                    if not parser.valid_upload_link(info['upload_url']):
                        raise ParserError('upload_link_expired', public_error_message('upload_link_expired'))
                    # Do not persist prepared: a redelivery must check the remote state again.
                    phase = 'prepared'
            if phase != 'prepared':
                def resume_wait(session, step, task, attempt):
                    now = datetime.now(UTC)
                    attempt.phase, attempt.remote_state = 'waiting', item['state']
                    attempt.wait_started_at = attempt.wait_started_at or now
                    attempt.wait_deadline = now + timedelta(seconds=self.settings.mineru_wait_seconds)
                    attempt.wait_windows = [*attempt.wait_windows, {'started_at':now.isoformat(),'deadline':attempt.wait_deadline.isoformat()}]
                    task.status, task.stage = 'waiting_parser', 'waiting_provider'
                    task.error_code, task.error_message = None, None
                    schedule(session, step)
                self._change(step_id, owner, epoch, resume_wait)
                return
        if phase == 'prepared':
            content = self._read_source(info)
            self._change(step_id,owner,epoch,lambda s,st,t,a: setattr(a,'phase','uploading'))
            with self.stage(step_id, owner, epoch, 'upload_provider') as counts:
                parser.upload(info['upload_url'],content)
                counts.update(source_bytes=len(content), received_files=1)
            def uploaded(session,step,task,attempt):
                now = datetime.now(UTC)
                attempt.phase,attempt.upload_url = 'waiting',None
                attempt.wait_started_at,attempt.wait_deadline = now,now+timedelta(seconds=self.settings.mineru_wait_seconds)
                attempt.wait_windows = [{'started_at':now.isoformat(),'deadline':attempt.wait_deadline.isoformat()}]
                task.status,task.stage = 'waiting_parser','waiting_provider'
                task.error_code,task.error_message = None,None
                schedule(session,step,self.settings.mineru_poll_seconds)
            self._change(step_id,owner,epoch,uploaded)
            return
        if phase == 'waiting':
            if info['deadline'] and _utc(info['deadline']) <= datetime.now(UTC):
                raise ParserError('parser_wait_timeout','等待解析超时；可继续查询原任务，不会重新上传')
            with self.stage(step_id, owner, epoch, 'poll_provider') as counts:
                item = parser.poll(info['batch_id'],info['id'],info['filename'])
                progress = item.get('extract_progress', {})
                count, total = progress.get('extracted_pages'), progress.get('total_pages')
                if type(count) is int and type(total) is int and total == info['page_count'] and 0 <= count <= total:
                    counts.update(extracted_pages=count, total_pages=total)
                if item['state'] == 'failed':
                    raise ParserError('provider_parse_failed','MinerU 报告解析失败，请在供应商侧核对任务后处理')
            if item['state'] != 'done':
                def waiting(session,step,task,attempt):
                    attempt.remote_state = item['state']
                    progress = item.get('extract_progress',{})
                    count,total = progress.get('extracted_pages'),progress.get('total_pages')
                    if type(count) is int and type(total) is int and total == info['page_count'] and 0 <= count <= total:
                        task.parsed_pages = count
                    task.status,task.stage = 'waiting_parser','waiting_provider'
                    task.error_code,task.error_message = None,None
                    schedule(session,step,self.settings.mineru_poll_seconds)
                self._change(step_id,owner,epoch,waiting)
                return
            url = item.get('full_zip_url')
            if not isinstance(url,str) or not 1 <= len(url) <= 16000:
                raise ParserError('provider_missing_artifact','解析已结束，但没有可获取的完整产物 ZIP')
            def completed(session,step,task,attempt):
                attempt.remote_state,attempt.result_url,attempt.phase = 'done',url,'result_available'
                task.stage = 'downloading_artifacts'
            self._change(step_id,owner,epoch,completed)
            info['result_url'] = url
            phase = 'result_available'
        if phase == 'result_available':
            self._build_drafts(step_id,owner,epoch,info,parser)

    def _artifact(self, step_id,owner,epoch,info,name,data,kind=None,media=None):
        digest = hashlib.sha256(data).hexdigest()
        def lookup(session,step,task,attempt):
            row = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt.id,ParsingArtifact.name == name))
            if row and (row.sha256 != digest or row.size_bytes != len(data)):
                raise ParserError('artifact_identity_conflict','同名产物内容已变化，拒绝覆写已保存证据')
            return row.id if row else None
        existing = self._change(step_id,owner,epoch,lookup)
        if existing:
            return existing
        name_digest = hashlib.sha256(name.encode('utf-8')).hexdigest()
        key = f'parsing/{info["id"]}/{name_digest}/{digest}'
        inferred_kind,inferred_media,_ = artifact_metadata(name,data)
        self.store.put_artifact(key,BytesIO(data),len(data),media or inferred_media)
        artifact_id = uuid4()
        def save(session,step,task,attempt):
            session.add(ParsingArtifact(id=artifact_id,attempt_id=attempt.id,name=name,kind=kind or inferred_kind,
                media_type=media or inferred_media,bucket=self.settings.minio_bucket,object_key=key,size_bytes=len(data),sha256=digest))
        self._change(step_id,owner,epoch,save)
        return artifact_id

    def _build_drafts(self,step_id,owner,epoch,info,parser):
        from app.modules.ingestion.generations import build_generation, read_saved, saved_output
        with Session(self.engine) as session:
            envelope = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == info['id'],
                ParsingArtifact.name == '__parsed_output.json'))
            item = dict(bucket=envelope.bucket, key=envelope.object_key, size=envelope.size_bytes, sha256=envelope.sha256) if envelope else None
        if item:
            with self.stage(step_id, owner, epoch, 'read_saved_result') as counts:
                data = read_saved(self.store, item)
                counts['artifact_bytes'] = len(data)
            build_generation(self,step_id,owner,epoch,info,saved_output(data, '__parsed_output.json', None, self.settings))
            return
        with Session(self.engine) as session:
            raw = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == info['id'],ParsingArtifact.name == '__raw_result.zip'))
            saved = (raw.bucket,raw.object_key,raw.size_bytes,raw.sha256) if raw else None
        if saved:
            with self.stage(step_id, owner, epoch, 'read_saved_result') as counts:
                body = self.store.open(*saved[:2],0,saved[2])
                try:
                    data = body.read(saved[2]+1)
                finally:
                    body.close(); body.release_conn()
                if len(data) != saved[2] or hashlib.sha256(data).hexdigest() != saved[3]:
                    raise ParserError('artifact_integrity_failed','已保存的解析 ZIP 校验失败，请核对对象存储')
                counts['zip_bytes'] = len(data)
        else:
            with self.stage(step_id, owner, epoch, 'download_artifacts') as counts:
                data = parser.download(info['result_url'])
                self._artifact(step_id,owner,epoch,info,'__raw_result.zip',data,'zip','application/zip')
                counts['zip_bytes'] = len(data)
        output = parser.to_output(data,self._parser_input(info))
        # Freeze successful/partial OCR before downstream normalization/storage.
        # A failed extraction remains retryable from the immutable raw ZIP.
        if output.outcome != 'failed':
            self._artifact(step_id,owner,epoch,info,'__parsed_output.json',serialize_output(output),
                'parsed_output','application/json')
        build_generation(self,step_id,owner,epoch,info,output)

    def _failure(self,step_id,owner,epoch,error):
        def fail(session,step,task,attempt):
            from app.modules.tasks.progress import failure, safe_error
            error.code = safe_error(error.code)
            error.message = public_error_message(error.code)
            failure(session, step, error.code, paused=error.code in {'parser_wait_timeout', 'submission_outcome_unknown', 'upload_outcome_unknown'})
            if step.kind.startswith('reprocess:'):
                from app.modules.ingestion.models import ProcessingGeneration
                generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
                generation.status,generation.error_code = 'failed',error.code
                task.status,task.stage = 'failed','processing_failed'
                task.error_code,task.error_message = error.code,error.message
                step.status,step.owner,step.lease_until = 'paused',None,None
                return
            from app.modules.ingestion.models import ProcessingGeneration
            generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
            if generation and generation.status != 'completed':
                generation.status,generation.error_code = 'failed',error.code
            if attempt and attempt.phase in {'submitting','uploading'}:
                submitting = attempt.phase == 'submitting'
                attempt.phase = 'submission_unknown' if submitting else 'upload_unknown'
                task.error_code = 'submission_outcome_unknown' if submitting else 'upload_outcome_unknown'
                task.error_message = '远端提交或上传结果不明，已暂停并保留关联；不会自动重复上传'
                task.status,task.stage = 'needs_attention','provider_outcome_unknown'
            elif error.retryable and attempt and attempt.retry_count < self.settings.parser_retry_limit:
                attempt.retry_count += 1
                task.status,task.stage = ('queued' if get_engine(attempt.parser,self.settings).kind == 'local' else 'waiting_parser'),'retrying_parser_step'
                task.error_code,task.error_message = error.code,error.message
                schedule(session,step,min(5 * 2**(attempt.retry_count-1),60))
                return
            else:
                task.error_code,task.error_message = error.code,error.message
                task.status = 'waiting_timeout' if error.code == 'parser_wait_timeout' else 'needs_attention' if error.code in {'submission_outcome_unknown','upload_outcome_unknown'} else 'failed'
                task.stage = error.code
            step.status,step.owner,step.lease_until = 'paused',None,None
        try:
            self._change(step_id,owner,epoch,fail)
        except LeaseLost:
            pass
