"""Opt-in public HTTP -> real MinerU -> drafts/source acceptance.

Uses a disposable SQLite database and private MinIO bucket, plus production
worker entrypoints driven locally (no broker). Credentials must be process env.
--candidate temporarily opens EN-6 formats in this process solely for acceptance;
production verification is registered only after the reported scenarios pass.
"""
import argparse
import hashlib
import json
import logging
from pathlib import Path
import socket
import sys
from threading import Thread
import time
from uuid import UUID, uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
import uvicorn

from app.bootstrap import create_app
from app.core.config import Settings
from app.db.base import Base
from app.integrations.minio import MinioObjectStore
from app.modules.ingestion.models import ParsingArtifact
from app.modules.tasks.models import TaskStep
from app.processing.formats import registry as formats
from app.processing.formats.mineru import availability
from app.worker.runtime import accept_source, parse_document

FORMATS = ('png', 'jpg', 'docx', 'pptx')


class AcceptanceFailure(Exception):
    def __init__(self, code):
        self.code = code


def require(condition, code):
    if not condition:
        raise AcceptanceFailure(code)


def json_response(response, status=200):
    if response.status_code != status:
        # Never include exception text, response bodies or provider URLs.
        raise AcceptanceFailure('http_' + str(response.status_code))
    return response.json()


def drive(settings, engine, task_id, deadline):
    while time.monotonic() < deadline:
        with Session(engine) as session:
            steps = [(step.id, step.kind, step.status) for step in
                session.scalars(select(TaskStep).where(TaskStep.task_id == UUID(task_id)))]
        pending = [(id, kind) for id, kind, status in steps if status == 'pending']
        if not pending:
            return
        for id, kind in pending:
            if kind == 'accept_source':
                accept_source(settings, str(id))
            elif kind == 'parse_document' or kind.startswith('reprocess:'):
                parse_document(settings, str(id))
        time.sleep(settings.mineru_poll_seconds)
    raise AcceptanceFailure('acceptance_timeout')


def source_check(client, doc, chunks, format, content):
    expected = {'png': 'image', 'jpg': 'image', 'docx': 'block', 'pptx': 'slide'}[format]
    locations = [location for chunk in chunks for location in chunk['source_locations']]
    require(locations and all(location['page'] is None and location['locator']['kind'] == expected for location in locations), 'wrong_source_locator')
    file_path = '/api/v1/files/' + doc['source_file_id'] + '?version=' + doc['sha256']
    original = client.get(file_path)
    require(original.status_code == 200 and hashlib.sha256(original.content).hexdigest() == doc['sha256'], 'source_bytes_mismatch')
    require(original.content == content, 'source_content_changed')
    head = client.head(file_path)
    require(head.status_code == 200 and int(head.headers['content-length']) == len(content), 'source_head_failed')
    ranged = client.get(file_path, headers={'Range': 'bytes=0-31'})
    require(ranged.status_code == 206 and ranged.content == content[:32], 'source_range_failed')
    for chunk in chunks:
        saved = json_response(client.get('/api/v1/chunks/' + chunk['id']))
        require(saved['content'] == chunk['content'] and saved['source_locations'] == chunk['source_locations'], 'chunk_source_read_mismatch')
    return locations


