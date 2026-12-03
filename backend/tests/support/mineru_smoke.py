"""Opt-in real MinerU probe; credentials come only from process settings.

Run from backend: python tests/support/mineru_smoke.py --output <temp-dir>
Artifacts may contain source text. Never put the output directory in the repository.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
from pathlib import Path
import sys

# Resolve this worktree before a shared editable installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import time
from uuid import uuid4

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.integrations.mineru import MinerUClient

from app.processing.normalization.result import read_archive
from app.processing.engines import ParserInput
from app.processing.engines.mineru import MinerUEngine
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.chunking.config import resolve_config
from app.processing.chunking.core import chunk_document


def probe(format, mode, output, wait_seconds):
    settings = Settings(_env_file=None)
    source = next((Path(__file__).resolve().parents[3] / 'test-data' / format).glob('*.' + format))
    client = MinerUClient(settings)
    result = {'format': format, 'mode': mode, 'status': 'unverified'}
    try:
        attempt = str(uuid4())
        result['stage'] = 'create'
        batch, url = client.create(attempt, source.name, mode)
        result['stage'] = 'upload'
        client.upload(url, source.read_bytes())
        result['stage'] = 'poll'
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            item = client.poll(batch, attempt, source.name)
            if item['state'] == 'failed':
                result['reason'] = 'provider_parse_failed'
                return result
            if item['state'] == 'done':
                result['stage'] = 'download'
                data = client.download(item['full_zip_url'])
                files = read_archive(data, settings)
                (output / (format + '-' + mode + '.zip')).write_bytes(data)
                result.update(status='provider_completed', files=list(files))
                for name, content in files.items():
                    if name.endswith('content_list.json'):
                        layout = json.loads(content)
                        result['layout_type'] = type(layout).__name__
                        result['layout_keys'] = sorted({key for entry in layout if isinstance(entry, dict) for key in entry}) if isinstance(layout, list) else list(layout)
                        result['block_count'] = len(layout)
                        result['page_indices'] = sorted({entry['page_idx'] for entry in layout if isinstance(entry, dict) and type(entry.get('page_idx')) is int}) if isinstance(layout, list) else []
                original = ParserInput(source.read_bytes(), source.name, format, None)
                assessment = assess(data, original, settings)
                result.update(assessment)
                result['adapter_checked'] = True
                return result
            time.sleep(3)
        result['reason'] = 'parser_wait_timeout'
    except ParserError as error:
        result['reason'] = error.code
        status = re.search(r'HTTP ([0-9]{3})', error.message)
        if status:
            result['http_status'] = int(status.group(1))
    except Exception as error:
        result['reason'] = type(error).__name__
    return result


def assess(data, original, settings):
    output = MinerUEngine(settings).to_output(data, original)
    parsed = process_result(output, None, settings, lambda name: '/private/' + name)
    chunks = chunk_document(parsed['markdown'], resolve_config({}))
    expected_kind = {'png': 'image', 'jpg': 'image', 'docx': 'block', 'pptx': 'slide'}[original.format]
    kinds = sorted({location['locator']['kind'] for location in parsed['locations']})
    if not chunks['chunks'] or kinds != [expected_kind]:
        raise ParserError('invalid_layout', '真实样本未产生预期的草稿或来源定位')
    markers = ('EQ-003',) if original.format in {'png', 'jpg'} else ('2514.00',)
    if not all(marker in parsed['markdown'] for marker in markers):
        raise ParserError('invalid_markdown', '真实样本关键字段缺失')
    if deserialize_output(serialize_output(output)) != output:
        raise ParserError('artifact_integrity_failed', '共享结果重放与原产出不一致')
    return {'adapter_outcome': output.outcome, 'chunks': len(chunks['chunks']),
        'locations': len(parsed['locations']), 'locator_kinds': kinds,
        'failed_segments': sum(segment.status == 'failed' for segment in output.segments),
        'unverified_segments': sum(segment.provider_status == 'unverified' for segment in output.segments),
        'sample_markers_present': True, 'replay_equal': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--wait-seconds', type=int, default=600)
    parser.add_argument('--replay', action='store_true', help='Assess saved real ZIPs without another provider submission')
    args = parser.parse_args()
    settings = Settings(_env_file=None)
    if not args.replay and (not settings.mineru_base_url or not settings.mineru_api_key):
        print(json.dumps({'mineru': 'not_configured'}))
        return 2
    root = Path(__file__).resolve().parents[3]
    output = args.output.resolve()
    if output == root or root in output.parents:
        parser.error('output must be outside the repository')
    output.mkdir(parents=True, exist_ok=True)
    pairs = [(format, mode) for format in ('png', 'jpg', 'docx', 'pptx') for mode in ('vlm', 'pipeline')]
    if args.replay:
        results = []
        for format, mode in pairs:
            source = next((root / 'test-data' / format).glob('*.' + format))
            original = ParserInput(source.read_bytes(), source.name, format, None)
            row = {'format': format, 'mode': mode, 'status': 'unverified'}
            try:
                data = (output / (format + '-' + mode + '.zip')).read_bytes()
                row.update(assess(data, original, settings))
                row.update(status='provider_completed', adapter_checked=True)
            except ParserError as error:
                row['reason'] = error.code
            except Exception as error:
                row['reason'] = type(error).__name__
            results.append(row)
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda pair: probe(*pair, output, args.wait_seconds), pairs))
    (output / ('replay-results.json' if args.replay else 'provider-results.json')).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(results, ensure_ascii=False))
    return 0 if all(item.get('adapter_checked') for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
