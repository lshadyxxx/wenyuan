"""Validate agent-reviewed observations without turning them into full routing acceptance."""
from pathlib import Path
import hashlib
import json

def review_summary(run, reviews):
    results=json.loads((run/'results.json').read_text(encoding='utf-8'))
    executed={r['id'] for r in results['results'] if r['status']=='executed'}
    ids=[r['id'] for r in reviews]
    if len(ids)!=len(set(ids)) or set(ids)!=executed:
        raise ValueError('review must cover exactly the executed cases')
    for review in reviews:
        file=run/review['id']/'actual.json'
        if review['actual_sha256']!=hashlib.sha256(file.read_bytes()).hexdigest():
            raise ValueError('review does not match observed response')
        if review['behavior_verdict'] not in {'pass','fail','partial','inconclusive'} or not review['reason']:
            raise ValueError('review requires a behavior verdict and reason')
        if review['full_case_verdict'] not in {'fail','not_assessable'}:
            raise ValueError('this old-chain run does not expose structured planner acceptance')
    from collections import Counter
    return {'executed':len(executed),'behavior':dict(Counter(r['behavior_verdict'] for r in reviews)),
            'full_case':dict(Counter(r['full_case_verdict'] for r in reviews)),
            'reviewer':'current agent; not independent or human business review'}

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args()
    reviews=json.loads((a.run/'assessment.json').read_text(encoding='utf-8'))['reviews']
    print(json.dumps(review_summary(a.run,reviews),ensure_ascii=False))
