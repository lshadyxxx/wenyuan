"""PF-1 boundaries through real API/DB flows; external providers stay fake."""
import asyncio
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.chunks.models import ChunkRevision
from app.modules.documents.models import Document
from app.modules.indexing.models import ChunkIndex
from app.modules.indexing.service import backfill
from app.modules.ingestion.models import ProcessingGeneration
from app.modules.tasks.models import TaskStep
from support.review import world, reviewed, check, confirmation
from support.indexing import configured


STRUCTURAL = [
    {'kind': 'sheet_row', 'sheet': '', 'row': 1},
    {'kind': 'slide', 'slide': 1, 'part': 'notes'},
    {'kind': 'block', 'block_index': 0, 'block_kind': 'table'},
    {'kind': 'line', 'line_start': 1, 'line_end': 2},
    {'kind': 'json_path', 'path': '$.value'},
    {'kind': 'image', 'resource': 'source.png'},
]


@pytest.mark.parametrize('locator', STRUCTURAL)
def test_review_and_index_backfill_accept_structural_locations(world, tmp_path, locator):
    doc, _, chunk = reviewed(world)
    settings = configured(world, tmp_path)
    settings.indexing_enabled = False
    with Session(world[2]) as db, db.begin():
        rev = db.get(ChunkRevision, UUID(chunk['revision_id']))
        rev.source_locations = [{'start': 0, 'end': len(rev.content), 'mapping': 'exact', 'locator': locator}]
    row = check(world, chunk)
    assert row['chunk']['source_locations'][0]['locator']['kind'] == locator['kind']
    assert row['chunk']['source_locations'][0]['page'] is None
    assert not any(i['code'] == 'source_page_not_reliably_mapped' for i in row['check']['checks'])
    assert world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(row, True)).status_code == 200
    settings.indexing_enabled = True
    # Refresh once for the enabled indexing policy, then delete only its index handoff
    # to exercise the deployment backfill consumer with the same revision/report.
    row = check(world, chunk)
    response = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(row, True))
    assert response.status_code == 200, response.text
    from app.modules.tasks.models import TaskOutbox
    with Session(world[2]) as db, db.begin():
        item = db.scalar(select(ChunkIndex))
        step_id = item.step_id
        db.execute(TaskOutbox.__table__.delete().where(TaskOutbox.step_id == step_id))
        db.delete(item)
        db.flush()
        db.delete(db.get(TaskStep, step_id))
    assert backfill(world[2], settings) == 1
    assert backfill(world[2], settings) == 0


@pytest.mark.parametrize('location', [
    {'page': 2}, {'page': True},
    {'locator': {'kind': 'slide', 'slide': 1}},
    {'locator': {'kind': 'unknown', 'page': 1}},
    {'page': 1, 'locator': {'kind': 'line', 'line_start': 1, 'line_end': 1}},
])
def test_review_does_not_count_invalid_locations_as_reliable(world, location):
    from app.modules.chunks.review_service import report_for
    from app.modules.chunks.models import Chunk
    doc, _, chunk = reviewed(world)
    async def report():
        async with world[0].app.state.session_factory() as db:
            document = await db.get(Document, UUID(doc['id']))
            item = await db.get(Chunk, UUID(chunk['id']))
            revision = await db.get(ChunkRevision, UUID(chunk['revision_id']))
            revision.source_locations = [location]
            record = await report_for(db, document, item, revision, world[4])
            return record.report
    assert any(i['code'] == 'source_page_not_reliably_mapped' for i in asyncio.run(report())['checks'])


@pytest.mark.parametrize('locations,page_count', [
    ([{'locator': locator}], None) for locator in STRUCTURAL
] + [([{'page': 1}], None), ([{'page': 1}, {'locator': {'kind': 'unknown'}}], 1)])
def test_frozen_citation_never_invents_pages_for_non_pdf_or_missing_bounds(world, tmp_path, locations, page_count):
    from support.qa import ready
    from app.modules.qa import retrieval
    from app.modules.chunks.models import Chunk
    doc, chunk, store, _ = ready(world, tmp_path)
    async def freeze():
        async with world[0].app.state.session_factory() as db:
            document = await db.get(Document, UUID(doc['id']))
            revision = await db.get(ChunkRevision, UUID(chunk['revision_id']))
            # Model schema migration belongs to PF-2. Keep this nullable future
            # state in-memory and suppress autoflush against today's NOT NULL DB.
            with db.no_autoflush:
                document.page_count = page_count
                revision.source_locations = locations
                records = [{**r, 'rrf': 1.0} for r in store.rows.values()]
                return await retrieval.freeze(db, records, [world[3]], world[4])
    references = asyncio.run(freeze())
    assert len(references) == 1
    assert references[0]['page_ranges'] == []
    assert references[0]['location_status'] == 'unavailable'
    assert references[0]['segments'][0]['page_ranges'] == []


