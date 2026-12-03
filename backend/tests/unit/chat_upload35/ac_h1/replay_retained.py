"""New offline HTML parse from retained bytes; never upgrade frozen QA evidence."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, read_json, require
from observations import scoped
from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.builtin import BuiltinEngine
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.pipeline import process_result


def replay(root, output):
    runtime = read_json(root / 'ac-runtime-q2.json')
    results = []
    for extension in ['html', 'htm']:
        path = root / 'ac-qa35-raw-r1' / ('attachment-' + extension + '.raw.json')
        index_path = path.with_name('attachment-' + extension + '.index.json')
        raw_bytes, index_bytes = path.read_bytes(), index_path.read_bytes()
        raw, index = json.loads(raw_bytes), json.loads(index_bytes)
        require(digest(raw_bytes) == index['raw_sha256'], 'retained raw hash mismatch')
        require(digest(canonical_bytes(raw['http_journal'])) == index['http_journal_sha256'], 'journal hash mismatch')
        original = base64.b64decode(raw['original']['body_base64'], validate=True)
        require(digest(original) == raw['source']['source_hash'], 'original source hash mismatch')
        observation_path = root / 'observations-q2' / (raw['run']['id'] + '.json')
        observation_bytes = observation_path.read_bytes()
        observation = json.loads(observation_bytes)
        artifacts = {}
        for blob in observation['artifact_receipts']:
            value = scoped(blob, 'artifact', run_id=raw['run']['id'], session_id=raw['session']['id'],
                           runtime=runtime, provenance='live_observation')
            data = base64.b64decode(value['body_base64'], validate=True)
            require(digest(data) == value['sha256'], 'artifact hash mismatch')
            require(value['name'] not in artifacts, 'duplicate artifact')
            artifacts[value['name']] = data
        saved_bytes = artifacts['__parsed_output.json']
        saved = deserialize_output(saved_bytes)
        require(saved.raw_artifact.data == original, 'frozen envelope original bytes mismatch')
        require(artifacts['__raw_result.html'] == original, 'retained raw HTML mismatch')
        settings = Settings(_env_file=None)
        source = ParserInput(original, raw['source']['filename'], 'html', None)
        fresh = BuiltinEngine(settings).parse(source)
        require(fresh.raw_artifact.data == original, 'fresh original changed')
        require(fresh.markdown == saved.markdown, 'fixture adopted parser text changed')
        require(fresh.resources == saved.resources, 'fixture image bytes changed')
        old_units = [u.model_dump(exclude_none=True) for u in saved.units]
        new_units = [u.model_dump(exclude_none=True) for u in fresh.units]
        added = [unit for unit in new_units if unit not in old_units]
        require(len(added) == 1 and all(unit in new_units for unit in old_units), 'unexpected source unit change')
        require(added == [dict(text='设备巡检记录与区域示意',
                              locator=dict(kind='block', block_index=11, block_kind='paragraph'))], 'authored alt/block mismatch')
        old_normalized = process_result(saved, None, settings, lambda name: '/offline/' + name)
        normalized = process_result(fresh, None, settings, lambda name: '/offline/' + name)
        require(old_normalized['markdown'] == normalized['markdown'], 'unit fix altered normalized text')
        alt = added[0]['text']
        at = normalized['markdown'].index(alt)
        alt_locations = [v for v in normalized['locations'] if v['start'] <= at and v['end'] >= at + len(alt)]
        require(len(alt_locations) == 1 and alt_locations[0]['locator'] == added[0]['locator'], 'new authored alt not mapped')
        require(not any(alt in unit['text'] for unit in old_units), 'old envelope already contains alt')
        require(deserialize_output(serialize_output(saved)) == saved, 'old envelope mutated')
        normalized_artifact = dict(markdown=normalized['markdown'], locations=normalized['locations'],
                                   resources=normalized['resources'], diagnostics=normalized['diagnostics'],
                                   pipeline_version=normalized['pipeline_version'])
        case_output = output / extension
        case_output.mkdir()
        (case_output / 'new-parsed-output.json').write_bytes(serialize_output(fresh))
        (case_output / 'new-normalized.json').write_bytes(canonical_bytes(normalized_artifact))
        require(path.read_bytes() == raw_bytes and index_path.read_bytes() == index_bytes
                and observation_path.read_bytes() == observation_bytes, 'retained input changed')
        results.append(dict(extension=extension, original_sha256=digest(original), raw_sha256=digest(raw_bytes),
                            observation_sha256=digest(observation_bytes), old_envelope_sha256=digest(saved_bytes),
                            new_envelope_sha256=digest(serialize_output(fresh)), new_normalized_sha256=digest(canonical_bytes(normalized_artifact)),
                            old_units=len(old_units), new_units=len(new_units), added_units=added,
                            old_frozen_block_11_status=next(s['status'] for s in raw['source']['segments'] if s['locator'].get('block_index')==11),
                            new_block_11_status=next(s.status for s in fresh.segments if getattr(s.locator, 'block_index', None)==11),
                            old_reprocessed_locations=len(old_normalized['locations']), new_locations=len(normalized['locations']),
                            alt_locations=alt_locations, resource_locations=normalized['resources'][0]['source_locations'],
                            parser_markdown_unchanged=True, image_bytes_unchanged=True, retained_inputs_unchanged=True,
                            old_acceptance_evidence_upgraded=False, fresh_parse_qa=False))
    return dict(schema_version=1, executed_http=False, executed_model=False, offline_new_parse=True,
                final_ac_passed=False, app_source=str(Path(__import__('app').__file__).resolve()), results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retained-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('offline replay network forbidden')), \
         patch.object(socket, 'create_connection', side_effect=AssertionError('offline replay network forbidden')):
        summary = replay(args.retained_root, args.output)
    data = canonical_bytes(summary)
    (args.output / 'ac-h1-summary.json').write_bytes(data)
    print(json.dumps(dict(summary_path=str(args.output / 'ac-h1-summary.json'),
                          summary_sha256=hashlib.sha256(data).hexdigest(), results=summary['results']), ensure_ascii=False))


if __name__ == '__main__':
    main()
