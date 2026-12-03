"""RP-1 API/worker tests; availability overrides are test-local only."""
from uuid import UUID
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.documents.models import Document
from app.modules.ingestion.models import ParsingAttempt, ProcessingGeneration
from app.modules.tasks.durable import Dispatcher, claim_step
from app.worker.delivery import CeleryPublisher
from support.documents import world, Broker
from support.generations import request_rebuild
from support.indexing import confirmed, run, Embedding, Store, state
from support.parsing import prepare, tick, task, LocalEngine
from support.task_timeline import timeline


def alternative(world, monkeypatch, *, available=True):
    from app.processing.engines import registry as engines
    from app.processing.formats import registry as formats
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('builtin', ('pdf',), availability=lambda settings: None if available else '测试依赖不可用')
    parser = LocalEngine(world[4], formats=('pdf',)); parser.name = 'builtin'
    monkeypatch.setitem(engines.ENGINES, 'builtin', lambda settings, **kwargs: parser)
    return parser


def details(world, doc):
    response = world[0].get('/api/v1/documents/'+doc['id']+'/parsing')
    assert response.status_code == 200, response.text
    return response.json()


def select_engine(world, doc, engine='builtin', **extra):
    payload = {'engine':engine, 'expected_attempt_id':details(world, doc)['id'], **extra}
    return world[0].post('/api/v1/documents/'+doc['id']+'/parsing/reselect', json=payload)


def completed(world):
    doc, step, provider, runner = prepare(world); provider.states = ['done']
    tick(world, step, runner); tick(world, step, runner)
    return doc, step, provider, runner


def test_reselection_preserves_active_revisions_and_old_evidence(world, monkeypatch, tmp_path):
    doc, old_chunk, index_step = confirmed(world, tmp_path)
    run(world, index_step, Embedding(), Store())
    assert state(world, old_chunk)['searchable']
    old = details(world, doc)
    old_page = world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()
    with Session(world[2]) as session:
        original_doc = session.get(Document, UUID(doc['id']))
        source_snapshot, source_digest = original_doc.config_snapshot, original_doc.config_fingerprint
    alternative(world, monkeypatch)
    response = select_engine(world, doc, options={'pdf_force_scanned':True})
    assert response.status_code == 200, response.text
    new = details(world, doc)
    assert new['sequence'] == 2 and new['previous_attempt_id'] == old['id']
    assert new['parser'] == 'builtin' and new['options'] == {'pdf_force_scanned':True}
    assert new['config_fingerprint'] != old['config_fingerprint'] and new['is_current']
    assert new['step_id'] != old['step_id']
    from app.modules.ingestion.service import ParserRunner
    tick(world, UUID(new['step_id']), ParserRunner(world[2], world[4], world[1]))
    assert task(world, doc)['status'] == 'awaiting_review'
    page = world[0].get('/api/v1/documents/'+doc['id']+'/chunks').json()
    assert page['draft_set_id'] != old_page['draft_set_id']
    assert all(not c['confirmed_revision_id'] and not c['active_revision_id'] for c in page['items'])
    assert state(world, old_chunk)['searchable']
    history = world[0].get('/api/v1/documents/'+doc['id']+'/chunks',params={'draft_set_id':old_page['draft_set_id']}).json()
    assert history['items'] == old_page['items'] and not history['is_current']
    attempts = world[0].get('/api/v1/documents/'+doc['id']+'/parsing/attempts').json()
    assert [a['sequence'] for a in attempts] == [1,2]
    assert attempts[0]['artifacts'] == old['artifacts'] and not attempts[0]['is_current']
    assert world[0].get('/api/v1/documents/'+doc['id']+'/artifacts/'+old['artifacts'][0]['id']).status_code == 200
    executions = timeline(world, doc)['executions']
    second = [e for e in executions if e['step_id'] == new['step_id']]
    assert second and all(e['kind'] == 'parse_document' and e['attempt_id'] == new['id'] for e in second)
    assert all(e['attempt_id'] == old['id'] for e in executions if e['step_id'] == old['step_id'])
    with Session(world[2]) as session:
        original_doc = session.get(Document, UUID(doc['id']))
        assert (original_doc.config_snapshot, original_doc.config_fingerprint) == (source_snapshot, source_digest)
        assert original_doc.current_parsing_attempt_id == UUID(new['id'])
        assert session.get(ParsingAttempt, UUID(old['id'])).config_fingerprint == old['config_fingerprint']
        assert len(session.scalars(select(ProcessingGeneration)).all()) == 2