def test_review_tolerates_none_page_count_and_accepts_structural_fields(world):
    from app.modules.chunks.review_service import report_for
    from app.modules.chunks.models import Chunk
    doc, _, chunk = reviewed(world)
    async def report(location):
        async with world[0].app.state.session_factory() as db:
            document = await db.get(Document, UUID(doc['id']))
            item = await db.get(Chunk, UUID(chunk['id']))
            revision = await db.get(ChunkRevision, UUID(chunk['revision_id']))
            with db.no_autoflush:
                from types import SimpleNamespace
                document = SimpleNamespace(id=document.id, page_count=None, batch_id=document.batch_id)
                revision.source_locations = [location]
                return (await report_for(db, document, item, revision, world[4])).report
    assert not any(i['code'] == 'source_page_not_reliably_mapped' for i in asyncio.run(report({'locator': STRUCTURAL[0]}))['checks'])
    assert any(i['code'] == 'source_page_not_reliably_mapped' for i in asyncio.run(report({'page': 1}))['checks'])


def test_generic_output_partial_result_persists_and_replays_without_remote_calls(world, monkeypatch):
    from support.parsing import prepare, tick
    from app.modules.ingestion import generations
    from app.processing.normalization.output import ParsedOutput
    doc, step, provider, runner = prepare(world)
    text = '设备检验已通过，下一张幻灯片识别失败。'
    locator = {'kind': 'slide', 'slide': 1, 'part': 'notes'}
    output = ParsedOutput(markdown=text, resources={}, units=[{'text': text, 'locator': locator}],
        segments=[{'locator': locator, 'status': 'ok'},
            {'locator': {'kind': 'slide', 'slide': 2, 'part': 'visible'}, 'status': 'failed', 'error_code': 'recognition_failed'}],
        diagnostics=[{'code': 'recognition_failed', 'message': '第二张识别失败', 'locator': {'kind': 'slide', 'slide': 2, 'part': 'visible'}}],
        raw_artifact={'data': b'unchanged-native-engine-result', 'extension': 'txt', 'media_type': 'text/plain'})
    # Supply the shared output at the parser boundary so acquisition and
    # offline replay exercise the real artifact persistence path.
    from app.processing.engines.mineru import MinerUEngine
    original = MinerUEngine.to_output
    monkeypatch.setattr(MinerUEngine, 'to_output', lambda *args: output)
    provider.states = ['done']
    tick(world, step, runner)
    tick(world, step, runner)
    monkeypatch.setattr(MinerUEngine, 'to_output', original)
    path = '/api/v1/documents/' + doc['id']
    generation = world[0].get(path + '/generations').json()[0]
    assert generation['diagnostics']['parse_outcome'] == 'partially_succeeded'
    assert generation['diagnostics']['segments'][1]['status'] == 'failed'
    chunks = world[0].get(path + '/chunks').json()
    assert chunks['items'][0]['content'] == text
    assert chunks['items'][0]['source_locations'][0]['locator'] == locator
    artifacts = world[0].get(path + '/parsing').json()['artifacts']
    raw = next(a for a in artifacts if a['name'] == '__raw_result.txt')
    assert world[0].get(path + '/artifacts/' + raw['id']).content == output.raw_artifact.data
    # Create the queued local generation normally supplied by the processing
    # service (PF-3 will wire non-ZIP previews); replay must read its saved output.
    from uuid import uuid4
    from app.modules.tasks.models import TaskOutbox
    with Session(world[2]) as db, db.begin():
        old = db.get(ProcessingGeneration, UUID(generation['id']))
        config = {**old.config_snapshot, 'chunk_size': 256}
        step_id, generation_id = uuid4(), uuid4()
        saved_step = TaskStep(id=step_id, task_id=UUID(doc['task']['id']), kind='reprocess:' + str(generation_id), status='pending')
        db.add(saved_step)
        db.flush()
        db.add(ProcessingGeneration(id=generation_id,
            identity=generations.identity(old.attempt_id, old.input_sha256, config),
            document_id=old.document_id, attempt_id=old.attempt_id, step_id=step_id,
            pipeline_version=old.pipeline_version, input_sha256=old.input_sha256,
            config_fingerprint=generations.fingerprint(config), config_snapshot=config))
        db.add(TaskOutbox(id=uuid4(), step_id=step_id, dispatch_no=0))
        db.get(Document, UUID(doc['id'])).processing_generation_id = generation_id
    tick(world, step_id, runner)
    latest_generation = world[0].get(path + '/generations').json()[0]
    assert latest_generation['status'] == 'completed', latest_generation
    assert latest_generation['diagnostics']['parse_outcome'] == 'partially_succeeded'
    assert provider.creates == provider.uploads == provider.downloads == 1
    latest = world[0].get(path + '/chunks').json()
    assert latest['draft_set_id'] != chunks['draft_set_id']
    assert latest['items'][0]['content'] == text
    assert latest['items'][0]['source_locations'][0]['locator'] == locator
    assert world[0].get(path + '/chunks?draft_set_id=' + chunks['draft_set_id']).json()['items'] == chunks['items']


