"""Versioned P0 catalog and evidence rules. Expected values never fill actual."""
from pathlib import Path
import hashlib
import json

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load_catalog():
    return json.loads((HERE / 'cases.v1.json').read_text(encoding='utf-8'))

def validate_catalog(catalog):
    cases = catalog['cases']
    expected_ids = {f'{prefix}-{i:02d}' for prefix, count in [('CB', 60), ('UX', 14), ('EX', 8)] for i in range(1, count + 1)}
    ids = [case['id'] for case in cases]
    if len(ids) != len(set(ids)) or set(ids) != expected_ids:
        raise ValueError('case IDs must be unique and cover CB/UX/EX exactly')
    for case in cases:
        if case['actual'] is not None or case['verdict'] is not None:
            raise ValueError('the catalog stores expectations only')
        source = case['source']
        if digest(ROOT / source['path']) != source['sha256']:
            raise ValueError('source revision drift: ' + case['id'])
        line = (ROOT / source['path']).read_text(encoding='utf-8').splitlines()[source['line'] - 1]
        if not line.startswith('| ' + case['id'] + ' |'):
            raise ValueError('source locator drift: ' + case['id'])
        if not case['expected']['next_step'] or not case['expected']['forbidden']:
            raise ValueError('missing expected behavior: ' + case['id'])
        app = case['applicability']
        if app['status'] == 'ready' and (not case['input']['question'] or not app['baseline_adapter']):
            raise ValueError('ready case requires an executable question and adapter')
        if app['status'] != 'ready' and not app['reason']:
            raise ValueError('unexecuted case requires a reason')
    return cases

def objective_checks(case, actual):
    """Only observable predicates; citation syntax is not semantic support."""
    if actual is None:
        return []
    results = []
    calls = actual['calls']
    message = actual['message']
    for check in case['expected']['objective_checks']:
        if check == 'run_succeeded':
            ok = message['run_state'] == 'succeeded'
        elif check == 'complete_attachment_input':
            coverage = message.get('turn_context', {}).get('coverage', {})
            ok = coverage.get('complete') is True and bool(message.get('source_references'))
        elif check == 'no_retrieval':
            ok = not any(call['operation'] in {'embed', 'search', 'rerank'} for call in calls)
        elif check == 'citations':
            ok = bool(message.get('source_references')) and '[' in message['content']
        elif check == 'retrieval_error':
            ok = message['run_state'] == 'failed' and message.get('error', {}).get('code') == 'retrieval_unavailable'
        elif check == 'no_evidence':
            ok = message['run_state'] == 'succeeded' and not message.get('source_references') and not any(c['operation'] == 'stream' for c in calls)
        elif check == 'related_questions':
            # Old chain has no structured field; suggestions in free text require review.
            results.append({'check': check, 'status': 'unavailable', 'reason': 'no structured related-question field; review answer separately'})
            continue
        else:
            raise ValueError('unknown check: ' + check)
        results.append({'check': check, 'status': 'pass' if ok else 'fail'})
    return results

def grade(case, actual):
    if actual is None:
        return None
    return 'fail' if any(c['status'] == 'fail' for c in objective_checks(case, actual)) else 'needs_review'

def summary(results):
    from collections import Counter
    counts = Counter(row['status'] for row in results)
    return {'total': len(results), 'by_status': dict(sorted(counts.items())),
            'graded_pass': sum(row['verdict'] == 'pass' for row in results),
            'graded_fail': sum(row['verdict'] == 'fail' for row in results),
            'ungraded': sum(row['verdict'] is None or row['verdict'] == 'needs_review' for row in results)}
