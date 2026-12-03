import codecs
import hashlib
from io import BytesIO
import json
import struct
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image
from pydantic import ValidationError
import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.processing.formats.probes import validate_file
from app.processing.formats.probes import _validation
from app.processing.formats.registry import BY_FORMAT

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / 'backend/tests/fixtures/probes'
SAMPLES = [(fmt, next((ROOT / 'test-data' / directory).glob('*.' + directory)))
           for fmt, directory in [('docx', 'docx'), ('xlsx', 'xlsx'), ('pptx', 'pptx'),
               ('png', 'png'), ('jpg', 'jpg'), ('txt', 'txt'), ('markdown', 'md'),
               ('csv', 'csv'), ('json', 'json'), ('html', 'html')]]
TEXT_EXTENSIONS = ['txt', 'md', 'csv', 'json', 'html']


def probe(content, name, max_bytes=None, timeout=10):
    stream = BytesIO(content)
    stream.seek(min(3, len(content)))
    try:
        return validate_file(stream, name, max_bytes if max_bytes is not None else max(1, len(content)), timeout)
    finally:
        assert stream.tell() == 0


def rejected(content, name, code):
    with pytest.raises(ApiError) as error:
        probe(content, name)
    assert error.value.status_code == 422
    assert error.value.code == code
    assert any('\u4e00' <= char <= '\u9fff' for char in error.value.message)
    return error.value


def office_bytes(format, change=None, compression=ZIP_DEFLATED):
    sample = dict(SAMPLES)[format]
    with ZipFile(sample) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    if change:
        change(members)
    output = BytesIO()
    with ZipFile(output, 'w', compression=compression) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return output.getvalue()


@pytest.mark.parametrize('format,path', SAMPLES, ids=[fmt for fmt, _ in SAMPLES])
def test_real_fixture_passes_with_hash_media_type_and_no_fake_pages(format, path):
    content = path.read_bytes()
    result = probe(content, path.name.upper())
    assert result.filename == path.name.upper()
    assert result.format == format
    assert result.size == len(content)
    assert result.sha256 == hashlib.sha256(content).hexdigest()
    assert result.media_type == BY_FORMAT[format].media_type
    assert result.pages is None


@pytest.mark.parametrize('format,path', SAMPLES, ids=[fmt for fmt, _ in SAMPLES])
def test_all_formats_reject_corruption(format, path):
    content = (FIXTURES / 'binary-content.bin').read_bytes()
    if format in {'docx', 'xlsx', 'pptx'}:
        content = (FIXTURES / 'truncated-zip.bin').read_bytes()
    rejected(content, path.name, 'invalid_file')


@pytest.mark.parametrize('format,path', SAMPLES, ids=[fmt for fmt, _ in SAMPLES])
def test_all_formats_reject_renamed_foreign_files(format, path):
    foreign = dict(SAMPLES)['jpg' if format == 'png' else 'png'].read_bytes()
    rejected(foreign, path.name, 'file_type_mismatch')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
def test_office_rejects_other_ooxml_format(format):
    other = 'xlsx' if format == 'docx' else 'docx'
    rejected(dict(SAMPLES)[other].read_bytes(), 'a.' + format, 'file_type_mismatch')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
@pytest.mark.parametrize('encrypted_zip', [False, True])
def test_office_encrypted_package_has_distinct_code(format, encrypted_zip):
    if encrypted_zip:
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('EncryptedPackage', b'encrypted')
        content = output.getvalue()
    else:
        content = (FIXTURES / 'encrypted-package.bin').read_bytes()
    rejected(content, 'a.' + format, 'encrypted_file')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
@pytest.mark.parametrize('limit', ['expanded', 'entries'])
def test_office_zip_bombs_are_rejected_before_expansion(monkeypatch, format, limit):
    if limit == 'expanded':
        monkeypatch.setenv('UPLOAD_PROBE_MAX_EXPANDED_BYTES', '1048576')
        content = office_bytes(format, lambda members: members.update({'padding.bin': bytes(1048577)}))
        assert len(content) < 1048576
    else:
        monkeypatch.setenv('UPLOAD_PROBE_MAX_ARCHIVE_ENTRIES', '2')
        content = office_bytes(format)
    rejected(content, 'bomb.' + format, 'archive_limits_exceeded')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
@pytest.mark.parametrize('missing', ['[Content_Types].xml', '_rels/.rels', 'main'])
def test_office_required_parts_cannot_be_missing(format, missing):
    main = {'docx': 'word/document.xml', 'xlsx': 'xl/workbook.xml', 'pptx': 'ppt/presentation.xml'}[format]
    content = office_bytes(format, lambda members: members.pop(main if missing == 'main' else missing))
    rejected(content, 'a.' + format, 'invalid_file')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