@pytest.mark.parametrize('engine,version,expected', [
    ('builtin', 'builtin-v1', 0), ('builtin', 'builtin-v2', 1),
    ('mineru_cloud', 'mineru-cloud-v1', 1), ('markitdown', 'markitdown-v1', 1),
])
def test_docx_historical_draft_projection_uses_own_attempt_without_mutation(world, engine, version, expected):
    from app.modules.chunks.models import DraftSet
    from app.modules.ingestion.models import ParsingAttempt
    doc, page, chunk = reviewed(world)
    location = {'start': 0, 'end': len(chunk['content']), 'mapping': 'exact',
                'locator': {'kind': 'block', 'block_index': 1, 'block_kind': 'paragraph'}}
    with Session(world[2]) as db, db.begin():
        document = db.get(Document, UUID(doc['id']))
        document.format = 'docx'
        drafts = db.get(DraftSet, UUID(page['draft_set_id']))
        attempt = db.get(ParsingAttempt, drafts.attempt_id)
        attempt.parser = engine
        attempt.config_snapshot = {**attempt.config_snapshot, 'parser_runtime': {'adapter_version': version}}
        db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations = [location]
        generation = db.get(ProcessingGeneration, drafts.generation_id)
        generation.diagnostics = {**generation.diagnostics, 'segments': [
            {'locator': location['locator'], 'status': 'failed', 'error_code': 'paragraph_extraction_failed'}],
            'parse_diagnostics': [{'code': 'recognition_failed', 'locator': None}]}
        generation_id = generation.id
        # The current attempt may have changed engine; this old draft must still
        # use its own attempt's coordinate system.
        from uuid import uuid4
        newer_id = uuid4()
        db.add(ParsingAttempt(id=newer_id, document_id=document.id, task_id=attempt.task_id,
            sequence=attempt.sequence + 1, parser='lightweight', config_snapshot={}, config_fingerprint='newer'))
        db.flush()
        document.current_parsing_attempt_id = newer_id
    response = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks')
    assert response.status_code == 200, response.text
    assert response.json()['items'][0]['source_locations'][0]['locator']['block_index'] == expected
    checked = check(world, chunk)
    assert checked['chunk']['source_locations'][0]['locator']['block_index'] == expected
    assert checked['chunk']['missing_segments'][0]['locator']['block_index'] == expected
    warning = next(issue for issue in checked['check']['checks'] if issue['code'] == 'partial_parse_missing_content')
    assert f'第 {expected + 1} 块' in warning['message']
    versions = world[0].get('/api/v1/documents/' + doc['id'] + '/generations').json()
    assert versions[0]['diagnostics']['segments'][0]['locator']['block_index'] == expected
    rejected = world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(checked, True))
    assert rejected.status_code == 422
    assert f'第 {expected + 1} 块' in rejected.json()['message']
    with Session(world[2]) as db:
        assert db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations == [location]
        assert db.get(ProcessingGeneration, generation_id).diagnostics['segments'][0]['locator'] == location['locator']


