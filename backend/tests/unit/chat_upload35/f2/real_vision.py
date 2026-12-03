"""Explicit opt-in: send only checked-in synthetic F2 samples to configured vision.

Run with --env-file pointing to the main checkout .env. Secrets remain in Settings
process memory; only synthetic OCR text and public failure codes are persisted.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import subprocess
from pathlib import Path

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.integrations.models.vision import VisionClient
from app.processing.engines import ParserInput
from app.processing.engines.builtin.extended_images import parse, availability
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.result import validate_output_manifest, validate_result
from app.processing.normalization.source_manifest import (
    SOURCE_MANIFEST_NAME, load_source_manifest, verify_source_manifest)

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F2'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', required=True)
    args = parser.parse_args()
    settings = Settings(_env_file=args.env_file)
    evidence = {'recorded_at': datetime.now(timezone.utc).isoformat(), 'synthetic_only': True,
                'actual_model_calls': True, 'samples': [], 'code_sha256': {
                    name: sha256((ROOT.parents[2] / name).read_bytes()).hexdigest() for name in [
                        'backend/app/processing/engines/builtin/extended_images.py',
                        'backend/app/processing/formats/probes/extended_images.py'] }}
    evidence['git_blob_sha256'] = {name: sha256(subprocess.check_output(
        ['git', 'show', ':' + name], cwd=ROOT.parents[2])).hexdigest()
        for name in evidence['code_sha256']}
    target = ROOT / 'real-vision-evidence.json'
    def save():
        target.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')
    if availability(settings):
        evidence['status'] = 'blocked'; evidence['reason'] = 'vision_not_configured_or_decoder_unavailable'
        save(); return 1
    client = VisionClient(settings)
    samples = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))['samples'][:5]
    for sample in samples:
        filename = sample['filename']
        data = (ROOT / filename).read_bytes()
        item = {'filename': filename, 'sha256': sha256(data).hexdigest()}
        try:
            output = parse(ParserInput(data, filename, filename.split('.')[-1], None), settings, client=client)
            output = deserialize_output(serialize_output(output))
            manifest = load_source_manifest(output.artifacts[SOURCE_MANIFEST_NAME])
            saved_original = output.artifacts['source-original.bin']
            assert saved_original == data
            assert (output.raw_artifact.extension, output.raw_artifact.media_type) == ('json', 'application/json')
            raw = json.loads(output.raw_artifact.data)
            assert raw['format'] == filename.split('.')[-1]
            assert raw['actual_frames'] == sample['actual_frames']
            validate_output_manifest(output, expected_original_sha256=item['sha256'], settings=settings)
            item['replay_original_sha256'] = sha256(saved_original).hexdigest()
            item['replay_original_verified'] = True
            item['raw_ocr_json_preserved'] = True
            verify_source_manifest(manifest, original_data=saved_original, derived_data=output.resources,
                original_page_count=sample['actual_frames'],
                locators=[i.locator for i in [*output.units, *output.segments]])
            item['recognized_text'] = output.markdown
            item['segment_statuses'] = [s.status for s in output.segments]
            item['errors'] = [s.error_code for s in output.segments if s.error_code]
            item['manifest_sha256'] = manifest.sha256
            if sample['expected_text']:
                result = validate_result(output, None, settings)
                matched = all(text in result['markdown'] for text in sample['expected_text'])
                excluded = all(text not in result['markdown'] for text in sample['excluded_text'])
                item['status'] = 'passed' if matched and excluded else 'failed_content_assertion'
            else:
                try:
                    validate_result(output, None, settings)
                    item['status'] = 'failed_expected_empty'
                except ParserError as error:
                    item['status'] = 'passed' if error.code == 'no_text_content' else 'blocked'
                    item['normalization_code'] = error.code
        except ParserError as error:
            item['status'] = 'blocked'; item['error_code'] = error.code
        evidence['samples'].append(item)
        save()
    evidence['status'] = 'passed' if all(i['status'] == 'passed' for i in evidence['samples']) else 'blocked_or_failed'
    save()
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
