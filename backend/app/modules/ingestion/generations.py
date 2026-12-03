"""Saved-artifact generations share the existing task/outbox authority."""
import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4, uuid5

from sqlalchemy import select

from app.processing.chunking.config import ChunkConfig
from app.processing.chunking.core import chunk_document, CORE_VERSION
from app.modules.documents.models import Document, SourceFile
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.chunks.models import Chunk, ChunkRevision, DraftSet
from app.modules.ingestion.models import GenerationResource, ParsingArtifact, ProcessingGeneration
from app.core.parsing_errors import ParserError
from app.processing.normalization.pipeline import PIPELINE_VERSION, process_result
from app.processing.normalization.result import chunk_locations
from app.processing.normalization.output import ParsedOutput, serialize_output, deserialize_output


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()


def identity(attempt_id, digest, config):
    return fingerprint([str(attempt_id),digest,PIPELINE_VERSION,CORE_VERSION,fingerprint(config)])


def resource_id(generation_id, name):
    return uuid5(generation_id,name)


def read_saved(store, item):
    body = store.open(item['bucket'],item['key'],0,item['size'])
    try:
        data = body.read(item['size']+1)
    finally:
        body.close();body.release_conn()
    if len(data) != item['size'] or hashlib.sha256(data).hexdigest() != item['sha256']:
        raise ParserError('artifact_integrity_failed','已保存产物校验失败，请核对对象存储')
    return data


def saved_raw_artifact(session, attempt_id, parser):
    if parser == 'mineru_cloud':
        return session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt_id,
            ParsingArtifact.name == '__raw_result.zip'))
    return session.scalars(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt_id,
        ParsingArtifact.kind == 'parser_raw')).one_or_none()


def saved_output_artifact(session, attempt_id, parser):
    # Prefer an existing shared envelope, as PF-1 did. Historical MinerU
    # attempts without one still replay their unchanged ZIP. Local engines
    # require the envelope to retain structural units and diagnostics.
    envelope = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt_id,
        ParsingArtifact.name == '__parsed_output.json'))
    if envelope is not None or parser != 'mineru_cloud':
        return envelope
    return session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == attempt_id,
        ParsingArtifact.name == '__raw_result.zip'))


def saved_output(data, name, source, settings):
    if name == '__raw_result.zip':
        from dataclasses import replace
        from app.processing.engines.mineru import MinerUEngine
        if source.format in {'png', 'jpg'}:
            runtime = source.config_snapshot.get('parser_runtime', {})
            if runtime.get('adapter_version') == 'mineru-cloud-v2':
                raise ParserError('saved_artifact_missing', '图形识别结果缺失，请重新解析；重建不会调用视觉模型')
            # Raw-only pre-v2 history has no acquired visual evidence.
            source = replace(source, config_snapshot={**source.config_snapshot,
                'parser_runtime': {**runtime, 'adapter_version': 'mineru-cloud-v1'}})
        return MinerUEngine(settings).to_output(data, source)
    try:
        return deserialize_output(data)
    except (ValueError, TypeError, KeyError) as error:
        raise ParserError('invalid_layout','保存的解析产出不符合共享契约') from error