def test_docx_legacy_frozen_messages_runs_and_sse_are_corrected_once_without_rewriting(world, tmp_path):
    from copy import deepcopy
    import json
    from app.modules.chunks.models import DraftSet, Chunk
    from app.modules.ingestion.models import ParsingAttempt
    from app.modules.conversations.models import Message
    from app.modules.qa.models import RunEvent
    from support.qa import ready, create_question, execute, FakeModels
    doc, chunk, store, search = ready(world, tmp_path)
    with Session(world[2]) as db, db.begin():
        document = db.get(Document, UUID(doc['id']))
        document.format = 'docx'
        item = db.get(Chunk, UUID(chunk['id']))
        drafts = db.get(DraftSet, item.draft_set_id)
        attempt = db.get(ParsingAttempt, drafts.attempt_id)
        attempt.parser = 'builtin'
        attempt.config_snapshot = {**attempt.config_snapshot, 'parser_runtime': {'adapter_version': 'builtin-v1'}}
        db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations = [
            {'start': 0, 'end': len(chunk['content']), 'mapping': 'exact',
             'locator': {'kind': 'block', 'block_index': 1, 'block_kind': 'paragraph'}}]
    sid, payload, response = create_question(world)
    rid = response.json()['assistant_message']['id']
    asyncio.run(execute(world, rid, FakeModels(), search))
    fresh = world[0].get('/api/v1/runs/' + rid).json()
    assert fresh['knowledge_references'][0]['source_locations'][0]['locator']['block_index'] == 0
    # Restore a pre-fix frozen snapshot and its persisted references event.
    frozen = deepcopy(fresh['knowledge_references'])
    for ref in frozen:
        ref.pop('docx_block_index_base', None)
        for part in [ref, *ref['segments']]:
            for loc in part['source_locations']:
                loc['locator']['block_index'] = 1
    with Session(world[2]) as db, db.begin():
        db.get(Message, UUID(rid)).knowledge_references = frozen
        event = db.scalar(select(RunEvent).where(RunEvent.run_id == UUID(rid), RunEvent.event_type == 'references'))
        event.data = {'references': frozen}
    for _ in range(2):
        message = world[0].get('/api/v1/runs/' + rid).json()
        history = world[0].get(f'/api/v1/sessions/{sid}/messages').json()['items'][-1]
        replay = world[0].post(f'/api/v1/sessions/{sid}/questions', json=payload).json()['assistant_message']
        for value in [message, history, replay]:
            ref = value['knowledge_references'][0]
            assert ref['source_locations'][0]['locator']['block_index'] == 0
            assert ref['segments'][0]['source_locations'][0]['locator']['block_index'] == 0
            assert len(ref['source_locations']) == len(frozen[0]['source_locations'])
            assert ref['actual_text'] == frozen[0]['actual_text']
            assert ref['content_hash'] == frozen[0]['content_hash']
    stream = world[0].get(f'/api/v1/runs/{rid}/events').text
    bodies = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith('data: ')]
    refs = next(body['data']['references'] for body in bodies if 'references' in body['data'])
    assert refs[0]['source_locations'][0]['locator']['block_index'] == 0
    snapshot_stream = world[0].get(f'/api/v1/runs/{rid}/events?after={rid}:999').text
    snapshots = [json.loads(line[6:]) for line in snapshot_stream.splitlines() if line.startswith('data: ')]
    snapshot_ref = snapshots[0]['data']['message']['knowledge_references'][0]
    assert snapshot_ref['source_locations'][0]['locator']['block_index'] == 0
    assert snapshot_ref['segments'][0]['source_locations'][0]['locator']['block_index'] == 0
    stopped = world[0].post('/api/v1/runs/' + rid + '/stop').json()
    assert stopped['knowledge_references'][0]['source_locations'][0]['locator']['block_index'] == 0
    with Session(world[2]) as db:
        assert db.get(Message, UUID(rid)).knowledge_references == frozen
        assert db.get(ChunkRevision, UUID(chunk['revision_id'])).source_locations[0]['locator']['block_index'] == 1
        assert db.scalar(select(RunEvent).where(RunEvent.run_id == UUID(rid), RunEvent.event_type == 'references')).data == {'references': frozen}
