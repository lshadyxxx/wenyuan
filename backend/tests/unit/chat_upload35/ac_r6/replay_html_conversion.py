"""Offline H1 conversion experiment; old raw/receipts remain authoritative."""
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
from normalization_proof import project_normalized, validate_authored_html_alts
from app.processing.normalization.output import deserialize_output
from replay import replay


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--retained-root',type=Path,required=True)
    parser.add_argument('--h1-output',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    specs=[s for s in read_json(Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa/questions.json')['cases'] if s['id'] in ('attachment-html','attachment-htm')]
    root=args.retained_root; reports=[]
    with patch.object(socket.socket,'connect',side_effect=AssertionError('offline only')),patch.object(socket,'create_connection',side_effect=AssertionError('offline only')):
        old=replay(source=root/'ac-qa35-raw-r1',output=args.output/'old-strict',runtime=read_json(root/'ac-runtime-q2.json'),observations=root/'observations-q2-semantic-s1',live=True,specs=specs)
        for extension in ('html','htm'):
            raw_path=root/'ac-qa35-raw-r1'/('attachment-'+extension+'.raw.json');raw=read_json(raw_path)
            index=read_json(raw_path.with_name('attachment-'+extension+'.index.json'))
            require(digest(raw_path.read_bytes())==index['raw_sha256'],'old raw bytes changed')
            require(digest(canonical_bytes(raw['http_journal']))==index['http_journal_sha256'],'old journal bytes changed')
            original=base64.b64decode(raw['original']['body_base64'],validate=True)
            require(digest(original)==raw['source']['source_hash'],'original HTML hash mismatch')
            path=args.h1_output/extension
            parsed_bytes=(path/'new-parsed-output.json').read_bytes();norm_bytes=(path/'new-normalized.json').read_bytes()
            parsed=deserialize_output(parsed_bytes);normalized=json.loads(norm_bytes)
            require(parsed.raw_artifact.data==original,'new conversion differs from retained original HTML bytes')
            source=dict(format=extension,filename=raw['source']['filename'],source_hash=digest(original),
                units=[u.model_dump(mode='json',exclude_none=True) for u in parsed.units],diagnostics=normalized['diagnostics'],
                resources=[dict(v,sha256=digest(parsed.resources[v['name']])) for v in normalized['resources']])
            bundle=dict(text=normalized['markdown'],locations=normalized['locations'],content_hash=digest(normalized['markdown'].encode()))
            source['normalization_evidence']=deepcopy(bundle)
            ref=dict(actual_text=bundle['text'],span_start=0,span_end=len(bundle['text']),text_offset_basis='normalized_full_text',location_status='located',precise_location=False)
            ref['source_locations']=project_normalized(ref,source,bundle)
            validate_locations(ref,source,dict(locator_kinds=['block']))
            validate_authored_html_alts(dict(source=source,source_references=[ref],original=raw['original']))
            proofs=[v for v in ref['source_locations'] if v.get('normalization_proof',{}).get('authored_alt')]
            require(len(proofs)==1,'fixture authored alt proof count changed')
            reports.append(dict(extension=extension,normalization_proof_passed=True,original_sha256=digest(original),
                old_raw_sha256=index['raw_sha256'],new_parsed_output_sha256=digest(parsed_bytes),new_normalized_sha256=digest(norm_bytes),
                normalized_text_sha256=bundle['content_hash'],source_units_sha256=digest(canonical_bytes(source['units'])),proofs=proofs,
                raw_source_altered=False,old_acceptance_evidence_upgraded=False,fresh_parse_qa=False))
    result=dict(new_offline_conversion_proofs=reports,old_strict_results=old['results'],executed_http=False,executed_model=False,final_ac_passed=False)
    write_new(args.output/'ac-r6-html-summary.json',result,preparation_only=False)
    print(json.dumps(dict(output=str(args.output),new_conversion_proofs=[dict(extension=r['extension'],normalization_proof_passed=True) for r in reports],old_strict_results=old['results'],final_ac_passed=False),ensure_ascii=False))


if __name__=='__main__':
    main()
