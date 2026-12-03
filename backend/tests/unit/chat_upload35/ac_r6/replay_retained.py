"""Read-only real R2 PDF replay; never changes receipts or claims fresh QA."""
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
from checker import validate_locations
from normalization_proof import project_normalized, validate_alternative_sources
from observations import scoped
from replay import replay


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--retained-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    root=args.retained_root
    specs=[s for s in read_json(Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa/questions.json')['cases'] if s['id']=='attachment-pdf']
    runtime=read_json(root/'ac-runtime-r2.json')
    raw_path=root/'ac-qa35-raw-r2/attachment-pdf.raw.json'
    raw=read_json(raw_path)
    index=read_json(raw_path.with_name('attachment-pdf.index.json'))
    require(digest(raw_path.read_bytes())==index['raw_sha256'],'retained raw hash mismatch')
    require(digest(canonical_bytes(raw['http_journal']))==index['http_journal_sha256'],'retained journal hash mismatch')
    obs_path=root/'observations-q2-r2-semantic-s1'/(raw['run']['id']+'.json')
    obs=read_json(obs_path)
    scope=dict(run_id=raw['run']['id'],session_id=raw['session']['id'],runtime=runtime,provenance='live_observation')
    source=deepcopy(raw['source'])
    source_receipt=scoped(obs['source_context_receipts'][0],'source_context',**scope)
    bundle=source_receipt['bundle']
    source['normalization_evidence']={k:deepcopy(bundle[k]) for k in ('text','content_hash','locations')}
    artifacts=[]
    for blob in obs['artifact_receipts']:
        item=scoped(blob,'artifact',**scope)
        data=base64.b64decode(item['body_base64'],validate=True)
        require(digest(data)==item['sha256'],'artifact byte hash mismatch')
        artifacts.append(dict(item,receipt_sha256=blob['sha256']))
    refs=[]
    with patch.object(socket.socket,'connect',side_effect=AssertionError('offline only')),patch.object(socket,'create_connection',side_effect=AssertionError('offline only')):
        # Unmodified live adapter/checker verifies HTTP/index/receipt/fact gates.
        strict=replay(source=root/'ac-qa35-raw-r2',output=args.output/'strict',runtime=runtime,observations=root/'observations-q2-r2-semantic-s1',live=True,specs=specs)
        for original in raw['context']['included']:
            ref=deepcopy(original)
            ref['source_locations']=project_normalized(ref,source,bundle)
            validate_locations(ref,source,specs[0]['source_expectation'])
            refs.append(ref)
        validate_alternative_sources(dict(source=source,source_references=refs,original=raw['original'],resources=artifacts))
    alternatives=[dict(ref_no=ref['ref_no'],**v) for ref in refs for v in ref['source_locations'] if 'source_candidates' in v]
    review=scoped(obs['semantic_review_receipt'],'semantic_review',**scope)
    result=dict(normalization_proof_passed=True, source_units_rebuilt_from_provider_bytes=True,
        strict_results=strict['results'], semantic_review_verdict=review['verdict'], semantic_review_notes=review['notes'],
        original_sha256=raw['source']['source_hash'],raw_sha256=index['raw_sha256'],http_journal_sha256=index['http_journal_sha256'],
        observations_sha256=digest(obs_path.read_bytes()),source_context_receipt_sha256=obs['source_context_receipts'][0]['sha256'],
        semantic_review_receipt_sha256=obs['semantic_review_receipt']['sha256'],
        provider_zip_sha256=next(a['sha256'] for a in artifacts if a['name']=='__raw_result.zip'),
        pre_merge_layout_sha256=next(a['sha256'] for a in artifacts if a['name']=='layout.json'),
        full_text_sha256=bundle['content_hash'],source_units_sha256=digest(canonical_bytes(source['units'])),
        normalized_full_text_characters=len(bundle['text']),adopted_spans=[dict(ref_no=r['ref_no'],start=r['span_start'],end=r['span_end'],
        content_sha256=digest(r['actual_text'].encode()),non_whitespace_coverage_complete=True) for r in refs],
        alternatives=alternatives,executed_http=False,executed_model=False,fresh_parse_qa=False,
        old_acceptance_evidence_upgraded=False,final_ac_passed=False)
    write_new(args.output/'ac-r6-summary.json',result,preparation_only=False)
    print(json.dumps(dict(output=str(args.output),normalization_proof_passed=True,strict_results=strict['results'],
                         semantic_review_verdict=review['verdict'],alternative_rows=len(alternatives),final_ac_passed=False),ensure_ascii=False))


if __name__=='__main__':
    main()
