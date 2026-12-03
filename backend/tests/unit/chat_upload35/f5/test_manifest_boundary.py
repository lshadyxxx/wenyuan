from pathlib import Path
import json
import hashlib

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.normalization.output import ParsedOutput, deserialize_output, serialize_output
from app.processing.normalization.result import validate_output_manifest, validate_result

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/P0-S'


def tiff_output():
    manifest = (ROOT / 'two-pages.tiff.source-manifest.json').read_bytes()
    raw = (ROOT / 'two-pages.tiff').read_bytes()
    resources = {f'images/page-{n}.png': (ROOT / f'images/page-{n}.png').read_bytes() for n in (1, 2)}
    units = [dict(text=f'TIFF page {n}', locator=dict(kind='image', resource=name)) for n, name in enumerate(resources, 1)]
    return ParsedOutput(markdown='\n\n'.join(unit['text'] for unit in units), resources=resources,
        units=units, segments=[dict(locator=unit['locator'], status='ok') for unit in units],
        diagnostics=[], artifacts={'source-manifest.json': manifest},
        raw_artifact=dict(data=raw, extension='tiff', media_type='image/tiff'))


def test_tiff_manifest_survives_serialization_and_normalization():
    output = deserialize_output(serialize_output(tiff_output()))
    expected = hashlib.sha256(output.raw_artifact.data).hexdigest()
    manifest = validate_output_manifest(output, expected_original_sha256=expected, settings=Settings(_env_file=None))
    assert manifest.entries[1].target.page_number == 2
    assert validate_result(output, None, Settings(_env_file=None))['parse_outcome'] == 'succeeded'


@pytest.mark.parametrize('fault', ['original', 'derived', 'missing_resource', 'unmapped', 'page_bounds', 'expected_hash'])
def test_shared_boundary_rejects_invalid_provenance(fault):
    output = tiff_output()
    expected = None
    if fault == 'original':
        output.raw_artifact.data = b'wrong original'
    elif fault == 'derived':
        output.resources['images/page-2.png'] = b'wrong derived'
    elif fault == 'missing_resource':
        output.resources.pop('images/page-2.png')
    elif fault == 'unmapped':
        output.units[0].locator.resource = 'images/unmapped.png'
    elif fault == 'page_bounds':
        manifest = json.loads(output.artifacts['source-manifest.json'])
        manifest['entries'][1]['target']['page_number'] = 3
        output.artifacts['source-manifest.json'] = json.dumps(manifest).encode()
    else:
        expected = '0' * 64
    with pytest.raises(ParserError) as caught:
        validate_output_manifest(output, expected_original_sha256=expected, settings=Settings(_env_file=None))
    assert caught.value.code == 'invalid_layout'


def test_archive_replay_requires_retained_decoded_member_bytes():
    raw = (ROOT / 'two-chapters.epub').read_bytes()
    manifest_bytes = (ROOT / 'two-chapters.epub.source-manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    from io import BytesIO
    from zipfile import ZipFile
    with ZipFile(BytesIO(raw)) as archive:
        members = {entry['target']['member']['filename']: archive.read(entry['target']['member']['filename']) for entry in manifest['entries']}
    units = [dict(text=f'chapter {n}', locator=entry['locator']) for n, entry in enumerate(manifest['entries'], 1)]
    output = ParsedOutput(markdown='chapter 1\n\nchapter 2', resources={}, units=units,
        segments=[dict(locator=unit['locator'], status='ok') for unit in units], diagnostics=[],
        artifacts={**members, 'source-manifest.json': manifest_bytes},
        raw_artifact=dict(data=raw, extension='epub', media_type='application/epub+zip'))
    assert validate_output_manifest(output).original.sha256 == hashlib.sha256(raw).hexdigest()
    output.artifacts.pop(next(iter(members)))
    with pytest.raises(ParserError):
        validate_output_manifest(output)


def test_extraction_json_retains_independent_original_for_replay():
    output = tiff_output()
    original = output.raw_artifact.data
    output.artifacts['source-original.bin'] = original
    output.raw_artifact.data = b'{"ocr": "page text"}'
    output.raw_artifact.extension = 'json'
    output.raw_artifact.media_type = 'application/json'
    output = deserialize_output(serialize_output(output))
    assert validate_output_manifest(output, original_data=original).original.sha256 == hashlib.sha256(original).hexdigest()
    with pytest.raises(ParserError):
        validate_output_manifest(output, original_data=b'other upload')
    output.artifacts['source-original.bin'] = b'tampered'
    with pytest.raises(ParserError):
        validate_output_manifest(output)
    output.artifacts.pop('source-original.bin')
    with pytest.raises(ParserError):
        validate_output_manifest(output)


@pytest.mark.parametrize('code', ['encrypted_file', 'file_type_mismatch'])
def test_extended_rejection_codes_survive_subprocess_allowlist(code):
    from app.processing.engines.errors import ERROR_CODES, public_error_message
    assert code in ERROR_CODES
    assert public_error_message(code)
