"""P0-S pure provenance contracts; samples are exercised in test_samples.py."""
import hashlib
import json

import pytest
from pydantic import ValidationError

from app.processing.normalization.output import ParsedOutput, deserialize_output, serialize_output
from app.processing.normalization.source import LOCATOR_ADAPTER
from app.processing.normalization.source_manifest import (
    SOURCE_MANIFEST_NAME, ArchiveMember, DerivedPosition, ManifestEntry, OriginalPage,
    SourceAdapter, SourceArtifact, SourceManifest, build_source_manifest,
    load_source_manifest, lookup_source_manifest, serialize_source_manifest, verify_source_manifest,
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tiff_manifest(*, entries=None):
    return build_source_manifest(
        original_filename='original.tiff', original_media_type='image/tiff', original_data=b'tiff-bytes',
        adapter_name='pillow', adapter_version='13.0.0',
        derived={'images/page-1.png': ('image/png', b'png-one'), 'images/page-2.png': ('image/png', b'png-two')},
        entries=entries if entries is not None else [
            {'locator': {'kind': 'image', 'resource': 'images/page-1.png'}, 'target': {'kind': 'original_page', 'page_number': 1}},
            {'locator': {'kind': 'image', 'resource': 'images/page-2.png'}, 'target': {'kind': 'original_page', 'page_number': 2}},
        ],
    )


def validate_wire(value):
    return load_source_manifest(json.dumps(value))


@pytest.mark.parametrize('path', [
    '', '.', '..', '/absolute', '//server/file', 'C:/file', 'C:file', r'\\server\share',
    'one\two', '../file', 'a/../file', 'a/./file', './file', 'a//file', 'a/',
    'bad\x00file', 'bad\nfile', 'bad\tfile', 'bad\x7ffile', 'bad\x85file',
    'https://host/file', 'file://local', 'a%2fb', '%2e%2e/secret', 'a%252fb',
    'a#fragment', 'a?query', 'a:stream', 'a<file', 'a>file', 'a|file', 'a*file', 'a"file',
    'space ', 'a./file', 'CON', 'nul.txt', 'dir/COM1.txt', 'AUX/file', 'LPT9',
    'e\u0301.txt', 'x' * 501,
])
def test_artifact_path_rejects_noncanonical_or_unsafe_values(path):
    with pytest.raises(ValidationError):
        SourceArtifact(filename=path, media_type='text/plain', sha256=digest(b'body'))


@pytest.mark.parametrize('path', ['original.tiff', '文档/第 一章.xhtml', 'images/first-page.png', 'OEBPS/content.xhtml', 'notes/COM10.txt'])
def test_canonical_relative_paths_preserve_identity(path):
    assert SourceArtifact(filename=path, media_type='text/plain', sha256=digest(b'')).filename == path


@pytest.mark.parametrize('sha', ['', 'f' * 63, 'f' * 65, 'A' * 64, 'g' * 64, 'sha256:' + '0' * 64, '0' * 64 + '\n', 42, True])
def test_hash_is_exact_lowercase_sha256(sha):
    with pytest.raises(ValidationError):
        SourceArtifact(filename='a', media_type='text/plain', sha256=sha)


@pytest.mark.parametrize('media_type', ['', 'TEXT/PLAIN', 'text/plain; charset=utf-8', 'text', 'text/plain\n', 1])
def test_media_type_is_canonical_and_strict(media_type):
    with pytest.raises(ValidationError):
        SourceArtifact(filename='a', media_type=media_type, sha256=digest(b''))


@pytest.mark.parametrize('field', ['version', 'original', 'adapter', 'derived', 'entry', 'locator', 'target', 'member'])
def test_unknown_fields_are_forbidden_at_every_schema_level(field):
    value = tiff_manifest().model_dump(mode='json')
    if field == 'member':
        value['original']['media_type'] = 'application/epub+zip'
        value['entries'][0]['target'] = {'kind': 'archive_member', 'member': {'filename': 'chapter.xhtml', 'media_type': 'application/xhtml+xml', 'sha256': digest(b'member'), 'extra': True}}
    elif field == 'version':
        value['extra'] = True
    elif field in {'original', 'adapter'}:
        value[field]['extra'] = True
    elif field == 'derived':
        value[field][0]['extra'] = True
    elif field == 'entry':
        value['entries'][0]['extra'] = True
    else:
        value['entries'][0][field]['extra'] = True
    with pytest.raises(ValidationError):
        validate_wire(value)


@pytest.mark.parametrize('version', [True, 1.0, '1', 0, 2])
def test_version_is_integer_one_only(version):
    value = tiff_manifest().model_dump(mode='json')
    value['version'] = version
    with pytest.raises(ValidationError):
        validate_wire(value)


@pytest.mark.parametrize('value', ['1', True, 0, -1, 1.0])
def test_original_page_number_is_strict_positive_integer(value):
    with pytest.raises(ValidationError):
        OriginalPage(page_number=value)


@pytest.mark.parametrize('name,version', [('', '1'), ('ok', ''), (' ', '1'), ('ok', ' '), (' ok', '1'), ('ok', '1\n')])
def test_adapter_identity_is_explicit_and_nonblank(name, version):
    with pytest.raises(ValidationError):
        SourceAdapter(name=name, version=version)


def test_duplicate_locator_is_rejected_even_if_mapping_identical():
    entry = {'locator': {'kind': 'image', 'resource': 'images/page-1.png'}, 'target': {'kind': 'original_page', 'page_number': 1}}
    with pytest.raises(ValidationError, match='duplicate locator'):
        tiff_manifest(entries=[entry, entry])
    with pytest.raises(ValidationError, match='duplicate locator'):
        tiff_manifest(entries=[entry, {**entry, 'target': {'kind': 'original_page', 'page_number': 2}}])


def test_multiple_distinct_locators_can_share_same_actual_page():
    entries = [
        {'locator': {'kind': 'image', 'resource': 'images/page-1.png', 'bbox': bbox}, 'target': {'kind': 'original_page', 'page_number': 1}}
        for bbox in ([0.0, 0.0, 0.5, 1.0], [0.5, 0.0, 1.0, 1.0])
    ]
    model = tiff_manifest(entries=entries)
    assert all(entry.target.page_number == 1 for entry in model.entries)
    with pytest.raises(ValidationError, match='conflicting source'):
        tiff_manifest(entries=[entries[0], {**entries[1], 'target': {'kind': 'original_page', 'page_number': 2}}])


@pytest.mark.parametrize('edit', ['duplicate_artifact', 'original_collision', 'reserved', 'missing_image', 'noncanonical_image', 'nonimage_resource', 'wrong_media', 'fake_pdf_page', 'tiff_block'])
def test_invalid_cross_references_are_rejected(edit):
    value = tiff_manifest().model_dump(mode='json')
    if edit == 'duplicate_artifact':
        value['derived'].append(value['derived'][0])
    elif edit == 'original_collision':
        value['derived'][0]['filename'] = value['original']['filename']
    elif edit == 'reserved':
        value['derived'][0]['filename'] = SOURCE_MANIFEST_NAME
    elif edit == 'missing_image':
        value['entries'][0]['locator']['resource'] = 'images/missing.png'
    elif edit == 'noncanonical_image':
        value['entries'][0]['locator']['resource'] = 'images/./page-1.png'
    elif edit == 'nonimage_resource':
        value['derived'][0]['media_type'] = 'application/pdf'
    elif edit == 'wrong_media':
        value['original']['media_type'] = 'image/png'
    elif edit == 'fake_pdf_page':
        value['entries'][0]['locator'] = {'kind': 'page', 'page': 1}
    else:
        value['entries'][0]['locator'] = {'kind': 'block', 'block_index': 0, 'block_kind': 'paragraph'}
    with pytest.raises(ValidationError):
        validate_wire(value)


def test_actual_pdf_page_mapping_must_agree_with_locator():
    value = tiff_manifest().model_dump(mode='json')
    value['original']['media_type'] = 'application/pdf'
    value['entries'] = [{'locator': {'kind': 'page', 'page': 3}, 'target': {'kind': 'original_page', 'page_number': 2}}]
    with pytest.raises(ValidationError, match='does not match'):
        validate_wire(value)
    value['entries'][0]['target']['page_number'] = 3
    assert validate_wire(value).entries[0].locator.page == 3


STRUCTURAL_LOCATORS = [
    {'kind': 'sheet_row', 'sheet': '设备', 'row': 2, 'hidden': True},
    {'kind': 'slide', 'slide': 2, 'part': 'visible'},
    {'kind': 'slide', 'slide': 2, 'part': 'notes'},
    {'kind': 'block', 'block_index': 0, 'block_kind': 'paragraph'},
    {'kind': 'line', 'line_start': 1, 'line_end': 2},
    {'kind': 'json_path', 'path': '$.items[0]'},
]


@pytest.mark.parametrize('locator', STRUCTURAL_LOCATORS)
def test_derived_positions_keep_existing_locators_and_explicit_precision(locator):
    model = build_source_manifest(
        original_filename='legacy.doc', original_media_type='application/msword', original_data=b'original',
        adapter_name='libreoffice', adapter_version='p0-tested-version',
        derived={'converted/document.docx': ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', b'derived')},
        entries=[{'locator': locator, 'target': {
            'kind': 'derived_position', 'artifact': 'converted/document.docx', 'position': locator,
            'label': '派生文档结构位置；不能保证原件精确定位',
        }}],
    )
    entry = lookup_source_manifest(load_source_manifest(serialize_source_manifest(model)), locator)
    assert entry.locator.model_dump(exclude_none=True) == locator
    assert entry.target.position.model_dump(exclude_none=True) == locator
    assert entry.target.label.startswith('派生')
    assert 'page' not in entry.locator.model_dump(exclude_none=True)


@pytest.mark.parametrize('bad_target', [
    {'artifact': 'missing.docx'}, {'artifact': '../converted.docx'},
    {'label': ''}, {'label': ' '}, {'label': 'derived\nposition'},
    {'position': {'kind': 'page', 'page': 1}},
    {'position': {'kind': 'image', 'resource': 'other.png'}},
])
def test_derived_target_references_and_precision_are_checked(bad_target):
    base = {'kind': 'derived_position', 'artifact': 'converted.docx', 'position': STRUCTURAL_LOCATORS[3], 'label': 'Derived structure only'}
    with pytest.raises(ValidationError):
        build_source_manifest(
            original_filename='old.doc', original_media_type='application/msword', original_data=b'old',
            adapter_name='test', adapter_version='1', derived={'converted.docx': ('application/octet-stream', b'new')},
            entries=[{'locator': STRUCTURAL_LOCATORS[3], 'target': {**base, **bad_target}}],
        )


def test_derived_pdf_pages_are_explicitly_derived_and_cannot_be_original_locator():
    locator = STRUCTURAL_LOCATORS[3]
    model = build_source_manifest(
        original_filename='old.doc', original_media_type='application/msword', original_data=b'old',
        adapter_name='test', adapter_version='1', derived={'converted.pdf': ('application/pdf', b'pdf')},
        entries=[{'locator': locator, 'target': {'kind': 'derived_position', 'artifact': 'converted.pdf', 'position': {'kind': 'page', 'page': 1}, 'label': 'Converted PDF page; original page unknown'}}],
    )
    assert model.entries[0].locator.kind == 'block'
    assert model.entries[0].target.position.kind == 'page'


def test_conflicting_archive_member_hashes_are_rejected():
    member = {'filename': 'chapters/one.xhtml', 'media_type': 'application/xhtml+xml', 'sha256': digest(b'one')}
    with pytest.raises(ValidationError, match='member identity conflicts'):
        build_source_manifest(
            original_filename='book.epub', original_media_type='application/epub+zip', original_data=b'epub',
            adapter_name='epub', adapter_version='1', entries=[
                {'locator': STRUCTURAL_LOCATORS[3], 'target': {'kind': 'archive_member', 'member': member}},
                {'locator': STRUCTURAL_LOCATORS[4], 'target': {'kind': 'archive_member', 'member': {**member, 'sha256': digest(b'other')}}},
            ],
        )


def test_archive_members_require_archive_original():
    with pytest.raises(ValidationError, match='requires an EPUB'):
        build_source_manifest(
            original_filename='plain.txt', original_media_type='text/plain', original_data=b'txt',
            adapter_name='test', adapter_version='1', entries=[
                {'locator': STRUCTURAL_LOCATORS[4], 'target': {'kind': 'archive_member', 'member': {'filename': 'a', 'media_type': 'text/plain', 'sha256': digest(b'a')}}},
            ],
        )


def test_immutable_snapshot_detaches_caller_models_coordinates_and_collections():
    bbox = [0.1, 0.2, 0.8, 0.9]
    locator = LOCATOR_ADAPTER.validate_python({'kind': 'image', 'resource': 'images/page-1.png', 'bbox': bbox})
    entries = [{'locator': locator, 'target': {'kind': 'original_page', 'page_number': 1}}]
    model = tiff_manifest(entries=entries)
    before = serialize_source_manifest(model)
    locator.resource = 'images/changed.png'
    locator.bbox[0] = 0.0
    bbox[0] = 0.0
    entries.clear()
    assert serialize_source_manifest(model) == before
    with pytest.raises(ValidationError):
        model.original.sha256 = '0' * 64
    with pytest.raises(ValidationError):
        model.adapter.version = '2'
    with pytest.raises(ValidationError):
        model.entries[0].target.page_number = 2
    with pytest.raises(ValidationError):
        model.entries[0].locator.resource = 'other.png'
    with pytest.raises(TypeError):
        model.entries[0].locator.bbox[0] = 0.0
    with pytest.raises(TypeError):
        model.entries[0].locator.bbox.append(1.0)
    assert serialize_source_manifest(model) == before
    assert serialize_source_manifest(model.model_copy(deep=True)) == before


def test_canonical_roundtrip_identity_and_expected_manifest_hash():
    model = tiff_manifest()
    data = serialize_source_manifest(model)
    assert load_source_manifest(data) == model
    assert serialize_source_manifest(load_source_manifest(data)) == data
    assert model.sha256 == digest(data)
    assert load_source_manifest(data, expected_sha256=model.sha256) == model
    with pytest.raises(ValueError, match='manifest sha256 mismatch'):
        load_source_manifest(data + b' ', expected_sha256=model.sha256)
    with pytest.raises(ValueError, match='lowercase'):
        load_source_manifest(data, expected_sha256='A' * 64)


def test_empty_entries_are_preserved_without_claiming_content_success():
    model = build_source_manifest(original_filename='empty.txt', original_media_type='text/plain', original_data=b'', adapter_name='text', adapter_version='1', entries=[])
    assert load_source_manifest(serialize_source_manifest(model)).entries == ()


def test_strict_python_collections_do_not_coerce_lists_or_mutable_bytes():
    value = tiff_manifest().model_dump()
    value['entries'] = list(value['entries'])
    with pytest.raises(ValidationError):
        SourceManifest.model_validate(value)
    with pytest.raises(TypeError, match='immutable bytes'):
        build_source_manifest(original_filename='a', original_media_type='text/plain', original_data=bytearray(b'a'), adapter_name='test', adapter_version='1', entries=[])


def test_duplicate_json_keys_and_malformed_utf8_are_rejected():
    data = serialize_source_manifest(tiff_manifest())
    with pytest.raises(ValueError, match='duplicate JSON'):
        load_source_manifest(data.replace(b'{', b'{"version":2,', 1))
    with pytest.raises((ValueError, UnicodeDecodeError)):
        load_source_manifest(b'\xff')
    with pytest.raises((ValueError, ValidationError)):
        load_source_manifest('[]')


def test_exact_lookup_does_not_infer_bounding_boxes_or_neighbouring_images():
    model = tiff_manifest()
    assert lookup_source_manifest(model, {'kind': 'image', 'resource': 'images/page-2.png'}).target.page_number == 2
    assert lookup_source_manifest(model, {'kind': 'image', 'resource': 'images/unknown.png'}) is None
    assert lookup_source_manifest(model, {'kind': 'image', 'resource': 'images/page-1.png', 'bbox': [0.0, 0.0, 1.0, 1.0]}) is None
    with pytest.raises((ValidationError, ValueError)):
        lookup_source_manifest(model, {'kind': 'image', 'resource': 'images/./page-1.png'})


@pytest.mark.parametrize('change', ['original', 'derived', 'missing', 'count', 'absent_count', 'bool_count', 'expected_hash', 'missing_locator'])
def test_verify_catches_bytes_bounds_frozen_identity_and_missing_output_mapping(change):
    model = tiff_manifest()
    kwargs = dict(original_data=b'tiff-bytes', derived_data={'images/page-1.png': b'png-one', 'images/page-2.png': b'png-two'}, original_page_count=2)
    if change == 'original':
        kwargs['original_data'] = b'changed'
    elif change == 'derived':
        kwargs['derived_data']['images/page-1.png'] = b'changed'
    elif change == 'missing':
        del kwargs['derived_data']['images/page-1.png']
    elif change == 'count':
        kwargs['original_page_count'] = 1
    elif change == 'absent_count':
        del kwargs['original_page_count']
    elif change == 'bool_count':
        kwargs['original_page_count'] = True
    elif change == 'expected_hash':
        kwargs['expected_original_sha256'] = digest(b'not-this-source')
    else:
        kwargs['locators'] = [{'kind': 'image', 'resource': 'images/missing.png'}]
    with pytest.raises(ValueError):
        verify_source_manifest(model, **kwargs)


def test_verify_allows_extra_output_bytes_but_requires_all_referenced_bytes():
    model = tiff_manifest()
    verify_source_manifest(
        model, original_data=b'tiff-bytes', derived_data={'images/page-1.png': b'png-one', 'images/page-2.png': b'png-two', SOURCE_MANIFEST_NAME: serialize_source_manifest(model)},
        original_page_count=2, expected_original_sha256=digest(b'tiff-bytes'),
        locators=[entry.locator for entry in model.entries],
    )


def test_serialization_revalidates_unchecked_pydantic_copy_updates():
    model = tiff_manifest()
    tampered = model.model_copy(update={'original': model.original.model_copy(update={'sha256': 'bad'})})
    with pytest.raises(ValidationError):
        serialize_source_manifest(tampered)


def test_source_manifest_survives_existing_parsed_output_binary_replay():
    model = tiff_manifest()
    output = ParsedOutput(
        markdown='Verified text from page one.', resources={'images/page-1.png': b'png-one', 'images/page-2.png': b'png-two'},
        units=[{'text': 'Verified text from page one.', 'locator': {'kind': 'image', 'resource': 'images/page-1.png'}}],
        segments=[{'locator': entry.locator.model_dump(), 'status': 'ok'} for entry in model.entries],
        diagnostics=[], raw_artifact={'data': b'tiff-bytes', 'extension': 'tiff', 'media_type': 'image/tiff'},
        artifacts={SOURCE_MANIFEST_NAME: serialize_source_manifest(model)},
    )
    replay = deserialize_output(serialize_output(output))
    restored = load_source_manifest(replay.artifacts[SOURCE_MANIFEST_NAME], expected_sha256=model.sha256)
    assert restored == model
    assert replay.artifacts[SOURCE_MANIFEST_NAME] == output.artifacts[SOURCE_MANIFEST_NAME]
    verify_source_manifest(restored, original_data=replay.raw_artifact.data, derived_data=replay.files, original_page_count=2, locators=[unit.locator for unit in replay.units])


def test_schema_exports_v1_and_only_existing_seven_locator_kinds():
    schema = SourceManifest.model_json_schema()
    kinds = {definition['properties']['kind']['const'] for definition in schema['$defs'].values() if 'kind' in definition.get('properties', {}) and definition['properties']['kind'].get('const') in {'page', 'sheet_row', 'slide', 'block', 'line', 'json_path', 'image'}}
    assert kinds == {'page', 'sheet_row', 'slide', 'block', 'line', 'json_path', 'image'}
    assert schema['additionalProperties'] is False
    assert schema['properties']['version']['const'] == 1


def test_derived_locator_snapshot_is_frozen_after_caller_mutates_model():
    position = LOCATOR_ADAPTER.validate_python(STRUCTURAL_LOCATORS[3])
    model = build_source_manifest(
        original_filename='old.doc', original_media_type='application/msword', original_data=b'original',
        adapter_name='test', adapter_version='1', derived={'converted.docx': ('application/octet-stream', b'converted')},
        entries=[{'locator': position, 'target': {'kind': 'derived_position', 'artifact': 'converted.docx', 'position': position, 'label': 'Derived structure; original position unknown'}}],
    )
    before = serialize_source_manifest(model)
    position.block_index = 42
    assert serialize_source_manifest(model) == before
    with pytest.raises(ValidationError):
        model.entries[0].target.position.block_index = 7


@pytest.mark.parametrize('expected', ['bad', 'A' * 64, True, '0' * 64 + '\n'])
def test_expected_original_hash_is_a_strict_identity(expected):
    with pytest.raises(ValueError, match='lowercase'):
        verify_source_manifest(tiff_manifest(), original_data=b'tiff-bytes', derived_data={}, expected_original_sha256=expected)
