"""EN-6 public remote phases use persisted context across fresh runners."""
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from support.documents import upload, world
from support.parsing import Provider, archive, tick, task


@pytest.mark.parametrize('format', ['png', 'jpg', 'docx', 'pptx'])
def test_remote_phases_and_raw_replay_need_no_resubmission(world, format, monkeypatch):
    # Controlled historical adapter fixture, never a live acceptance declaration.
    if format in {'docx', 'pptx'}:
        from app.processing.formats import registry
        monkeypatch.setattr(registry, '_verified', dict(registry._verified))
        registry._verified['mineru_cloud'] |= {format}
    original = next((Path(__file__).resolve().parents[3] / 'test-data' / format).glob('*.' + format))
    world[4].upload_max_file_bytes = 2 * 1024 * 1024
    world[4].upload_max_batch_bytes = 4 * 1024 * 1024
    world[1].put_artifact = lambda key, stream, size, media_type: world[1].put(key, stream, size)
    response = upload(world, files=[(original.name, original.read_bytes())], parser_overrides={format: 'mineru_cloud'})
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(world[2]) as session:
        accepted = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2], accepted, 'accept-en6', 60)
    assert finish_acceptance(world[2], accepted, 'accept-en6', epoch, queue_parser=True)
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    if format in {'docx', 'pptx'}:
        from app.processing.engines.mineru.output import _office_units
        from app.processing.engines import ParserInput
        units, _ = _office_units(ParserInput(original.read_bytes(), original.name, format, None), world[4])
        text = chr(10).join(unit.text for unit in units)
    else:
        text = '设备编号EQ-003 状态待校准'
    provider.result = archive(text)
    provider.states = ['done']
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    assert task(world, doc)['status'] == 'waiting_parser'
    # A fresh runner has no memory from create()/upload().
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    assert task(world, doc)['status'] == 'awaiting_review'
    chunks = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()['items']
    kind = {'png': 'image', 'jpg': 'image', 'docx': 'block', 'pptx': 'slide'}[format]
    assert any(location['locator']['kind'] == kind for chunk in chunks for location in chunk['source_locations'])
    assert chunks[0]['source_locations'][0]['page'] is None
    assert provider.creates == provider.uploads == provider.downloads == 1
    with Session(world[2]) as session:
        assert session.scalar(select(ParsingAttempt)).parser == 'mineru_cloud'

    # Simulate a historical attempt with only its raw ZIP, not a saved envelope.
    # Replay must reconstruct context from Document/SourceFile and the attempt
    # snapshot, with no dependency on the provider or its live configuration.
    from app.modules.ingestion.models import ParsingArtifact
    from support.generations import request_rebuild
    with Session(world[2]) as session, session.begin():
        envelope = session.scalar(select(ParsingArtifact).where(ParsingArtifact.name == '__parsed_output.json'))
        session.delete(envelope)
        attempt = session.scalar(select(ParsingAttempt))
        attempt.config_snapshot = {**attempt.config_snapshot, 'parser_runtime': {
            **attempt.config_snapshot['parser_runtime'], 'adapter_version': 'mineru-cloud-v1'}}
    world[4].mineru_api_key = ''
    _, generation = request_rebuild(world, doc)
    tick(world, UUID(generation['step_id']), ParserRunner(world[2], world[4], world[1]))
    generations = world[0].get('/api/v1/documents/' + doc['id'] + '/generations').json()
    assert next(row for row in generations if row['id'] == generation['id'])['status'] == 'completed'
    replayed = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks?limit=100').json()['items']
    assert replayed
    assert any(location['locator']['kind'] == kind for chunk in replayed for location in chunk['source_locations'])
    assert provider.creates == provider.uploads == provider.downloads == 1


