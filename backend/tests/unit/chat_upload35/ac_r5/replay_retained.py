"""AC-R5 read-only retained replay; never upgrades old evidence with new units."""
import argparse
import base64
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, read_json, require, write_new
from observations import scoped
from replay import replay
from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.mineru.output import non_pdf_zip_to_output
from app.processing.normalization.output import deserialize_output
from app.processing.normalization.pipeline import process_result


def producer_replay(root, extension, runtime):
    path = root / 'ac-qa35-raw-r2' / ('attachment-' + extension + '.raw.json')
    index = read_json(path.with_name('attachment-' + extension + '.index.json'))
    require(digest(path.read_bytes()) == index['raw_sha256'], 'retained raw hash mismatch')
    raw = read_json(path)
    require(digest(canonical_bytes(raw['http_journal'])) == index['http_journal_sha256'], 'retained journal hash mismatch')
    observation = read_json(root / 'observations-q2-r2' / (raw['run']['id'] + '.json'))
    scope = dict(run_id=raw['run']['id'], session_id=raw['session']['id'], runtime=runtime, provenance='live_observation')
    artifacts = {}
    for blob in observation['artifact_receipts']:
        value = scoped(blob, 'artifact', **scope)
        data = base64.b64decode(value['body_base64'], validate=True)
        require(digest(data) == value['sha256'], 'retained artifact hash mismatch')
        if value['name'] in artifacts:
            require(artifacts[value['name']] == data, 'conflicting retained artifact')
        artifacts[value['name']] = data
    saved = deserialize_output(artifacts['__parsed_output.json'])
    original = base64.b64decode(raw['original']['body_base64'], validate=True)
    require(digest(original) == raw['source']['source_hash'], 'original source hash mismatch')
    data = artifacts['__raw_result.zip']
    with ZipFile(BytesIO(data)) as archive:
        layout_name = next(n for n in archive.namelist() if n.endswith('content_list.json'))
        layout = json.loads(archive.read(layout_name))
        note_records = [(i, field, at, note) for i, item in enumerate(layout)
                        for field in ('image_footnote', 'table_footnote')
                        for at, note in enumerate([item[field]] if isinstance(item.get(field), str) else item.get(field, []))
                        if isinstance(note, str) and note.strip()]
    source = ParserInput(original, raw['source']['filename'], 'jpg' if extension == 'jpeg' else extension, None,
        config_snapshot={'parser_runtime': {'adapter_version': 'mineru-cloud-v1'}})
    output = non_pdf_zip_to_output(data, None, Settings(_env_file=None), source=source)
    new_notes = []
    for i, field, at, note in note_records:
        if note not in output.markdown:
            continue
        matches = [u for u in output.units if u.text == note and u.source_id == f'mineru:image:{i}:{field}:{at}']
        require(len(matches) == 1, 'exact provider footnote missing from new conversion')
        require(matches[0].locator.model_dump(exclude_none=True) == dict(kind='image', resource=raw['source']['filename']), 'footnote claims unverified geometry/page')
        require(not any(u.text == note for u in saved.units), 'old evidence unexpectedly contains footnote')
        new_notes.append(matches[0].model_dump(mode='json', exclude_none=True))
    # Reuse the captured OCR result as data only; no recognition/model call.
    captured_ocr = [u for u in saved.units if (u.source_id or '').startswith('mineru:vision:')]
    output.units.extend(deepcopy(captured_ocr))
    output.markdown = chr(10).join([output.markdown, *[u.text for u in captured_ocr]]).strip()
    require(output.markdown == saved.markdown, 'offline producer replay changed adopted body')
    normalized = process_result(output, None, Settings(_env_file=None), lambda name: '/offline/' + name)
    for unit in new_notes:
        at = normalized['markdown'].index(unit['text'])
        require(any(v['start'] <= at < v['end'] for v in normalized['locations']), 'new provider note not mapped')
    return dict(extension=extension, original_sha256=digest(original), raw_sha256=digest(path.read_bytes()),
                provider_zip_sha256=digest(data), saved_output_sha256=digest(artifacts['__parsed_output.json']),
                provider_layout_sha256=digest(artifacts[layout_name]), new_notes=new_notes,
                old_units=len(saved.units), new_units=len(output.units), adopted_text_unchanged=True,
                captured_ocr_reused=True, executed_http=False, executed_model=False, fresh_parse_qa=False,
                old_acceptance_evidence_upgraded=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--retained-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--semantic', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    specs = read_json(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa/questions.json')['cases']
    reports = []
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('offline only')), patch.object(socket, 'create_connection', side_effect=AssertionError('offline only')):
        for version, extensions, observations, runtime_name in [
            ('r2', ['pdf', 'png', 'jpg', 'jpeg', 'xmind'], 'observations-q2-r2', 'ac-runtime-r2.json'),
            ('r1', ['html', 'htm', 'pptx'], 'observations-q2', 'ac-runtime-q2.json')]:
            runtime = read_json(args.retained_root / runtime_name)
            directory = observations + '-semantic-s1' if args.semantic else observations
            report = replay(source=args.retained_root / ('ac-qa35-raw-' + version),
                output=args.output / version, runtime=runtime, observations=args.retained_root / directory, live=True,
                specs=[s for s in specs if s['id'].removeprefix('attachment-') in extensions])
            reports.append(dict(version=version, results=report['results'], checker_passed=report['checker_passed'],
                                live_passed=report['live_passed'], final_ac_passed=False))
        producer = [producer_replay(args.retained_root, ext, read_json(args.retained_root / 'ac-runtime-r2.json')) for ext in ['png', 'jpg', 'jpeg']]
    result = dict(retained_replays=reports, producer_replays=producer, executed_http=False, executed_model=False, final_ac_passed=False)
    write_new(args.output / 'ac-r5-summary.json', result, preparation_only=False)
    print(json.dumps(dict(output=str(args.output), retained=[dict(version=r['version'], results=r['results']) for r in reports],
                          producer=[dict(extension=p['extension'], new_notes=p['new_notes']) for p in producer]), ensure_ascii=False))


if __name__ == '__main__':
    main()
