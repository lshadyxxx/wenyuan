"""Real decoded files and content/hash assertions; never substitute OCR/service proof."""
from email import policy
from email.parser import BytesParser
import hashlib
from io import BytesIO
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageDraw
import pytest

from app.processing.normalization.source_manifest import (
    ArchiveMember, OriginalPage, load_source_manifest, lookup_source_manifest,
    serialize_source_manifest, verify_source_manifest,
)

ROOT = Path(__file__).resolve().parents[5] / 'test-data' / 'chat-upload35' / 'P0-S'
EXPECTED = json.loads((ROOT / 'expected.json').read_text(encoding='utf-8'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_case(case):
    original = (ROOT / case['filename']).read_bytes()
    assert digest(original) == case['sha256']
    data = (ROOT / case['manifest']).read_bytes()
    model = load_source_manifest(data, expected_sha256=case['manifest_sha256'])
    assert model.original.filename == case['filename']
    assert model.original.sha256 == case['sha256']
    assert serialize_source_manifest(model) == data
    assert load_source_manifest(serialize_source_manifest(model)) == model
    return original, model


def test_real_tiff_two_distinct_pages_map_back_to_actual_image_content():
    case = EXPECTED['tiff']
    original, manifest = load_case(case)
    derived = {}
    with Image.open(BytesIO(original)) as tiff:
        assert tiff.format == 'TIFF'
        assert tiff.n_frames == case['page_count'] == 2
        for expected in case['pages']:
            # Reverse lookup starts at the adopted content's existing locator.
            entry = lookup_source_manifest(manifest, expected['locator'])
            assert isinstance(entry.target, OriginalPage)
            assert entry.target.page_number == expected['page_number']
            assert entry.locator.kind == 'image'
            assert not hasattr(entry.locator, 'page')
            assert 'page' not in entry.locator.model_dump()
            png = (ROOT / entry.locator.resource).read_bytes()
            assert digest(png) == expected['sha256']
            derived[entry.locator.resource] = png
            tiff.seek(entry.target.page_number - 1)
            page = tiff.convert('RGB')
            try:
                assert list(page.size) == expected['size']
                assert list(page.getpixel((0, 0))) == expected['marker_rgb']
                assert tiff.tag_v2[270] == expected['expected_description']
                assert digest(page.tobytes()) == expected['pixels_sha256']
                # Confirm exact rendered text/pixel content without claiming OCR.
                text = 'TIFF PAGE ONE 00123' if entry.target.page_number == 1 else 'TIFF PAGE TWO 2514.00'
                reference = Image.new('RGB', tuple(expected['size']), 'white')
                try:
                    ImageDraw.Draw(reference).text((20, 40), text, fill='black', font_size=20)
                    ImageDraw.Draw(reference).rectangle((0, 0, 9, 9), fill=tuple(expected['marker_rgb']))
                    assert reference.tobytes() == page.tobytes()
                finally:
                    reference.close()
                with Image.open(BytesIO(png)) as preview:
                    decoded = preview.convert('RGB')
                    try:
                        assert decoded.tobytes() == page.tobytes()
                    finally:
                        decoded.close()
            finally:
                page.close()
        verify_source_manifest(
            manifest, original_data=original, derived_data=derived,
            original_page_count=tiff.n_frames, expected_original_sha256=case['sha256'],
            locators=[page['locator'] for page in case['pages']],
        )
    assert case['pages'][0]['pixels_sha256'] != case['pages'][1]['pixels_sha256']


def decoded_members(case, original):
    if case['filename'].endswith('.mhtml'):
        message = BytesParser(policy=policy.default).parsebytes(original)
        assert message.get_content_type() == 'multipart/related'
        assert not message.defects
        return {part['Content-Location']: part.get_payload(decode=True) for part in message.iter_parts()}
    with ZipFile(BytesIO(original)) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) >= 3
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.mark.parametrize('case', EXPECTED['archives'], ids=lambda case: case['filename'])
def test_actual_archive_members_content_hashes_and_reverse_lookup(case):
    original, manifest = load_case(case)
    members = decoded_members(case, original)
    assert len(manifest.entries) == len(case['members']) == 2
    assert len(members) >= 2
    for expected in case['members']:
        entry = lookup_source_manifest(manifest, expected['locator'])
        assert isinstance(entry.target, ArchiveMember)
        identity = entry.target.member
        assert identity.filename == expected['filename']
        assert identity.media_type == expected['media_type']
        assert identity.sha256 == expected['sha256'] == digest(members[identity.filename])
        assert expected['expected_text'] in members[identity.filename].decode('utf-8')
        assert entry.locator.kind == 'block'
        assert 'page' not in entry.locator.model_dump()
        assert 'page_number' not in entry.target.model_dump()
    verify_source_manifest(
        manifest, original_data=original, derived_data={}, member_data=members,
        expected_original_sha256=case['sha256'], locators=[entry.locator for entry in manifest.entries],
    )


def test_epub_has_real_container_package_spine_and_two_chapter_texts():
    case = next(case for case in EXPECTED['archives'] if case['filename'].endswith('.epub'))
    original, manifest = load_case(case)
    with ZipFile(BytesIO(original)) as archive:
        assert archive.infolist()[0].filename == 'mimetype'
        assert archive.infolist()[0].compress_type == 0
        assert archive.read('mimetype') == b'application/epub+zip'
        container = ET.fromstring(archive.read('META-INF/container.xml'))
        rootfile = container.find('.//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile')
        assert rootfile.attrib['full-path'] == 'OEBPS/package.opf'
        package = ET.fromstring(archive.read(rootfile.attrib['full-path']))
        ns = {'opf': 'http://www.idpf.org/2007/opf'}
        spine = package.findall('opf:spine/opf:itemref', ns)
        assert [item.attrib['idref'] for item in spine] == ['one', 'two']
        for expected in case['members']:
            chapter = ET.fromstring(archive.read(expected['filename']))
            assert expected['expected_text'] in ''.join(chapter.itertext())
            assert lookup_source_manifest(manifest, expected['locator']).target.member.filename == expected['filename']


def test_xmind_supported_json_sample_has_actual_root_child_relationship():
    case = next(case for case in EXPECTED['archives'] if case['filename'].endswith('.xmind'))
    original, _ = load_case(case)
    members = decoded_members(case, original)
    sheet = json.loads(members['content.json'])[0]
    assert sheet['rootTopic']['title'] == 'XMIND ROOT 00123'
    assert sheet['rootTopic']['children']['attached'][0]['title'] == 'XMIND CHILD 2514.00'
    assert set(json.loads(members['manifest.json'])['file-entries']) == {'content.json', 'metadata.json'}


@pytest.mark.parametrize('change', ['missing', 'changed', 'original_changed'])
def test_member_verification_requires_actual_matching_decoded_member_bytes(change):
    case = EXPECTED['archives'][0]
    original, manifest = load_case(case)
    members = decoded_members(case, original)
    name = case['members'][0]['filename']
    if change == 'missing':
        del members[name]
    elif change == 'changed':
        members[name] = b'changed chapter'
    else:
        original += b'changed original'
    with pytest.raises(ValueError, match='missing archive member|sha256 mismatch'):
        verify_source_manifest(manifest, original_data=original, derived_data={}, member_data=members)
