"""Exact read-only R1 source proof replay; no fresh HTTP/model acceptance."""
import argparse
import base64
from copy import deepcopy
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, read_json, require, write_new
from normalization_proof import validate_authored_source_images
from observations import json_receipt
from replay import replay

EXTENSIONS = ('md','markdown','epub','mhtml')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--retained-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root, output = args.retained_root.resolve(), args.output.resolve()
    require(output != root and not output.is_relative_to(root/'ac-qa35-raw-r1'), 'output must not overwrite retained raw evidence')
    output.mkdir(parents=True, exist_ok=False)
    specs = [s for s in read_json(Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa/questions.json')['cases']
             if s['id'] in ['attachment-'+ext for ext in EXTENSIONS]]
    require(len(specs) == 4, 'selected four-format roster mismatch')
    runtime = read_json(root/'ac-runtime-q2.json')
    baseline = read_json(root/'final-replay-r1-r2/r1/replay-summary.json')
    paths = [root/'ac-runtime-q2.json', root/'observations-q2-semantic-s1/capabilities.json',
             root/'final-replay-r1-r2/r1/replay-summary.json']
    records = []
    for ext in EXTENSIONS:
        raw_path = root/f'ac-qa35-raw-r1/attachment-{ext}.raw.json'
        index_path = raw_path.with_name(f'attachment-{ext}.index.json')
        raw, index = read_json(raw_path), read_json(index_path)
        require(digest(raw_path.read_bytes()) == index['raw_sha256'], 'retained raw hash mismatch')
        require(digest(canonical_bytes(raw['http_journal'])) == index['http_journal_sha256'], 'retained journal hash mismatch')
        obs_path = root/'observations-q2-semantic-s1'/(raw['run']['id']+'.json')
        paths += [raw_path,index_path,obs_path,root/f'final-replay-r1-r2/r1/attachment-{ext}.result.json']
    before = {str(p.relative_to(root)):digest(p.read_bytes()) for p in paths}
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('offline only')), patch.object(
            socket, 'create_connection', side_effect=AssertionError('offline only')):
        strict = replay(source=root/'ac-qa35-raw-r1', output=output/'strict', runtime=runtime,
                        observations=root/'observations-q2-semantic-s1', live=True, specs=specs)
        for ext in EXTENSIONS:
            case_path = output/f'strict/attachment-{ext}.json'
            require(case_path.is_file(), 'strict projection failed before original-byte source validation: '+ext)
            case = read_json(case_path)
            validate_authored_source_images(case)
            raw = read_json(root/f'ac-qa35-raw-r1/attachment-{ext}.raw.json')
            obs_path = root/'observations-q2-semantic-s1'/(raw['run']['id']+'.json')
            obs = read_json(obs_path)
            require(case['source']['resources'] == raw['source']['resources'], 'replay changed resource descriptors')
            require(case['source']['segments'] == raw['source']['segments'], 'replay changed source segments')
            require(case['source']['units'] == raw['source']['units'], 'replay changed source units')
            require(case['semantic_review']['verdict'] == json_receipt(obs['semantic_review_receipt'])['verdict'], 'replay changed semantic verdict')
            mappings = [deepcopy(v) for ref in case['source_references'] for v in ref['source_locations']
                        if v.get('normalization_proof', {}).get('authored_alt')]
            records.append(dict(extension=ext, original_sha256=case['original']['sha256'],
                source_units_sha256=digest(canonical_bytes(case['source']['units'])),
                normalized_full_text_sha256=case['source']['normalization_evidence']['content_hash'],
                normalized_full_text_characters=len(case['source']['normalization_evidence']['text']),
                original_bytes_roster_full_text_and_descriptors_rebuilt=True,
                attachment_parse_status=case['attachment']['parse_status'],
                source_coverage=case['source']['coverage'], context_coverage=case['context']['coverage'],
                declared_missing_resources=[r for r in case['source']['resources'] if r['state']!='stored'],
                authored_image_mappings=mappings,
                semantic_review_verdict=case['semantic_review']['verdict'],
                semantic_review_receipt_sha256=obs['semantic_review_receipt']['sha256'],
                source_context_receipt_sha256=obs['source_context_receipts'][0]['sha256'],
                adopted_spans=[dict(start=r['span_start'],end=r['span_end'],non_whitespace_coverage_complete=True) for r in case['source_references']]))
    after = {str(p.relative_to(root)):digest(p.read_bytes()) for p in paths}
    require(before == after, 'retained input evidence changed during replay')
    report = dict(exact_inputs=dict(raw='ac-qa35-raw-r1',runtime='ac-runtime-q2.json',observations='observations-q2-semantic-s1',
                    comparison='final-replay-r1-r2/r1'),
        baseline_checker_passed=baseline['checker_passed'],baseline_total=len(baseline['results']),
        baseline_selected_results=[r for r in baseline['results'] if r['case_id'] in ['attachment-'+ext for ext in EXTENSIONS]],
        strict_results=strict['results'],checker_passed=strict['checker_passed'],live_provenance_passed=strict['live_passed'],
        original_evidence_unchanged=True,input_file_sha256s=before,records=records,
        executed_http=False,executed_model=False,fresh_parse_qa=False,
        replay_only=True,old_receipts_edited=False,final_ac_passed=False)
    write_new(output/'ac-r7-summary.json', report, preparation_only=False)
    print(json.dumps(dict(output=str(output),summary_sha256=digest((output/'ac-r7-summary.json').read_bytes()),
        checker_passed=report['checker_passed'],live_provenance_passed=report['live_provenance_passed'],
        baseline_checker_passed=baseline['checker_passed'],strict_results=strict['results'],final_ac_passed=False),ensure_ascii=False))
    return 0 if report['checker_passed']==report['live_provenance_passed']==4 else 3


if __name__ == '__main__':
    raise SystemExit(main())
