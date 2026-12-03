"""Real image decode/provenance with injected OCR control-flow evidence only."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct

from PIL import Image
import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin.extended_images import FORMAT_HANDLERS, availability, parse
from app.processing.formats.probes import extended_images as probe
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.normalization.output import deserialize_output, serialize_output
from app.processing.normalization.result import validate_output_manifest, validate_result
from app.processing.normalization.source_manifest import (
    SOURCE_MANIFEST_NAME, load_source_manifest, lookup_source_manifest, verify_source_manifest)

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F2'
SAMPLES = [('animated.gif', 'gif'), ('two-pages.tiff', 'tiff'), ('text.bmp', 'bmp'), ('text.webp', 'webp')]


def config(**kwargs):
    return Settings(_env_file=None, vision_model_base_url='http://synthetic.invalid',
        vision_model_name='injected-test-only', vision_model_api_key='test-only', **kwargs)


class OCR:
    def __init__(self, *values):
        self.values, self.calls = list(values), []

    def transcribe(self, data, media_type):
        assert media_type == 'image/png'
        with Image.open(BytesIO(data)) as image:
            assert image.format == 'PNG' and image.mode == 'RGB'
            image.load()
        self.calls.append(data)
        value = self.values.pop(0) if self.values else 'synthetic text'
        if isinstance(value, Exception):
            raise value
        return value


def run(filename, format, model=None, settings=None):
    data = (ROOT / filename).read_bytes()
    return parse(ParserInput(data, filename, format, None), settings or config(), client=model or OCR())


@pytest.mark.parametrize('filename,format', SAMPLES)
def test_real_decode_replay_normalize_and_every_source_mapping(filename, format, tmp_path):
    original = (ROOT / filename).read_bytes()
    probe.inspect(ROOT / filename, {'max_image_pixels': 1000000, 'max_expanded_bytes': 4000000, 'max_archive_entries': 10}, format)
    output = run(filename, format)
    saved = tmp_path / 'parsed-output.json'
    saved.write_bytes(serialize_output(output))
    replay = deserialize_output(saved.read_bytes())
    assert replay == output
    assert replay.artifacts['source-original.bin'] == original
    assert set(replay.artifacts) == {SOURCE_MANIFEST_NAME, 'source-original.bin'}
    assert set(replay.resources) == {f'images/page-{n:04d}.png' for n in range(1, 3 if format == 'tiff' else 2)}
    assert (replay.raw_artifact.extension, replay.raw_artifact.media_type) == ('json', 'application/json')
    raw = json.loads(replay.raw_artifact.data)
    assert raw['format'] == format
    assert raw['actual_frames'] == (2 if format in {'gif', 'tiff'} else 1)
    assert [s['text'] for s in raw['segments']] == [u.text for u in replay.units]
    assert replay.raw_artifact.data != replay.artifacts['source-original.bin']
    validate_output_manifest(replay, expected_original_sha256=sha256(original).hexdigest(), settings=config())
    normalized = validate_result(replay, None, config())
    assert normalized['parse_outcome'] == 'succeeded'
    assert normalized['locations'] and all(normalized['readable_images'].values())
    assert normalized['files']['source-original.bin'] == original
    assert 'source-original.bin' not in normalized['readable_images']
    manifest = load_source_manifest(normalized['files'][SOURCE_MANIFEST_NAME])
    assert manifest.original.filename == filename
    assert manifest.original.sha256 == sha256(original).hexdigest()
    verify_source_manifest(manifest, original_data=replay.artifacts['source-original.bin'], derived_data=replay.resources,
        original_page_count=2 if format in {'gif', 'tiff'} else 1,
        locators=[item.locator for item in [*output.units, *output.segments]])
    if format == 'tiff':
        assert [lookup_source_manifest(manifest, s.locator).target.page_number for s in output.segments] == [1, 2]
    assert set(FORMAT_HANDLERS) == {'gif', 'bmp', 'tiff', 'webp'}


@pytest.mark.parametrize('filename,format', SAMPLES)
@pytest.mark.parametrize('mutation', ['missing', 'tampered'])
def test_saved_replay_rejects_missing_or_tampered_original(filename, format, mutation, tmp_path):
    output = run(filename, format)
    raw_ocr = output.raw_artifact.data
    if mutation == 'missing':
        del output.artifacts['source-original.bin']
    else:
        original = output.artifacts['source-original.bin']
        output.artifacts['source-original.bin'] = bytes([original[0] ^ 1]) + original[1:]
    saved = tmp_path / 'altered-output.json'
    saved.write_bytes(serialize_output(output))
    replay = deserialize_output(saved.read_bytes())
    assert replay.raw_artifact.data == raw_ocr
    assert json.loads(raw_ocr)['format'] == format
    # The shared verifier must not accept OCR JSON as a missing image original.
    # Both public replay entry points use only bytes saved in this envelope.
    for verify in [lambda: validate_output_manifest(replay, settings=config()),
                   lambda: validate_result(replay, None, config())]:
        with pytest.raises(ParserError) as error:
            verify()
        assert error.value.code == 'invalid_layout'


def test_gif_only_first_frame_no_later_pixels_or_text():
    model = OCR('FIRST ONLY 1357', 'LATER EXCLUDED 9753')
    output = run('animated.gif', 'gif', model)
    assert len(model.calls) == len(output.segments) == len(output.resources) == 1
    assert output.markdown == 'FIRST ONLY 1357' and '9753' not in output.markdown
    with Image.open(ROOT / 'animated.gif') as image:
        first = image.convert('RGB').tobytes()
    with Image.open(BytesIO(model.calls[0])) as png:
        assert png.tobytes() == first
    diagnostic = next(d for d in output.diagnostics if d.code == 'coverage_limited')
    assert diagnostic.details == {'included_frame': 1, 'actual_frames': 2, 'excluded_frames': 1}
    manifest = load_source_manifest(output.artifacts[SOURCE_MANIFEST_NAME])
    assert 'first frame' in manifest.entries[0].target.label


@pytest.mark.parametrize('values,statuses,outcome', [
    (['PAGE ONE', 'PAGE TWO'], ['ok', 'ok'], 'succeeded'),
    (['PAGE ONE', ''], ['ok', 'empty'], 'succeeded'),
    (['', 'PAGE TWO'], ['empty', 'ok'], 'succeeded'),
    (['PAGE ONE', ParserError('vision_timeout', 'synthetic', True)], ['ok', 'failed'], 'partially_succeeded'),
    ([ParserError('vision_timeout', 'synthetic', True), 'PAGE TWO'], ['failed', 'ok'], 'partially_succeeded'),
])
def test_tiff_page_results_are_independent(values, statuses, outcome):
    model = OCR(*values)
    output = run('two-pages.tiff', 'tiff', model)
    assert len(model.calls) == len(output.resources) == len(output.segments) == 2
    assert [s.status for s in output.segments] == statuses
    assert validate_result(deserialize_output(serialize_output(output)), None, config())['parse_outcome'] == outcome
    assert output.markdown == (chr(10) * 2).join(v for v in values if isinstance(v, str) and v)


@pytest.mark.parametrize('values,code,retryable', [
    (['', ''], 'no_text_content', False),
    (['', ParserError('vision_timeout', 'synthetic', True)], 'vision_timeout', True),
])
def test_empty_is_not_recognition_failure(values, code, retryable):
    output = run('two-pages.tiff', 'tiff', OCR(*values))
    with pytest.raises(ParserError) as error:
        validate_result(output, None, config())
    assert (error.value.code, error.value.retryable) == (code, retryable)


def test_orientation_and_alpha_are_applied_to_ocr_and_resource():
    output = run('oriented.tiff', 'tiff')
    with Image.open(BytesIO(next(iter(output.resources.values())))) as image:
        assert image.size == (80, 160)
        assert image.getpixel((60, 20)) == (255, 0, 0)
        assert image.getpixel((20, 20)) == (255, 255, 255)
        assert image.getexif().get(274) is None
    output = run('alpha.webp', 'webp')
    with Image.open(BytesIO(next(iter(output.resources.values())))) as image:
        assert image.mode == 'RGB'
        assert image.getpixel((0, 0)) == (255, 255, 255)
        assert image.getpixel((60, 60)) == (0, 0, 0)
    assert any(d.code == 'safety_content_omitted' for d in output.diagnostics)


@pytest.mark.parametrize('filename,format', SAMPLES)
def test_spoofed_and_truncated_content_rejected_before_ocr(filename, format, tmp_path):
    other = 'webp' if format != 'webp' else 'bmp'
    with pytest.raises(ProbeRejected) as error:
        probe.inspect(ROOT / filename, {'max_image_pixels': 1000000, 'max_expanded_bytes': 4000000, 'max_archive_entries': 10}, other)
    assert error.value.code == 'file_type_mismatch'
    data = (ROOT / filename).read_bytes()
    broken = data[:len(data) // 2]
    model = OCR()
    with pytest.raises(ParserError):
        parse(ParserInput(broken, filename, format, None), config(), client=model)
    assert model.calls == []


@pytest.mark.parametrize('filename,format', [('two-pages.tiff', 'tiff'), ('animated.gif', 'gif')])
@pytest.mark.parametrize('field,value', [('upload_probe_max_image_pixels', 450000),
    ('upload_probe_max_expanded_bytes', 2000000), ('upload_probe_max_archive_entries', 1)])
def test_total_decoded_budgets_include_excluded_gif_frames(filename, format, field, value):
    model = OCR()
    with pytest.raises(ParserError) as error:
        run(filename, format, model, config(**{field: value}))
    assert error.value.code in {'image_pixel_limit_exceeded', 'archive_limits_exceeded'}
    assert not model.calls


def test_decompression_bomb_header_is_rejected(tmp_path):
    data = bytearray((ROOT / 'text.bmp').read_bytes())
    data[18:26] = struct.pack('<ii', 100000, 100000)
    path = tmp_path / 'bomb.bmp'; path.write_bytes(data)
    with pytest.raises(ProbeRejected) as error:
        probe.inspect(path, {'max_image_pixels': 1000000, 'max_expanded_bytes': 4000000, 'max_archive_entries': 10}, 'bmp')
    assert error.value.code == 'image_pixel_limit_exceeded'


def test_configuration_missing_preserves_resources_and_marks_failed():
    settings = Settings(_env_file=None)
    assert availability(config()) is None and availability(settings)
    output = run('text.bmp', 'bmp', settings=settings)
    assert output.segments[0].error_code == 'vision_not_configured'
    assert output.resources and output.artifacts[SOURCE_MANIFEST_NAME]


def test_manifest_and_sample_hashes_are_real():
    manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
    for sample in manifest['samples']:
        assert sha256((ROOT / sample['filename']).read_bytes()).hexdigest() == sample['sha256']


@pytest.mark.parametrize('filename,format', SAMPLES)
def test_probe_budgets_apply_to_actual_decode(filename, format):
    for limits in [
        {'max_image_pixels': 100, 'max_expanded_bytes': 4000000, 'max_archive_entries': 10},
        {'max_image_pixels': 1000000, 'max_expanded_bytes': 100, 'max_archive_entries': 10},
    ]:
        with pytest.raises(ProbeRejected) as error:
            probe.inspect(ROOT / filename, limits, format)
        assert error.value.code == 'image_pixel_limit_exceeded'


def test_manifest_rejects_original_derived_and_page_count_tampering():
    output = run('two-pages.tiff', 'tiff')
    manifest = load_source_manifest(output.artifacts[SOURCE_MANIFEST_NAME])
    original = (ROOT / 'two-pages.tiff').read_bytes()
    with pytest.raises(ValueError, match='sha256 mismatch'):
        verify_source_manifest(manifest, original_data=original + b'x',
            derived_data=output.resources, original_page_count=2)
    wrong = dict(output.resources); wrong[next(iter(wrong))] = b'wrong'
    with pytest.raises(ValueError, match='sha256 mismatch'):
        verify_source_manifest(manifest, original_data=original, derived_data=wrong, original_page_count=2)
    with pytest.raises(ValueError, match='page count'):
        verify_source_manifest(manifest, original_data=original, derived_data=output.resources, original_page_count=1)


@pytest.mark.parametrize('mode', ['LA', 'P', 'RGBA'])
def test_transparent_modes_use_white_visible_composition(mode):
    from app.processing.engines.builtin.extended_images import _png
    image = Image.new(mode, (20, 10))
    if mode == 'P':
        image.putpalette([255, 0, 0] + [0] * 765)
        image.info['transparency'] = 0
    data, alpha, _metadata = _png(image)
    image.close()
    with Image.open(BytesIO(data)) as result:
        assert alpha and result.getpixel((0, 0)) == (255, 255, 255)


def test_animated_webp_all_actual_frames_are_represented():
    frames = [Image.new('RGB', (30, 20), color) for color in ['red', 'blue']]
    stream = BytesIO()
    frames[0].save(stream, format='WEBP', save_all=True, append_images=frames[1:], lossless=True, duration=50)
    model = OCR('FRAME ONE', 'FRAME TWO')
    output = parse(ParserInput(stream.getvalue(), 'animated.webp', 'webp', None), config(), client=model)
    assert len(model.calls) == len(output.segments) == 2
    assert output.markdown == 'FRAME ONE' + chr(10) * 2 + 'FRAME TWO'


@pytest.mark.parametrize('format', ['gif', 'bmp', 'tiff', 'webp'])
def test_public_wrapper_delegates_canonical_format(monkeypatch, format):
    sentinel = object()
    calls = []
    def validate(*args):
        calls.append(args)
        return sentinel
    monkeypatch.setattr(probe, 'validate_non_pdf', validate)
    stream = BytesIO(b'image')
    assert getattr(probe, 'validate_' + format)(stream, 'original.' + format, 1000, 2) is sentinel
    assert calls == [(stream, 'original.' + format, 1000, 2, format)]


@pytest.mark.parametrize('filename,format', SAMPLES)
def test_trailing_structural_truncation_rejected(filename, format):
    content = (ROOT / filename).read_bytes()
    count = 1 if format == 'gif' else 8
    model = OCR()
    with pytest.raises(ParserError) as error:
        parse(ParserInput(content[:-count], filename, format, None), config(), client=model)
    assert error.value.code == 'invalid_file' and not model.calls
