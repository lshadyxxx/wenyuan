"""Replay the AC-1 upload/parser/source smoke matrix against real services.

Read-only without --execute. Execution creates an isolated AC1-smoke KB,
uses real configured providers (billable), and leaves its documents for review.
This does not certify browser UX, indexing/QA, or recovery scenarios.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from uuid import uuid4

import httpx


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def content_checks(fmt: str, chunks: list[dict]) -> dict[str, bool]:
    text = chr(10).join(c['content'] for c in chunks)
    if fmt == 'csv':
        # Overlapping chunks repeat table rows. Count each item identifier once.
        items: dict[str, tuple[Decimal, Decimal]] = {}
        consistent = True
        for line in text.splitlines():
            cells = [s.strip() for s in line.strip().strip('|').split('|')]
            if len(cells) >= 5 and re.fullmatch(r'MAT-00[1-5]', cells[0]):
                values = (Decimal(cells[2]), Decimal(cells[4].replace(',', '')))
                consistent &= cells[0] not in items or items[cells[0]] == values
                items[cells[0]] = values
        return {
            'five_distinct_items': len(items) == 5,
            'overlap_rows_consistent': consistent,
            'quantity_total_51': sum(v[0] for v in items.values()) == 51,
            'amount_total_2514': sum(v[1] for v in items.values()) == Decimal('2514.00'),
        }
    words = (['EQ-003', '23.6', '0.50', 'GW-01'] if fmt in ('png', 'jpg')
             else ['A001', '26296'] if fmt == 'pdf'
             else ['MAT-001', '2514'] if fmt in ('json', 'xlsx')
             else ['2514', '0.50'])
    return {word: word in text.replace(',', '') for word in words}


def inspect(client: httpx.Client, case: dict, deadline_seconds: int) -> None:
    document = case['upload']['documents'][0]
    end = time.monotonic() + deadline_seconds
    while True:
        response = client.get('/tasks/' + document['task']['id'])
        response.raise_for_status()
        task = response.json()
        if task['status'] in ('awaiting_review', 'failed', 'needs_attention', 'waiting_timeout'):
            break
        if time.monotonic() >= end:
            case['timed_out'] = True
            break
        time.sleep(2)
    case['task'] = task
    for key, suffix in [('parsing', '/parsing'), ('draft', '/chunks?limit=100')]:
        response = client.get('/documents/' + document['id'] + suffix)
        response.raise_for_status()
        case[key] = response.json()
    response = client.get('/files/' + document['source_file_id'])
    case['original'] = {
        'http_status': response.status_code,
        'sha256': sha256(response.content).hexdigest(),
        'matches': response.status_code == 200 and sha256(response.content).hexdigest() == case['sha256'],
    }
    chunks = case['draft']['items']
    case['all_chunks_loaded'] = len(chunks) == case['draft']['total']
    case['locators'] = sorted({
        loc['locator']['kind'] for chunk in chunks for loc in chunk.get('source_locations', [])
    })
    case['key_checks'] = content_checks(case['format'], chunks)
    case['smoke_passed'] = (task['status'] == 'awaiting_review' and bool(chunks)
                            and bool(case['locators']) and case['all_chunks_loaded']
                            and case['original']['matches'])
    # Nondefault smoke is deliberately distinct from content parity.
    case['content_checks_passed'] = all(case['key_checks'].values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--fixtures', type=Path, default=Path(__file__).resolve().parents[2] / 'test-data')
    parser.add_argument('--output', type=Path, required=True, help='New evidence directory; must not exist')
    parser.add_argument('--execute', action='store_true', help='Create test KB and submit actual provider jobs')
    parser.add_argument('--include-nondefault', action='store_true')
    parser.add_argument('--timeout', type=int, default=600, help='Positive seconds per parsing job')
    parser.add_argument('--formats', nargs='+', choices=['pdf', 'docx', 'xlsx', 'pptx', 'txt',
                        'csv', 'json', 'markdown', 'html', 'png', 'jpg'])
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error('--timeout must be positive')
    # base_url ending in / preserves the /api/v1 prefix with relative requests.
    class ApiClient(httpx.Client):
        def request(self, method, url, **kwargs):
            return super().request(method, str(url).lstrip('/'), **kwargs)

    manifest = json.loads((args.fixtures / 'expected/fixtures-manifest.json').read_text(encoding='utf-8'))
    fixtures = {}
    for fixture in manifest['files']:
        fmt = 'markdown' if fixture['format'] == 'md' else fixture['format']
        if fmt in fixtures:
            continue
        data = (args.fixtures / fixture['path']).read_bytes()
        if sha256(data).hexdigest() != fixture['sha256']:
            parser.error('Fixture hash mismatch: ' + fixture['path'])
        fixtures[fmt] = (fixture, data)
    args.output.mkdir(parents=True, exist_ok=False)
    state = {
        'started_at': datetime.now(timezone.utc).isoformat(),
        'scope': 'real upload/parse/draft/locator/original smoke only; not full AC-1',
        'executed': args.execute, 'selected_formats': args.formats or list(fixtures),
        'cases': [], 'unavailable_defaults': [],
        'fixtures': [{'path': f['path'], 'sha256': f['sha256']} for f, _ in fixtures.values()],
    }
    with ApiClient(base_url=args.api.rstrip('/') + '/', timeout=60, follow_redirects=True) as client:
        response = client.get('/health/ready')
        response.raise_for_status()
        state['readiness'] = response.json()
        response = client.get('/upload-capabilities')
        response.raise_for_status()
        capabilities = response.json()
        save(args.output / 'capabilities.json', capabilities)
        if not args.execute:
            save(args.output / 'results.json', state)
            print('Read-only readiness/capability audit saved. Add --execute to upload.')
            return 0
        response = client.post('/knowledge-bases', json={
            'name': 'AC1-smoke-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S'),
            'description': 'Synthetic AC-1 smoke fixtures; retained for manual review',
        })
        response.raise_for_status()
        state['knowledge_base'] = response.json()
        save(args.output / 'results.json', state)
        for fmt in capabilities['formats']:
            if args.formats and fmt['format'] not in args.formats:
                continue
            for engine in fmt['engines']:
                if engine['engine'] == fmt['default_engine'] and not engine['available']:
                    state['unavailable_defaults'].append(fmt['format'])
                if not engine['available']:
                    continue
                default = engine['engine'] == fmt['default_engine']
                if not default and not args.include_nondefault:
                    continue
                fixture, data = fixtures[fmt['format']]
                case = {
                    'format': fmt['format'], 'engine': engine['engine'], 'default': default,
                    'fixture': fixture['path'], 'sha256': sha256(data).hexdigest(),
                }
                state['cases'].append(case)
                try:
                    upload_manifest = {'batch_id': str(uuid4()), 'mineru_mode': 'vlm', 'allow_duplicates': True}
                    if not default:
                        upload_manifest['parser_overrides'] = {case['format']: case['engine']}
                    response = client.post('/knowledge-bases/' + state['knowledge_base']['id'] + '/uploads',
                                           data={'manifest': json.dumps(upload_manifest)},
                                           files={'files': (Path(fixture['path']).name, data)})
                    case['upload_status'] = response.status_code
                    response.raise_for_status()
                    case['upload'] = response.json()
                    inspect(client, case, args.timeout)
                except (httpx.HTTPError, KeyError, ValueError, ArithmeticError) as exc:
                    # Avoid logging credentials, request headers, or endpoint errors with secrets.
                    case['error_type'] = type(exc).__name__
                    case['smoke_passed'] = False
                save(args.output / (case['format'] + '-' + case['engine'] + '.json'), case)
                save(args.output / 'results.json', state)
                print(case['format'], case['engine'], 'smoke=', case.get('smoke_passed'),
                      'content=', case.get('content_checks_passed'), flush=True)
    state['finished_at'] = datetime.now(timezone.utc).isoformat()
    state['smoke_passed'] = (bool(state['cases']) and not state['unavailable_defaults']
                             and all(c.get('smoke_passed', False) for c in state['cases']))
    state['default_content_passed'] = all(c.get('content_checks_passed', False)
                                          for c in state['cases'] if c['default'])
    save(args.output / 'results.json', state)
    return 0 if state['smoke_passed'] and state['default_content_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())