def exercise(pair, base_url, settings, engine, output, wait_seconds):
    format, mode = pair
    result = {'format': format, 'mode': mode, 'status': 'unverified'}
    root = Path(__file__).resolve().parents[3]
    sample = next((root / 'test-data' / format).glob('*.' + format))
    content = sample.read_bytes()
    try:
        with httpx.Client(base_url=base_url, timeout=120) as client:
            kb = json_response(client.post('/api/v1/knowledge-bases', json={'name': 'EN-6 ' + format + ' ' + mode}), 201)
            caps = json_response(client.get('/api/v1/upload-capabilities'))
            capability = next(item for item in caps['formats'] if item['format'] == format)
            provider = next(item for item in capability['engines'] if item['engine'] == 'mineru_cloud')
            require(provider['available'] and mode in provider['options']['mineru_mode']['values'], 'capability_not_open')
            overrides = {} if format in {'png', 'jpg'} else {format: 'mineru_cloud'}
            manifest = {'batch_id': str(uuid4()), 'mineru_mode': mode, 'parser_overrides': overrides}
            result['stage'] = 'public_upload'
            uploaded = json_response(client.post('/api/v1/knowledge-bases/' + kb['id'] + '/uploads',
                data={'manifest': json.dumps(manifest)}, files={'files': (sample.name, content, formats.BY_FORMAT[format].media_type)}), 201)
            doc = uploaded['documents'][0]
            require(doc['format'] == format and doc['parser']['engine'] == 'mineru_cloud', 'wrong_effective_route')
            require(doc['parser']['sources']['engine'] == ('system_default' if not overrides else 'upload_override'), 'wrong_route_source')
            result['stage'] = 'real_provider_worker'
            drive(settings, engine, doc['task']['id'], time.monotonic() + wait_seconds)
            state = json_response(client.get('/api/v1/tasks/' + doc['task']['id']))
            if state['status'] != 'awaiting_review':
                raise AcceptanceFailure(state.get('error_code') or state['status'])
            path = '/api/v1/documents/' + doc['id']
            result['stage'] = 'public_drafts_source'
            page = json_response(client.get(path + '/chunks?limit=100'))
            chunks = page['items']
            require(chunks and page['total'] == len(chunks), 'missing_drafts')
            marker = 'EQ-003' if format in {'png', 'jpg'} else '2514.00'
            require(any(marker in chunk['content'] for chunk in chunks), 'sample_marker_missing')
            locations = source_check(client, doc, chunks, format, content)
            generation = json_response(client.get(path + '/generations'))[0]
            require(generation['status'] == 'completed', 'generation_incomplete')
            parsing = json_response(client.get(path + '/parsing'))
            raw = next(item for item in parsing['artifacts'] if item['name'] == '__raw_result.zip')
            raw_bytes = client.get(path + '/artifacts/' + raw['id'])
            require(raw_bytes.status_code == 200 and hashlib.sha256(raw_bytes.content).hexdigest() == raw['sha256'], 'raw_evidence_changed')
            (output / (format + '-' + mode + '.zip')).write_bytes(raw_bytes.content)
            # Exercise public saved-result rebuild without an envelope. Only the
            # disposable test record is changed to model pre-envelope history.
            with Session(engine) as session, session.begin():
                envelope = session.scalar(select(ParsingArtifact).where(ParsingArtifact.attempt_id == UUID(parsing['id']),
                    ParsingArtifact.name == '__parsed_output.json'))
                require(envelope is not None, 'missing_envelope')
                session.delete(envelope)
            result['stage'] = 'raw_zip_replay'
            payload = {'chunking': {'child_size': 128}}
            preview = json_response(client.post(path + '/processing/preview', json=payload))
            rebuilt = json_response(client.post(path + '/processing/rebuild', json={**payload, 'preview_token': preview['preview_token']}), 202)
            # A fresh settings object with no live credentials proves reprocessing
            # uses saved originals/ZIP rather than create() or provider state.
            offline = settings.model_copy(update={'mineru_base_url': '', 'mineru_api_key': ''})
            parse_document(offline, rebuilt['step_id'])
            replayed = next(item for item in json_response(client.get(path + '/generations')) if item['id'] == rebuilt['id'])
            require(replayed['status'] == 'completed', 'raw_replay_failed')
            replay_chunks = json_response(client.get(path + '/chunks?limit=100'))['items']
            source_check(client, doc, replay_chunks, format, content)
            require(any(marker in chunk['content'] for chunk in replay_chunks), 'replay_marker_missing')
            require(replayed['diagnostics']['parse_outcome'] == generation['diagnostics']['parse_outcome'], 'replay_outcome_changed')
            result.update(status='passed', stage='completed', chunks=len(chunks), locations=len(locations),
                locator_kind=locations[0]['locator']['kind'], parse_outcome=generation['diagnostics']['parse_outcome'],
                unverified_segments=sum(item.get('provider_status') == 'unverified' for item in generation['diagnostics']['segments']),
                failed_segments=sum(item['status'] == 'failed' for item in generation['diagnostics']['segments']),
                sample_marker_present=True, source_api=True, source_range=True, raw_replay_without_credentials=True)
    except AcceptanceFailure as error:
        result['reason'] = error.code
    except Exception as error:
        result['reason'] = type(error).__name__
    (output / (format + '-' + mode + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--wait-seconds', type=int, default=600)
    parser.add_argument('--candidate', action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    root = Path(__file__).resolve().parents[3]
    if output == root or root in output.parents:
        parser.error('output must be outside repository')
    output.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    settings = Settings(_env_file=None, database_url='sqlite+aiosqlite:///' + (output / 'acceptance.sqlite3').as_posix(),
        minio_bucket='en6-' + uuid4().hex, outbox_dispatch_enabled=False, qa_executor_enabled=False, mineru_poll_seconds=2)
    if availability(settings):
        print(json.dumps({'mineru': 'not_configured'}))
        return 2
    if args.candidate:
        formats.register_verified('mineru_cloud', ('pdf', *FORMATS), availability=availability)
    engine = create_engine(settings.database_url.replace('sqlite+aiosqlite', 'sqlite+pysqlite'))
    Base.metadata.create_all(engine)
    store = MinioObjectStore(settings)
    server = None
    try:
        require(store.ready(), 'minio_not_private')
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        config = uvicorn.Config(create_app(settings), log_config=None, access_log=False)
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 20
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        require(server.started, 'api_start_failed')
        base_url = 'http://127.0.0.1:' + str(port)
        pairs = [(format, mode) for format in FORMATS for mode in ('vlm', 'pipeline')]
        # Serialize local DB writes; provider work remains real and bounded.
        results = [exercise(pair, base_url, settings, engine, output, args.wait_seconds) for pair in pairs]
        (output / 'public-results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        return 0 if all(item['status'] == 'passed' for item in results) else 1
    except AcceptanceFailure as error:
        print(json.dumps({'status': 'blocked', 'reason': error.code}))
        return 2
    except Exception as error:
        print(json.dumps({'status': 'blocked', 'reason': type(error).__name__}))
        return 2
    finally:
        if server:
            server.should_exit = True
            thread.join(timeout=10)
        engine.dispose()
        try:
            for item in store.client.list_objects(settings.minio_bucket, recursive=True):
                store.client.remove_object(settings.minio_bucket, item.object_name)
            store.client.remove_bucket(settings.minio_bucket)
            print(json.dumps({'temporary_minio_bucket': 'removed'}))
        except Exception as error:
            print(json.dumps({'temporary_minio_bucket': 'cleanup_failed', 'error_type': type(error).__name__}))
        store.close()


if __name__ == '__main__':
    raise SystemExit(main())