def build_generation(runner, step_id, owner, epoch, info, data):
    digest = hashlib.sha256(data.raw_artifact.data if isinstance(data, ParsedOutput) else data).hexdigest()
    def prepare(session,step,task,attempt):
        doc = session.scalar(select(Document).where(Document.id == task.document_id).with_for_update())
        if step.kind.startswith('reprocess:'):
            generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
            if not generation or doc.processing_generation_id != generation.id:
                from app.modules.ingestion.service import LeaseLost
                raise LeaseLost()
        else:
            config = attempt.config_snapshot['chunking']
            key = identity(attempt.id,digest,config)
            generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.identity == key))
            if generation is None:
                generation = ProcessingGeneration(id=uuid4(),identity=key,document_id=doc.id,attempt_id=attempt.id,step_id=step.id,
                    pipeline_version=PIPELINE_VERSION,input_sha256=digest,config_fingerprint=fingerprint(config),config_snapshot=config)
                session.add(generation);session.flush()
            doc.processing_generation_id = generation.id
        if generation.input_sha256 != digest or generation.pipeline_version != PIPELINE_VERSION:
            raise ParserError('processing_version_changed','处理版本或产物已变化，请重新预览重建')
        if generation.status == 'completed':
            step.status,step.owner,step.lease_until = 'completed',None,None
            return None
        generation.status,generation.error_code = 'running',None
        task.stage = 'processing_saved_artifacts'
        from app.modules.tasks.progress import declare_local
        declare_local(session, step)
        return generation.id,generation.config_snapshot
    prepared = runner._change(step_id,owner,epoch,prepare)
    if not prepared:
        return
    generation_id,config = prepared
    stage = lambda name: runner.stage(step_id, owner, epoch, name)
    result = process_result(data,info.get('page_count'),runner.settings,
        lambda name:f'/api/v1/documents/{info["document_id"]}/generations/{generation_id}/resources/{resource_id(generation_id,name)}', stage)
    with stage('chunking') as counts:
        split = chunk_document(result['markdown'],ChunkConfig.model_validate(config))
        if not split['chunks']:
            raise ParserError('empty_draft_result','解析产物未形成可预览正文分块')
        locators = {(kind, item['seq']): chunk_locations(item, result['locations'])
            for kind, items in [('parent', split['parents']), ('child', split['chunks'])] for item in items}
        children = [locators['child', item['seq']] for item in split['chunks']]
        counts.update(parents=len(split['parents']), children=len(children),
            located_children=sum(bool(hits) and not warnings for hits, warnings in children),
            partial_children=sum(bool(hits) and bool(warnings) for hits, warnings in children),
            unknown_children=sum(not hits for hits, warnings in children))
    parsed = {key:result[key] for key in ['markdown','locations','warnings','page_states','parsed_pages','pipeline_version','segments','diagnostics','parse_outcome']}
    parsed['resources'] = [{k:v for k,v in resource.items() if k != 'name'} for resource in result['resources']]
    artifact_ids = {}
    with stage('save_artifacts') as counts:
        if isinstance(data, ParsedOutput):
            raw = data.raw_artifact
            runner._artifact(step_id,owner,epoch,info,raw.name,raw.data,media=raw.media_type)
            envelope = serialize_output(data)
            runner._artifact(step_id,owner,epoch,info,'__parsed_output.json',envelope,
                'parsed_output','application/json')
            counts.update(saved_artifacts=2, saved_bytes=len(raw.data) + len(envelope))

        for name,value in result['files'].items():
            artifact_ids[name] = runner._artifact(step_id,owner,epoch,info,'files/'+name,value)
            counts['saved_artifacts'] = counts.get('saved_artifacts', 0) + 1
            counts['saved_bytes'] = counts.get('saved_bytes', 0) + len(value)
        processed = json.dumps(parsed,ensure_ascii=False).encode()
        processed_id = runner._artifact(step_id,owner,epoch,info,f'generations/{generation_id}/parsed_document.json',
            processed,'processed_document','application/json')
        counts['saved_artifacts'] += 1
        counts['saved_bytes'] += len(processed)
    from app.modules.tasks.progress import begin, end
    def saving(session, step, task, attempt):
        begin(session, step, 'save_drafts')
        task.stage = 'save_drafts'
    runner._change(step_id,owner,epoch,saving)
    def publish(session,step,task,attempt):
        from app.modules.ingestion.service import LeaseLost
        doc = session.scalar(select(Document).where(Document.id == task.document_id).with_for_update())
        generation = session.get(ProcessingGeneration,generation_id)
        if doc.processing_generation_id != generation_id:
            raise LeaseLost()
        # Read the latest toggles at publication. We cannot prove one-to-one
        # association after rewrites; replacements stay disabled conservatively.
        disabled = session.scalar(select(Chunk.id).where(Chunk.document_id == doc.id,Chunk.enabled.is_(False)).limit(1)) is not None
        warnings = sorted(set(result['warnings'] + split['diagnostics']['warnings'] + (['replacement_disabled_requires_review'] if disabled else [])))
        source = session.scalar(select(SourceFile).where(SourceFile.document_id == doc.id))
        drafts = DraftSet(id=uuid4(),generation_id=generation_id,attempt_id=attempt.id,document_id=doc.id,source_file_id=source.id,
            core_version=split['core_version'],diagnostics=split['diagnostics'],warnings=warnings)
        session.add(drafts);session.flush()
        parents = []
        for kind,items in [('parent',split['parents']),('child',split['chunks'])]:
            for item in items:
                chunk_id,revision_id = uuid4(),uuid4()
                parent_id = parents[item['parent_index']] if kind == 'child' and item['parent_index'] is not None else None
                session.add(Chunk(id=chunk_id,draft_set_id=drafts.id,document_id=doc.id,parent_id=parent_id,kind=kind,seq=item['seq'],
                    enabled=not disabled,draft_revision_id=revision_id))
                session.flush()
                locations,location_warnings = locators[kind, item['seq']]
                session.add(ChunkRevision(id=revision_id,chunk_id=chunk_id,content=item['content'],context_header=item['context_header'],
                    source_start=item['start'],source_end=item['end'],source_locations=locations,warnings=location_warnings))
                if kind == 'parent':
                    parents.append(chunk_id)
        bindings = {}
        for resource in result['resources']:
            if resource['state'] == 'stored':
                name = resource['name']
                bindings[name] = resource
        for name,resource in bindings.items():
            session.add(GenerationResource(id=resource_id(generation_id,name),generation_id=generation_id,artifact_id=artifact_ids[name],
                media_type=resource['media_type'],width=resource['width'],height=resource['height']))
        generation.status,generation.error_code = 'completed',None
        generation.warnings,generation.resources = warnings,parsed['resources']
        generation.diagnostics = {**split['diagnostics'],'parents':len(split['parents']),'children':len(split['chunks']),
            'mapped_blocks':len(result['locations']),'image_files':len(result['readable_images']),'image_references':len(result['resources']),
            'stored_images':len(bindings), 'segments':result['segments'],
            'parse_diagnostics':result['diagnostics'], 'parse_outcome':result['parse_outcome']}
        generation.processed_artifact_id,generation.completed_at = processed_id,datetime.now(UTC)
        session.flush()
        from app.modules.tasks.durable import _utc
        if _utc(step.lease_until) <= datetime.now(UTC):
            raise LeaseLost()
        kb = session.get(KnowledgeBase,doc.knowledge_base_id)
        if not kb or kb.deleted_at is not None:
            raise ParserError('document_unavailable','文档所属知识库不可用')
        doc.current_draft_set_id = drafts.id
        attempt.phase,attempt.warnings,attempt.page_states = 'completed',result['warnings'],result['page_states']
        task.status,task.stage,task.parsed_pages = 'awaiting_review','drafts_ready',result['parsed_pages']
        task.error_code,task.error_message = None,None
        end(session, step, 'save_drafts', {'saved_parents': len(parents), 'saved_children': len(split['chunks']), 'stored_images': len(bindings)})
        step.status,step.owner,step.lease_until = 'completed',None,None
    runner._change(step_id,owner,epoch,publish)