@pytest.mark.parametrize('engine,unavailable', [('lightweight',False),('builtin',True)])
def test_unavailable_combination_rejected_with_reason(world, monkeypatch, engine, unavailable):
    doc, *_ = completed(world); alternative(world, monkeypatch, available=not unavailable)
    response = select_engine(world, doc, engine)
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'parser_unavailable' and response.json()['details']['reason']
    assert len(world[0].get('/api/v1/documents/'+doc['id']+'/parsing/attempts').json()) == 1


def test_unverified_combination_is_not_opened(world, monkeypatch):
    from app.processing.formats import registry as formats
    doc, *_ = completed(world)
    monkeypatch.setattr(formats, '_verified', {**formats._verified, 'builtin':frozenset()})
    response = select_engine(world, doc)
    assert response.status_code == 422 and '尚未验证' in response.json()['message']


def test_busy_and_stale_reselection_rejected_and_dispatch_routes_new_step(world, monkeypatch):
    doc, step, provider, runner = prepare(world); alternative(world, monkeypatch)
    tick(world, step, runner); old = details(world, doc)
    assert select_engine(world, doc).status_code == 409
    provider.states = ['done']; tick(world, step, runner)
    assert select_engine(world, doc).status_code == 200
    new = details(world, doc)
    stale = world[0].post('/api/v1/documents/'+doc['id']+'/parsing/reselect',json={'engine':'builtin','expected_attempt_id':old['id']})
    assert stale.status_code == 409 and stale.json()['code'] == 'parsing_attempt_changed'
    assert select_engine(world, doc, 'mineru_cloud').status_code == 409
    broker = Broker(); dispatcher = Dispatcher(world[4], CeleryPublisher(broker))
    dispatcher.tick(); dispatcher.close()
    assert any(args[0] == 'wenyuan.parse_document' and kwargs['args'] == [new['step_id']] for args,kwargs in broker.sent)


