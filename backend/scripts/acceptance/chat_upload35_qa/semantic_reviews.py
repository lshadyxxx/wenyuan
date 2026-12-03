"""Package manually authored semantic reviews of retained AC answers, offline only.

No verdict is inferred here: decisions must already name every actual raw case.
The original exporter adds scoped, hashed receipts to NEW observation directories.
Strict adapters/checker remain authoritative for full live-provenance acceptance.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import importlib.util
from pathlib import Path

from checker import contains
from citation_oracle import CITATION
from common import HERE, canonical_bytes, digest, read_json, require, utc_now, write_new
from fact_support import reviewed_support
from observations import DirectoryObservations, json_receipt
from replay import replay

SCOPES = {
    'r1': ('ac-qa35-raw-r1', 'observations-q2', 'observations-raw-q2', 'ac-runtime-q2.json', 'observations-q2-semantic-s1'),
    'r2': ('ac-qa35-raw-r2', 'observations-q2-r2', 'observations-raw-r2', 'ac-runtime-r2.json', 'observations-q2-r2-semantic-s1'),
}


def inventory(root):
    paths = [root/'export_observations.py']
    for raw, observations, observer, runtime, _ in SCOPES.values():
        paths.append(root/runtime)
        for name in (raw, observations, observer):
            paths.extend(p for p in (root/name).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    return {str(p.relative_to(root)).replace(chr(92), '/'): digest(p.read_bytes()) for p in sorted(set(paths))}


def source_matches(units, phrase, tolerant):
    return [dict(unit_index=i, **u) for i, u in enumerate(units) if contains(u['text'], phrase, tolerant) and (phrase != '0' or '数量' in u['text'])]


def execute(root, report_dir, decisions_path):
    root, report_dir = Path(root).resolve(), Path(report_dir).resolve()
    decisions_file = read_json(decisions_path)
    reviewer = decisions_file['reviewer']
    decisions = decisions_file['decisions']
    require(reviewer and decisions_file['reviewed_on'], 'named reviewer and review date required')
    before = inventory(root)
    module_spec = importlib.util.spec_from_file_location('retained_ac_observation_exporter', root/'export_observations.py')
    exporter = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(exporter)
    specs = read_json(HERE/'questions.json')['cases']
    audit, results = [], {}
    for round_name, (raw_name, old_name, observer_name, runtime_name, output_name) in SCOPES.items():
        runtime = read_json(root/runtime_name)
        raw_paths = sorted((root/raw_name).glob('attachment-*.raw.json'))
        selected = [d for d in decisions if d['round'] == round_name]
        require({d['case_id'] for d in selected} == {p.name.removesuffix('.raw.json') for p in raw_paths}, 'review case set differs from retained scope')
        require(len(selected) == len(raw_paths), 'duplicate semantic decision')
        reviews, round_specs = {}, []
        for path in raw_paths:
            raw = read_json(path)
            case_id = path.name.removesuffix('.raw.json')
            decision = next(d for d in selected if d['case_id'] == case_id)
            require(digest(path.read_bytes()) == decision['raw_sha256'], 'reviewed raw bytes changed')
            spec = next(s for s in specs if s['id'] == case_id)
            round_specs.append(spec)
            run = raw.get('run')
            entry = deepcopy(decision)
            entry['question'] = spec['question']
            entry['required_facts'] = spec['answer_required_text']
            if run is None:
                require(decision['run_id'] is None and decision['verdict'] == 'blocked', 'missing run cannot receive semantic pass')
                audit.append(entry)
                continue
            require(run['id'] == decision['run_id'], 'reviewed run identity changed')
            require(digest(run['content'].encode('utf-8')) == decision['answer_sha256'], 'reviewed answer changed')
            require(decision['verdict'] in ('pass', 'fail', 'blocked') and decision['notes'], 'explicit case verdict and notes required')
            supports = decision['fact_support']
            require(len({f['source_phrase'] for f in supports}) == len(supports), 'duplicate reviewed source fact')
            require({f['source_phrase'] for f in supports} <= set(spec['answer_required_text']), 'review changes author facts')
            if decision['verdict'] == 'pass':
                require(run['run_state'] == 'succeeded', 'original failed run cannot receive semantic pass')
                require({f['source_phrase'] for f in supports} == set(spec['answer_required_text']), 'pass must review every required fact')
            cited = {int(n) for n in CITATION.findall(run['content'])}
            for fact in supports:
                require(fact['answer_quote'] and fact['answer_quote'] in run['content'], 'quotation is not exact contiguous actual answer text')
                require(fact['ref_no'] in cited, 'review references uncited source')
                require(any(r['ref_no'] == fact['ref_no'] for r in run['source_references']), 'review source reference absent')
            review = dict(verdict=decision['verdict'], reviewer=reviewer, notes=decisions_file['reviewed_on']+' offline retained-answer review: '+decision['notes'], fact_support=supports)
            if decision['verdict'] == 'pass':
                case = dict(extension=spec['extension'], answer=run['content'], semantic_review=dict(**review, evidence_sha256=digest(canonical_bytes(review))))
                for phrase in spec['answer_required_text']:
                    reviewed_support(case, phrase, run['source_references'], contains=contains, tolerant=spec['source_expectation'].get('numeric_punctuation_insensitive', False), citation=CITATION)
            reviews[run['id']] = review
            units = raw['source']['units']
            tolerant = spec['source_expectation'].get('numeric_punctuation_insensitive', False)
            entry.update(answer=run['content'], original_run_state=run['run_state'], original_run_error=run.get('error'),
                         source_identity={k:raw['source'][k] for k in ('attachment_id','session_id','attempt_id','generation_id','source_hash')},
                         parsed_source_units=units, cited_actual_texts=[dict(ref_no=r['ref_no'], actual_text=r['actual_text'], source_locations=r['source_locations']) for r in run['source_references']],
                         fact_source_units={f:source_matches(units, f, tolerant) for f in spec['answer_required_text']})
            audit.append(entry)
        write_new(report_dir/('reviews-'+round_name+'.json'), reviews, preparation_only=False)
        output = root/output_name
        require(not output.exists(), 'semantic observation output must be NEW')
        exporter.export(root/observer_name, output, runtime, reviews)
        observations = DirectoryObservations(output)
        observations.preflight(runtime)
        # The original exporter must preserve all previously retained non-review bytes.
        for p in (root/old_name).glob('*.json'):
            exported = read_json(output/p.name)
            original = read_json(p)
            if p.name != 'capabilities.json':
                exported.pop('semantic_review_receipt', None)
                original.pop('semantic_review_receipt', None)
            require(exported == original, 'exporter changed prior non-review observations: '+p.name)
        for rid, review in reviews.items():
            envelope = observations.load(rid)
            receipt = json_receipt(envelope['semantic_review_receipt'])
            require(all(receipt[k] == v for k, v in review.items()), 'exported semantic review differs')
            require(receipt['integration_commit'] == runtime['integration_commit'], 'semantic review runtime changed')
        summary = replay(source=root/raw_name, output=root/('ac-qa35-replay-'+round_name+'-semantic-s1'),
                         runtime=runtime, observations=output, live=True, specs=round_specs)
        compact = dict(scope_cases=len(round_specs), semantic_counts=dict(Counter(d['verdict'] for d in selected)),
                       checker_passed=summary['checker_passed'], live_passed=summary['live_passed'],
                       acceptance_passed=summary['acceptance_passed'], final_ac_passed=summary['final_ac_passed'],
                       executed_http=summary['executed_http'], runtime_commit=runtime['integration_commit'],
                       observations_directory=str(output), replay_directory=str(root/('ac-qa35-replay-'+round_name+'-semantic-s1')),
                       summary_sha256=digest((root/('ac-qa35-replay-'+round_name+'-semantic-s1')/'replay-summary.json').read_bytes()),
                       outcomes=summary['outcomes'],
                       receipt_hashes={rid:observations.load(rid)['semantic_review_receipt']['sha256'] for rid in reviews})
        results[round_name] = compact
        write_new(report_dir/('replay-'+round_name+'.json'), compact, preparation_only=False)
    after = inventory(root)
    require(before == after, 'original retained evidence changed during semantic review')
    write_new(report_dir/'retained-input-hashes.json', dict(schema_version=1, all_original_inputs_unchanged=True, files=before), preparation_only=False)
    write_new(report_dir/'answer-source-audit.json', dict(schema_version=1, reviewer=reviewer, cases=audit), preparation_only=False)
    result = dict(schema_version=1, generated_at=utc_now(), executed_http=False, executed_model=False, original_inputs_unchanged=True,
                  checker_code_sha256={name:digest((HERE/name).read_bytes()) for name in ('adapters.py','checker.py','fact_support.py','fact_atoms.json','normalization_proof.py','replay.py','questions.json')},
                  decisions_sha256=digest(Path(decisions_path).read_bytes()), rounds=results)
    write_new(report_dir/'summary.json', result, preparation_only=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-root', type=Path, required=True)
    parser.add_argument('--report-dir', type=Path, required=True)
    parser.add_argument('--decisions', type=Path, required=True)
    args = parser.parse_args()
    result = execute(args.evidence_root, args.report_dir, args.decisions)
    print({key:{k:v for k,v in value.items() if k in ('scope_cases','semantic_counts','checker_passed','live_passed','summary_sha256')} for key,value in result['rounds'].items()})


if __name__ == '__main__':
    main()
