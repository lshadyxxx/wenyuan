"""Offline replay of create-once HTTP evidence; no urllib/client/DB operations.

The explicit --live flag validates live provenance; it cannot convert synthetic
receipts to live. Original collection artifacts are never modified.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from adapters import FrozenQ2Adapter, raw_index, bind_json
from checker import check_case, summarize
from common import ContractBlocked, HERE, InvalidEvidence, canonical_bytes, digest, read_json, require, validate_runtime, write_new


def replay(*, source, output, runtime, observations, live=False, specs=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    require(source.is_dir() and output != source and not output.is_relative_to(source), 'replay output must be a new directory outside original evidence')
    if live:
        validate_runtime(runtime, runtime['base_url'])
    adapter = FrozenQ2Adapter(observations)
    if live:
        adapter.preflight(runtime)
    specs = read_json(HERE/'questions.json')['cases'] if specs is None else specs
    require(0 < len(specs) <= 35, 'replay case budget exceeded')
    output.mkdir(parents=True, exist_ok=False)
    cases, outcomes = [], []
    for spec in specs:
        outcome = dict(case_id=spec['id'],status='blocked')
        retained = None
        try:
            index = read_json(source/(spec['id']+'.index.json'))
            require(index['case_id'] == spec['id'] and index['raw_filename'] == spec['id']+'.raw.json', 'replay case filename/identity mismatch')
            path = source/index['raw_filename']
            require(digest(path.read_bytes()) == index['raw_sha256'], 'original raw evidence file changed since collection')
            raw = read_json(path)
            require(digest(canonical_bytes(raw['http_journal'])) == index['http_journal_sha256'], 'original HTTP index changed since collection')
            # Reload only explicit coordinator observations; never mutate original raw/index.
            retained = deepcopy(raw)
            if not isinstance(raw.get('run'), dict):
                raw_index(raw)
                upload = bind_json(raw, 'upload', '/api/v1/sessions/'+raw['session']['id']+'/attachments')
                failures = [item.get('error') for item in upload.get('items', []) if item.get('error')]
                require(not failures, 'retained upload failed: '+json.dumps(failures,ensure_ascii=False))
                raise ContractBlocked('retained collection has no run; no model outcome can be inferred')
            retained['observations'] = adapter.supplementary_observations(raw['run']['id'])
            case = adapter.normalize(raw=retained,spec=spec,runtime=runtime,live=live,retain_unreviewed=True)
            result = check_case(case,spec,live=live)
            write_new(output/(spec['id']+'.json'),case,preparation_only=False)
            cases.append(case)
            status = 'blocked' if result.get('classification') == 'blocked' else 'completed'
            outcome.update(status=status,check=result,source_raw_sha256=index['raw_sha256'])
            if status == 'blocked':
                outcome['reason'] = '; '.join(result['errors'])

        except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
            outcome.update(status='blocked' if isinstance(error,ContractBlocked) else 'failed',reason=str(error),error_type=type(error).__name__)
        if retained is not None:
            write_new(output/(spec['id']+'.replay-input.json'),retained,preparation_only=False)
        outcomes.append(outcome)
        write_new(output/(spec['id']+'.result.json'),outcome,preparation_only=False)
    summary = summarize(cases,specs,live=live)
    # Report the actual retained failure, not a misleading synthetic 'missing'.
    for result,outcome in zip(summary['results'],outcomes):
        if outcome['status'] != 'completed':
            result.update(classification=outcome['status'],checker_passed=False,live_passed=False,errors=[outcome.get('reason','incomplete replay')])
    summary['checker_passed'] = sum(r['checker_passed'] for r in summary['results'])
    summary['live_passed'] = sum(r['live_passed'] for r in summary['results'])
    summary['acceptance_passed'] = False if any(o['status'] != 'completed' for o in outcomes) else summary['acceptance_passed']
    summary.update(replay=True,executed_http=False,outcomes=outcomes,source_directory=str(source))
    # This is only attachment35 checker status, not the independent 4-mode/lifecycle gate.
    summary['final_ac_passed'] = False
    write_new(output/'replay-summary.json',summary,preparation_only=False)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--runtime',type=Path,required=True)
    parser.add_argument('--observations',type=Path,required=True)
    parser.add_argument('--live',action='store_true',help='require live HTTP/model/observation provenance; never makes synthetic live')
    args = parser.parse_args(argv)
    try:
        result = replay(source=args.source,output=args.output,runtime=read_json(args.runtime),observations=args.observations,live=args.live)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if (result['live_passed'] if args.live else result['checker_passed']) == 35 else 3
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(json.dumps(dict(status='blocked' if isinstance(error,ContractBlocked) else 'failed',reason=str(error),executed_http=False,live_passed=0),ensure_ascii=False))
        return 3 if isinstance(error,ContractBlocked) else 2


if __name__ == '__main__':
    raise SystemExit(main())