def test_office_checks_crc_of_every_member(format):
    content = bytearray(office_bytes(format, lambda members: members.update({'padding.bin': b'integrity-check-marker'}), ZIP_STORED))
    position = content.index(b'integrity-check-marker')
    content[position] ^= 1
    rejected(bytes(content), 'a.' + format, 'invalid_file')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
@pytest.mark.parametrize('xml', [b'<broken>', b'<!DOCTYPE x [<!ENTITY e "hello">]><x>&e;</x>'])
def test_office_rejects_malformed_xml_and_dtd(format, xml):
    content = office_bytes(format, lambda members: members.update({'custom.xml': xml}))
    rejected(content, 'a.' + format, 'invalid_file')


@pytest.mark.parametrize('format,part', [('xlsx', 'xl/worksheets/sheet1.xml'), ('pptx', 'ppt/slides/slide1.xml')])
def test_sheet_and_slide_references_must_resolve(format, part):
    content = office_bytes(format, lambda members: members.pop(part))
    rejected(content, 'a.' + format, 'invalid_file')


@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_images_must_decode_not_just_have_a_header(format):
    sample = dict(SAMPLES)[format].read_bytes()
    rejected(sample[:len(sample) // 2], 'a.' + format, 'invalid_file')


@pytest.mark.parametrize('format', ['png', 'jpg'])
def test_image_pixel_limit_boundary(monkeypatch, format):
    output = BytesIO()
    Image.new('RGB', (4, 3)).save(output, format='PNG' if format == 'png' else 'JPEG')
    monkeypatch.setenv('UPLOAD_PROBE_MAX_IMAGE_PIXELS', '12')
    assert probe(output.getvalue(), 'a.' + format).format == format
    monkeypatch.setenv('UPLOAD_PROBE_MAX_IMAGE_PIXELS', '11')
    rejected(output.getvalue(), 'a.' + format, 'image_pixel_limit_exceeded')


@pytest.mark.parametrize('extension', TEXT_EXTENSIONS)
@pytest.mark.parametrize('content', [b'', b'  \r\n\t', codecs.BOM_UTF8, bytes([0, 1, 2]), bytes([255])])
def test_empty_or_binary_text_is_rejected(extension, content):
    rejected(content, 'a.' + extension, 'invalid_file')


@pytest.mark.parametrize('encoding', ['utf-8-sig', 'utf-16', 'utf-32', 'gb18030', 'big5'])
@pytest.mark.parametrize('extension', TEXT_EXTENSIONS)
def test_text_accepts_readable_unicode_and_common_chinese_encodings(extension, encoding):
    result = probe('設備編號 ABC-001'.encode(encoding), 'a.' + extension)
    assert result.pages is None


def test_text_checks_full_stream_and_decoder_chunk_boundaries():
    content = b'a' * 65535 + '\u8bbe\u5907'.encode()
    assert probe(content, 'a.txt').format == 'txt'
    rejected(content + bytes([0]), 'a.txt', 'invalid_file')


def test_json_grammar_is_deferred_to_lightweight_parser():
    assert probe(b'{ "unfinished":', 'a.json').format == 'json'


def test_html_charset_is_honored_and_unknown_charset_rejected():
    content = '<meta charset=gb18030><p>设备</p>'.encode('gb18030')
    assert probe(content, 'a.htm').format == 'html'
    rejected(b'<meta charset=not-a-real-codec>readable', 'a.html', 'invalid_file')


@pytest.mark.parametrize('format,path', SAMPLES, ids=[fmt for fmt, _ in SAMPLES])
def test_each_probe_is_killable_and_cleans_tempfile(monkeypatch, format, path):
    observed = {}
    def run(args, **options):
        observed.update(args=args, options=options, path=Path(args[-1]))
        assert observed['path'].exists()
        raise subprocess.TimeoutExpired(args, options['timeout'])
    monkeypatch.setattr(_validation.subprocess, 'run', run)
    monkeypatch.setenv('MINERU_API_KEY', 'never-inherit')
    monkeypatch.setenv('PYTHONPATH', 'never-inherit')
    rejected(b'test', path.name, 'file_validation_timeout')
    assert not observed['path'].exists()
    assert observed['args'][2:4] == ['app.processing.formats.probes._runner', format]
    assert Path(observed['options']['cwd']) == ROOT / 'backend'
    assert observed['options']['check'] is False
    assert observed['options']['stderr'] == subprocess.DEVNULL
    assert set(key.upper() for key in observed['options']['env']) <= {'SYSTEMROOT', 'WINDIR', 'PATH', 'LANG', 'LC_ALL'}
    assert all(value > 0 for value in json.loads(observed['args'][4]).values())


@pytest.mark.parametrize('returncode,stdout', [(1, b'not json'), (0, b'[]'), (0, b'null'), (0, b'{}'), (1, b'{"error": "unknown"}'), (1, b'{"error": []}')])
def test_abnormal_child_exit_is_a_stable_rejection(monkeypatch, returncode, stdout):
    monkeypatch.setattr(_validation.subprocess, 'run', lambda args, **kw: subprocess.CompletedProcess(args, returncode, stdout))
    rejected(b'text', 'a.txt', 'invalid_file')


def test_byte_limit_and_streaming_copy_rewind_and_cleanup(monkeypatch):
    paths = []
    real_temporary = _validation.tempfile.NamedTemporaryFile
    def temporary(**options):
        file = real_temporary(**options)
        paths.append(Path(file.name))
        return file
    monkeypatch.setattr(_validation.tempfile, 'NamedTemporaryFile', temporary)
    with pytest.raises(ApiError) as error:
        probe(b'text', 'a.txt', max_bytes=3)
    assert error.value.status_code == 413 and error.value.code == 'file_too_large'
    assert all(not path.exists() for path in paths)
    class BoundedStream(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 1024 * 1024
            return super().read(size)
    stream = BoundedStream(b'text' * 300000)
    assert validate_file(stream, 'a.txt', 1200000, 10).size == 1200000
    assert stream.tell() == 0
    assert all(not path.exists() for path in paths)


@pytest.mark.parametrize('field', ['upload_probe_max_expanded_bytes', 'upload_probe_max_archive_entries', 'upload_probe_max_image_pixels'])
def test_probe_limits_are_positive_configuration_fields(field):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
def test_office_accepts_exact_expansion_and_entry_limits(monkeypatch, format):
    content = office_bytes(format)
    with ZipFile(BytesIO(content)) as archive:
        count = len(archive.infolist())
        expanded = sum(item.file_size for item in archive.infolist())
    monkeypatch.setenv('UPLOAD_PROBE_MAX_EXPANDED_BYTES', str(expanded))
    monkeypatch.setenv('UPLOAD_PROBE_MAX_ARCHIVE_ENTRIES', str(count))
    assert probe(content, 'boundary.' + format).format == format
    monkeypatch.setenv('UPLOAD_PROBE_MAX_EXPANDED_BYTES', str(expanded - 1))
    rejected(content, 'boundary.' + format, 'archive_limits_exceeded')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
def test_zip_encryption_flags_are_rejected(format):
    content = bytearray(office_bytes(format))
    # Set the encryption bit in every central-directory entry. No decryption
    # dependency is needed to verify rejection before attempting member reads.
    start = content.index(b'PK\x01\x02')
    while content[start:start + 4] == b'PK\x01\x02':
        flags = struct.unpack_from('<H', content, start + 8)[0]
        struct.pack_into('<H', content, start + 8, flags | 1)
        filename, extra, comment = struct.unpack_from('<HHH', content, start + 28)
        start += 46 + filename + extra + comment
    rejected(bytes(content), 'encrypted.' + format, 'encrypted_file')


@pytest.mark.parametrize('format', ['docx', 'xlsx', 'pptx'])
@pytest.mark.parametrize('extra', ['../escape.xml', 'duplicate'])
def test_office_rejects_ambiguous_or_unsafe_entry_names(format, extra):
    content = office_bytes(format)
    output = BytesIO(content)
    with ZipFile(output, 'a') as archive:
        name = '[Content_Types].xml' if extra == 'duplicate' else extra
        if extra == 'duplicate':
            with pytest.warns(UserWarning, match='Duplicate name'):
                archive.writestr(name, b'<x/>')
        else:
            archive.writestr(name, b'<x/>')
    rejected(output.getvalue(), 'a.' + format, 'invalid_file')


def test_png_chunk_crc_is_checked():
    content = bytearray(dict(SAMPLES)['png'].read_bytes())
    content[content.index(b'IDAT') + 4] ^= 1
    rejected(bytes(content), 'a.png', 'invalid_file')


def test_real_subprocess_deadline_terminates_and_rewinds():
    with pytest.raises(ApiError) as error:
        probe(b'text', 'a.txt', timeout=0.000001)
    assert error.value.code == 'file_validation_timeout'


def test_office_cfb_marker_across_read_boundaries():
    marker = 'EncryptedPackage'.encode('utf-16-le')
    content = bytes.fromhex('d0cf11e0a1b11ae1') + bytes(65530) + marker
    rejected(content, 'a.docx', 'encrypted_file')