def run_saved(runner, step_id, owner, epoch):
    def prepare(session,step,task,attempt):
        generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.step_id == step.id))
        doc = session.get(Document,task.document_id)
        raw = saved_output_artifact(session, attempt.id, attempt.parser)
        evidence = saved_raw_artifact(session, attempt.id, attempt.parser)
        kb = session.get(KnowledgeBase,doc.knowledge_base_id)
        if not kb or kb.deleted_at is not None:
            raise ParserError('document_unavailable','文档所属知识库不可用')
        if not generation or not raw or not evidence:
            raise ParserError('saved_artifact_missing','找不到可重建的保存产物')
        from app.processing.engines.registry import parser_route
        route = parser_route(attempt.config_snapshot, doc.format)
        source = session.scalar(select(SourceFile).where(SourceFile.document_id == doc.id))
        return {'id':attempt.id,'document_id':doc.id,'page_count':doc.page_count,'parser':attempt.parser,
            'filename':doc.filename,'format':doc.format,'source_size':doc.size_bytes,'source_hash':doc.sha256,
            'bucket':source.bucket,'key':source.object_key,'options':route.get('options', {}),'snapshot':attempt.config_snapshot,
            'raw_evidence': dict(bucket=evidence.bucket,key=evidence.object_key,size=evidence.size_bytes,sha256=evidence.sha256)},dict(bucket=raw.bucket,key=raw.object_key,size=raw.size_bytes,sha256=raw.sha256,name=raw.name)
    info,raw = runner._change(step_id,owner,epoch,prepare)
    with runner.stage(step_id, owner, epoch, 'read_saved_result') as counts:
        data = read_saved(runner.store,raw)
        counts['artifact_bytes' if raw['name'] == '__parsed_output.json' else 'zip_bytes'] = len(data)
    source = runner._parser_input(info) if raw['name'] == '__raw_result.zip' else None
    data = saved_output(data, raw['name'], source, runner.settings)
    if info['parser'] != 'mineru_cloud':
        evidence = read_saved(runner.store, info['raw_evidence'])
        if evidence != data.raw_artifact.data:
            raise ParserError('artifact_integrity_failed','原始产物与解析产出不匹配')
    build_generation(runner,step_id,owner,epoch,info,data)
