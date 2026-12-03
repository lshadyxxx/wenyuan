"""Real application/storage workflow, fake external MinerU and vision services."""
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ingestion.models import ParsingAttempt
from app.modules.ingestion.service import ParserRunner
from app.modules.tasks.durable import claim_step, finish_acceptance
from app.modules.tasks.models import TaskStep
from support.documents import upload, world
from support.generations import request_rebuild
from support.parsing import Provider, tick, task
from support.review import check, confirmation
from support.vision import vision_server


def prepare(world, remote):
    client, store, database, _, settings = world
    settings.upload_max_file_bytes = 2 * 1024 * 1024
    settings.upload_max_batch_bytes = 4 * 1024 * 1024
    settings.embedding_model_max_input_bytes = 8192
    settings.vision_model_base_url = remote.base_url
    settings.vision_model_name = 'test-vision'
    settings.vision_model_api_key = 'test-only'
    store.put_artifact = lambda key, stream, size, media: store.put(key, stream, size)
    original = Path(__file__).resolve().parents[3] / 'test-data/png/01-equipment-inspection.png'
    response = upload(world, files=[(original.name, original.read_bytes())])
    assert response.status_code == 201, response.text
    doc = response.json()['documents'][0]
    with Session(database) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.task_id == UUID(doc['task']['id'])))
    epoch = claim_step(database, step, 'accept-vision', 60)
    assert finish_acceptance(database, step, 'accept-vision', epoch, queue_parser=True)
    with Session(database) as session:
        step = session.scalar(select(TaskStep.id).where(TaskStep.kind == 'parse_document'))
    from io import BytesIO
    import json
    from zipfile import ZipFile
    data = BytesIO()
    text = '设备 EQ-003。检查温度 23.6，压力 0.50。'
    with ZipFile(data, 'w') as archive:
        archive.writestr('full.md', text)
        archive.writestr('sample_content_list.json', json.dumps([
            {'type': 'text', 'text': text},
            {'type': 'image', 'bbox': [45, 378, 946, 730], 'page_idx': 0}]))
    provider = Provider()
    provider.result, provider.states = data.getvalue(), ['done']
    runner = ParserRunner(database, settings, store, provider)
    tick(world, step, runner)
    return doc, step, runner, provider


def test_model_failure_requires_explicit_missing_acceptance_through_review_api(world):
    with vision_server('unused', 401) as remote:
        doc, step, runner, _ = prepare(world, remote)
        tick(world, step, runner)
    assert task(world, doc)['status'] == 'awaiting_review'
    page = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
    assert page['items'] and 'EQ-003' in page['items'][0]['content']
    row = check(world, page['items'][0])
    missing = row['chunk']['missing_segments']
    assert len(missing) == 1 and missing[0]['error_code'] == 'vision_authentication_failed'
    assert missing[0]['locator']['bbox'] == [.045, .378, .946, .730]
    url = '/api/v1/chunks/' + row['chunk']['id'] + '/confirm'
    rejected = world[0].post(url, json=confirmation(row, True))
    assert rejected.status_code == 422 and rejected.json()['code'] == 'missing_content_not_accepted'
    accepted = world[0].post(url, json={**confirmation(row, True), 'accept_missing_content': True})
    assert accepted.status_code == 200, accepted.text


def test_saved_supplement_survives_storage_retry_and_rebuild_without_model_call(world):
    with vision_server('网关 GW-01') as remote:
        doc, step, runner, provider = prepare(world, remote)
        world[1].fail_at = world[1].put_count + 3
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'waiting_parser'
        assert len(remote.requests) == 1
        tick(world, step, runner)
        assert task(world, doc)['status'] == 'awaiting_review'
        assert len(remote.requests) == 1
        with Session(world[2]) as session:
            attempt = session.scalar(select(ParsingAttempt))
            assert attempt.config_snapshot['parser_runtime']['figure_ocr']['max_regions'] == 8
        _, generation = request_rebuild(world, doc)
        world[4].vision_model_api_key = ''
        tick(world, UUID(generation['step_id']), runner)
        page = world[0].get('/api/v1/documents/' + doc['id'] + '/chunks').json()
        assert any('GW-01' in row['content'] for row in page['items'])
        assert len(remote.requests) == 1
        assert provider.creates == provider.uploads == provider.downloads == 1

def test_rebuild_fails_if_new_visual_evidence_is_missing_instead_of_retranscribing(world):
    from app.modules.ingestion.models import ParsingArtifact
    with vision_server('网关 GW-01') as remote:
        doc, step, runner, provider = prepare(world, remote)
        tick(world, step, runner)
        with Session(world[2]) as session, session.begin():
            session.delete(session.scalar(select(ParsingArtifact).where(ParsingArtifact.name == '__parsed_output.json')))
        _, generation = request_rebuild(world, doc)
        tick(world, UUID(generation['step_id']), runner)
        generations = world[0].get('/api/v1/documents/' + doc['id'] + '/generations').json()
        failed = next(item for item in generations if item['id'] == generation['id'])
        assert failed['status'] == 'failed' and failed['error_code'] == 'saved_artifact_missing'
        assert len(remote.requests) == 1
        assert provider.downloads == provider.creates == 1
