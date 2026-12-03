"""AC-P: offline audit by default; live execution requires explicit runtime and local observations."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from common import HERE, ContractBlocked, InvalidEvidence, read_json, validate_runtime, write_new
from audit import audit
from adapters import BLOCKERS, FrozenQ2Adapter
from plan import build_plan

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run',action='store_true',help='list bounded network actions without opening a connection')
    parser.add_argument('--execute',action='store_true',help='requires new AC authorization, base URL, runtime, output and frozen adapter')
    parser.add_argument('--base-url',help='explicit service origin, e.g. http://127.0.0.1:PORT; no implicit default')
    parser.add_argument('--runtime',type=Path)
    parser.add_argument('--output',type=Path,help='create-once evidence file for offline mode; dedicated new directory for future live AC')
    parser.add_argument('--check',type=Path,help='check retained normalized evidence; offline/synthetic never becomes live')
    parser.add_argument('--observations',type=Path,help='local per-run observation receipts directory; required for execute')
    args=parser.parse_args(argv)
    try:
        if args.execute:
            if not(args.base_url and args.runtime and args.output):
                parser.error('--execute requires --base-url, --runtime and --output')
            if args.dry_run or args.check:
                parser.error('--execute cannot combine with --dry-run/--check')
            result=audit()
            if not result['offline_audit_passed']:
                raise InvalidEvidence('fixture audit failed before network')
            from live import execute
            collected=execute(base_url=args.base_url,runtime=read_json(args.runtime),output=args.output,adapter=FrozenQ2Adapter(args.observations),plan=build_plan())
            print(json.dumps(dict(collection_complete=collected['collection_complete'],actual_calls=collected['actual_calls'],completed=len(collected['cases']),acceptance_passed=False),ensure_ascii=False))
            return 0 if collected['collection_complete'] else 3
        if args.base_url or args.runtime or args.observations:
            parser.error('--base-url/--runtime/--observations are only accepted with --execute; offline audit never contacts them')
        result=dict(audit=audit(),plan=build_plan(),blockers=BLOCKERS)
        if args.check:
            from checker import summarize
            bundle=read_json(args.check)
            result['checker']=summarize(bundle['cases'],read_json(HERE/'questions.json')['cases'],live=False)
        if args.output:
            write_new(args.output,result)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result['audit']['offline_audit_passed'] and (not args.check or result['checker']['checker_passed']==35) else 2
    except (InvalidEvidence,OSError) as error:
        calls=getattr(error,'actual_calls',dict(http=0,main_model=0,ocr=0,mineru=0))
        print(json.dumps(dict(status='blocked' if isinstance(error,ContractBlocked) else 'failed',reason=str(error),executed_http=calls['http']>0,actual_calls=calls,live_passed=0),ensure_ascii=False))
        return 3 if isinstance(error,ContractBlocked) else 2

if __name__=='__main__':
    raise SystemExit(main())