def test_same_engine_retry_reuses_current_attempt_and_step(world, monkeypatch):
    doc, _, provider, runner = completed(world)
    local = alternative(world, monkeypatch); local.behavior = 'error'
    assert select_engine(world, doc).status_code == 200
    current = details(world, doc); step = UUID(current['step_id']); tick(world, step, runner)
    assert task(world, doc)['status'] == 'failed'
    local.behavior = 'ok'
    assert select_engine(world, doc, options={'pdf_force_scanned':True}).status_code == 200
    assert details(world, doc)['id'] == current['id']
    tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert details(world, doc)['config_fingerprint'] == current['config_fingerprint']
    assert details(world, doc)['options'] == {'pdf_force_scanned':False}
    assert len(world[0].get('/api/v1/documents/'+doc['id']+'/parsing/attempts').json()) == 2
    assert provider.creates == 1
    _, generation = request_rebuild(world, doc)
    assert generation['attempt_id'] == current['id']
    tick(world, UUID(generation['step_id']), runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    assert timeline(world, doc)['executions'][0]['attempt_id'] == current['id']


@pytest.mark.parametrize('options', [{'mineru_mode':'pipeline'},{'pdf_force_scanned':'true'},{'unknown':True}])
def test_invalid_options_do_not_create_an_attempt(world, monkeypatch, options):
    doc, *_ = completed(world); alternative(world, monkeypatch)
    response = select_engine(world, doc, options=options)
    assert response.status_code == 422, response.text
    assert details(world, doc)['sequence'] == 1


def test_switch_back_creates_third_attempt_and_remote_options(world, monkeypatch):
    doc, step, provider, runner = completed(world); alternative(world, monkeypatch)
    assert select_engine(world, doc).status_code == 200
    second = details(world, doc); tick(world, UUID(second['step_id']), runner)
    assert select_engine(world, doc, 'mineru_cloud', options={'mineru_mode':'pipeline'}).status_code == 200
    third = details(world, doc)
    assert third['sequence'] == 3 and third['previous_attempt_id'] == second['id']
    assert third['mineru_mode'] == 'pipeline' and third['remote_batch_id'] is None
    tick(world, UUID(third['step_id']), runner); tick(world, UUID(third['step_id']), runner)
    assert details(world, doc)['phase'] == 'completed'
    assert provider.creates == 2 and provider.uploads == 2
    assert claim_step(world[2], step, 'old-delivery', 60) is None


def test_rebuild_in_progress_blocks_reselection(world, monkeypatch):
    doc, *_ = completed(world); alternative(world, monkeypatch); request_rebuild(world, doc)
    response = select_engine(world, doc)
    assert response.status_code == 409 and response.json()['code'] == 'parsing_busy'


def test_progress_resolves_historical_index_execution_not_current_attempt(world, monkeypatch, tmp_path):
    from app.modules.tasks.models import TaskStage
    doc, old_chunk, index_step = confirmed(world, tmp_path)
    old = details(world, doc)
    alternative(world, monkeypatch)
    assert select_engine(world, doc).status_code == 200
    new = details(world, doc)
    run(world, index_step, Embedding(), Store())
    with Session(world[2]) as session:
        rows = session.scalars(select(TaskStage).where(TaskStage.step_id == index_step, TaskStage.parent_id.is_(None))).all()
        assert rows and all(row.attempt_id == UUID(old['id']) for row in rows)
        generation = session.scalar(select(ProcessingGeneration).where(ProcessingGeneration.attempt_id == UUID(old['id'])))
        assert generation is not None
        assert all(row.generation_id == generation.id and row.attempt_id != UUID(new['id']) for row in rows)


@pytest.mark.parametrize('explicit,inherited,expected', [(True,False,True),(False,True,False),(None,True,True),(None,None,False)])
def test_xlsx_reselection_resolves_header_option_into_new_snapshot(world, monkeypatch, explicit, inherited, expected):
    from pathlib import Path
    from app.modules.knowledge_bases.models import KnowledgeBase
    from app.modules.tasks.models import TaskStep
    from app.modules.ingestion.service import ParserRunner
    from app.modules.tasks.durable import finish_acceptance
    from app.processing.engines import registry
    from support.documents import upload
    from support.parsing import Provider
    sample = Path(__file__).resolve().parents[3] / 'test-data/xlsx/01-procurement-items.xlsx'
    world[4].upload_max_file_bytes = 100000
    world[4].upload_max_batch_bytes = 200000
    world[1].put_artifact = lambda key, stream, size, media_type: world[1].put(key, stream, size)
    # Start with a failed other-engine attempt; the replacement uses real builtin XLSX.
    failed = LocalEngine(world[4], formats=('xlsx',), behavior='error'); failed.name = 'markitdown'
    monkeypatch.setitem(registry.ENGINES, 'markitdown', lambda settings, **kwargs: failed)
    response = upload(world, files=[(sample.name,sample.read_bytes())], mineru_mode=None, parser_overrides={'xlsx':'markitdown'})
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(world[2]) as session:
        acceptance = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2],acceptance,'accept',60)
    assert finish_acceptance(world[2],acceptance,'accept',epoch,queue_parser=True)
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider(); runner = ParserRunner(world[2],world[4],world[1],provider)
    tick(world,step,runner)
    assert task(world,doc)['status'] == 'failed'
    if inherited is not None:
        with Session(world[2]) as session, session.begin():
            kb = session.get(KnowledgeBase,UUID(world[3]))
            kb.processing_defaults = {**kb.processing_defaults,'xlsx_first_row_as_header':inherited}
    options = {} if explicit is None else {'xlsx_first_row_as_header':explicit}
    response = select_engine(world,doc,options=options)
    assert response.status_code == 200,response.text
    current = details(world,doc)
    assert current['options'] == {'xlsx_first_row_as_header':expected}
    with Session(world[2]) as session:
        snapshot = session.get(ParsingAttempt,UUID(current['id'])).config_snapshot
        origin = 'reparse_override' if explicit is not None else 'knowledge_base_default' if inherited is not None else 'system_default'
        assert snapshot['parser']['sources']['xlsx_first_row_as_header'] == origin
    tick(world,UUID(current['step_id']),runner)
    assert task(world,doc)['status'] == 'awaiting_review',task(world,doc)
    assert provider.creates == provider.uploads == 0