@pytest.mark.parametrize('failure', ['empty', 'provider_failed', 'corrupt_source'])
def test_image_failure_retains_recognition_semantics(world, failure):
    from app.modules.documents.models import SourceFile
    from app.modules.chunks.models import DraftSet
    original = next((Path(__file__).resolve().parents[3] / 'test-data/png').glob('*.png'))
    world[4].upload_max_file_bytes = 2 * 1024 * 1024
    world[4].upload_max_batch_bytes = 4 * 1024 * 1024
    world[1].put_artifact = lambda key, stream, size, media_type: world[1].put(key, stream, size)
    response = upload(world, files=[(original.name, original.read_bytes())])
    assert response.status_code == 201
    doc = response.json()['documents'][0]
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(world[2], step, 'accept-en6', 60)
    assert finish_acceptance(world[2], step, 'accept-en6', epoch, queue_parser=True)
    with Session(world[2]) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    provider = Provider()
    provider.result = archive('')
    provider.states = ['failed' if failure == 'provider_failed' else 'done']
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    if failure == 'corrupt_source':
        with Session(world[2]) as session:
            source = session.scalar(select(SourceFile))
            world[1].objects[source.object_key] = b'corrupt'
    tick(world, step, ParserRunner(world[2], world[4], world[1], provider))
    state = task(world, doc)
    assert state['status'] == 'failed'
    assert state['error_code'] == {'empty': 'no_text_content', 'provider_failed': 'provider_parse_failed',
        'corrupt_source': 'source_integrity_failed'}[failure]
    with Session(world[2]) as session:
        assert session.scalar(select(DraftSet)) is None


@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_verified_mineru_capabilities_keep_modes_and_configuration_gate(world, format):
    client, store, _, kb, settings = world
    def capability():
        item = next(item for item in client.get('/api/v1/upload-capabilities').json()['formats'] if item['format'] == format)
        return item, next(engine for engine in item['engines'] if engine['engine'] == 'mineru_cloud')
    item, engine = capability()
    assert engine['available'] and engine['reason'] is None
    assert engine['options']['mineru_mode'] == {'values': ['vlm', 'pipeline'], 'default': 'vlm'}
    if format in {'png', 'jpg'}:
        assert item['default_engine'] == 'mineru_cloud'
    settings.mineru_api_key = ''
    _, engine = capability()
    assert not engine['available'] and 'mineru_api_key' in engine['reason']
    original = next((Path(__file__).resolve().parents[3] / 'test-data' / format).glob('*.' + format))
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 4 * 1024 * 1024
    overrides = {} if format in {'png', 'jpg'} else {format: 'mineru_cloud'}
    rejected = upload(world, files=[(original.name, original.read_bytes())], parser_overrides=overrides)
    assert rejected.status_code == 422 and rejected.json()['code'] == 'parser_unavailable'
    assert rejected.json()['details']['engine'] == 'mineru_cloud'
    assert not store.objects and client.get('/api/v1/tasks').json()['total'] == 0


@pytest.mark.parametrize('format', ['docx', 'pptx'])
def test_unaccepted_office_route_rejected_before_storage_or_task(world, format):
    client, store, _, kb, settings = world
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 4 * 1024 * 1024
    capabilities = client.get('/api/v1/upload-capabilities').json()['formats']
    item = next(value for value in capabilities if value['format'] == format)
    route = next(value for value in item['engines'] if value['engine'] == 'mineru_cloud')
    assert not route['available'] and '来源覆盖验收未通过' in route['reason']
    assert any(value['available'] for value in item['engines'] if value['engine'] != 'mineru_cloud')
    original = next((Path(__file__).resolve().parents[3] / 'test-data' / format).glob('*.' + format))
    rejected = upload(world, files=[(original.name, original.read_bytes())], parser_overrides={format: 'mineru_cloud'})
    assert rejected.status_code == 422 and rejected.json()['code'] in {'parser_unavailable', 'unsupported_parser_format'}
    assert not store.objects and client.get('/api/v1/tasks').json()['total'] == 0