@pytest.mark.parametrize('format', ['png', 'jpg', 'docx', 'pptx'])
def test_reselected_mineru_attempt_and_zip_replay_use_persisted_context(world, monkeypatch, format):
    from pathlib import Path
    from app.modules.ingestion.models import ParsingArtifact
    from app.modules.ingestion.service import ParserRunner
    from app.modules.tasks.durable import finish_acceptance
    from app.modules.tasks.models import TaskStep
    from app.processing.engines import ParserInput, registry
    from app.processing.engines.mineru import MinerUEngine
    from app.processing.engines.mineru.output import _office_units
    from app.processing.formats import registry as formats
    from support.documents import upload
    from support.parsing import Provider, archive

    sample = next((Path(__file__).resolve().parents[3] / 'test-data' / format).glob('*.' + format))
    content = sample.read_bytes()
    world[4].upload_max_file_bytes = 2 * 1024 * 1024
    world[4].upload_max_batch_bytes = 4 * 1024 * 1024
    world[1].put_artifact = lambda key, stream, size, media_type: world[1].put(key, stream, size)
    # Start with another engine's failure, never a silently changed route.
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('builtin', (format,), availability=lambda settings: None)
    failed = LocalEngine(world[4], formats=(format,), behavior='error'); failed.name = 'builtin'
    monkeypatch.setitem(registry.ENGINES, 'builtin', lambda settings, **kwargs: failed)
    response = upload(world, files=[(sample.name, content)], mineru_mode=None, parser_overrides={format:'builtin'})
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(world[2]) as session:
        accepted = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2], accepted, 'accept-rp1-en6', 60)
    assert finish_acceptance(world[2], accepted, 'accept-rp1-en6', epoch, queue_parser=True)
    with Session(world[2]) as session:
        original_step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider(); provider.states = ['done']
    tick(world, original_step, ParserRunner(world[2], world[4], world[1], provider))
    assert task(world, doc)['status'] == 'failed'
    old = details(world, doc)
    if format in {'docx', 'pptx'}:
        # Q28 keeps these declared routes closed; rejection must preserve the prior attempt.
        response = select_engine(world, doc, 'mineru_cloud', options={'mineru_mode':'pipeline'})
        assert response.status_code == 422
        assert '来源覆盖验收未通过' in response.text
        assert details(world, doc) == old
        assert provider.creates == provider.uploads == provider.downloads == 0
        return
    assert select_engine(world, doc, 'mineru_cloud', options={'mineru_mode':'pipeline'}).status_code == 200
    current = details(world, doc)
    assert current['sequence'] == 2 and current['previous_attempt_id'] == old['id']
    with Session(world[2]) as session:
        snapshot = session.get(ParsingAttempt, UUID(current['id'])).config_snapshot
    contexts = []
    original_to_output = MinerUEngine.to_output
    def capture(self, data, source):
        contexts.append(source)
        return original_to_output(self, data, source)
    monkeypatch.setattr(MinerUEngine, 'to_output', capture)
    if format in {'docx', 'pptx'}:
        units, _ = _office_units(ParserInput(content, sample.name, format, None), world[4])
        text = chr(10).join(unit.text for unit in units)
    else:
        text = '设备编号EQ-003 状态待校准'
    provider.result = archive(text)
    step = UUID(current['step_id'])
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    assert task(world, doc)['status'] == 'awaiting_review', task(world, doc)
    assert details(world, doc)['id'] == current['id']
    # New visual attempts replay acquired evidence; Office can still replay its ZIP.
    with Session(world[2]) as session, session.begin():
        envelope = session.scalar(select(ParsingArtifact).where(
            ParsingArtifact.attempt_id == UUID(current['id']), ParsingArtifact.name == '__parsed_output.json'))
        assert envelope is not None
        if format not in {'png', 'jpg'}:
            session.delete(envelope)
    world[4].mineru_api_key = ''
    _, generation = request_rebuild(world, doc)
    assert generation['attempt_id'] == current['id']
    tick(world, UUID(generation['step_id']), ParserRunner(world[2], world[4], world[1]))
    generations = world[0].get('/api/v1/documents/' + doc['id'] + '/generations').json()
    assert next(row for row in generations if row['id'] == generation['id'])['status'] == 'completed'
    assert len(contexts) == (1 if format in {'png', 'jpg'} else 2)
    for source in contexts:
        assert (source.content, source.filename, source.format, source.page_count) == (content, sample.name, format, None)
        assert source.options == {'mineru_mode':'pipeline'}
        assert source.config_snapshot == snapshot and source.config_snapshot['parser']['engine'] == 'mineru_cloud'
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks?limit=100').json()['items']
    kind = {'png':'image', 'jpg':'image', 'docx':'block', 'pptx':'slide'}[format]
    assert any(location['locator']['kind'] == kind for chunk in chunks for location in chunk['source_locations'])
    assert provider.creates == provider.uploads == provider.downloads == 1
