"""Bounded Office identification. Never starts Office, executes macros or follows URLs."""
from io import BytesIO, StringIO
import posixpath
import re
import stat
import struct
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from ._checks import ProbeRejected
from ._office import CFB_MAGIC

ODF = {k: 'application/vnd.oasis.opendocument.' + v for k, v in
       [('odt', 'text'), ('ods', 'spreadsheet'), ('odp', 'presentation')]}
MACRO = {
    'docm': ('word/document.xml', 'application/vnd.ms-word.document.macroEnabled.main+xml', 'document'),
    'xlsm': ('xl/workbook.xml', 'application/vnd.ms-excel.sheet.macroEnabled.main+xml', 'workbook'),
    'pptm': ('ppt/presentation.xml', 'application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml', 'presentation'),
}
CT = '{http://schemas.openxmlformats.org/package/2006/content-types}'
REL = '{http://schemas.openxmlformats.org/package/2006/relationships}'
OFFICE_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NS = {
    'office': 'urn:oasis:names:tc:opendocument:xmlns:office:1.0',
    'manifest': 'urn:oasis:names:tc:opendocument:xmlns:manifest:1.0',
}


def xml(data):
    from defusedxml.ElementTree import fromstring
    return fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)


def target(base, value):
    parsed = urlsplit(value)
    if (not value or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment
            or chr(92) in value or '%' in value or any(ord(c) < 32 for c in value)):
        raise ProbeRejected()
    decoded = unquote(parsed.path)
    result = posixpath.normpath(decoded.lstrip('/') if decoded.startswith('/') else
                                posixpath.join(posixpath.dirname(base), decoded))
    if result in {'.', '..'} or result.startswith('../') or ':' in result:
        raise ProbeRejected()
    return result


def package(data, limits):
    """Validate every member before returning bounded in-memory original bytes."""
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) > limits['max_archive_entries'] or
                    sum(i.file_size for i in entries) > limits['max_expanded_bytes']):
                raise ProbeRejected('archive_limits_exceeded')
            files, names, actual = {}, set(), 0
            for item in entries:
                name = item.filename
                if item.orig_filename != name or chr(92) in item.orig_filename:
                    raise ProbeRejected()
                components = name.rstrip('/').split('/')
                if (not name or name in names or len(name) > 500 or name.startswith('/')
                        or chr(92) in name or ':' in name or '%' in name
                        or any(c in {'', '.', '..'} for c in components)
                        or any(ord(c) < 32 for c in name) or stat.S_ISLNK(item.external_attr >> 16)):
                    raise ProbeRejected()
                names.add(name)
                if item.flag_bits & 1:
                    raise ProbeRejected('encrypted_file')
                if item.file_size > max(1048576, item.compress_size * 300):
                    raise ProbeRejected('archive_limits_exceeded')
                if item.is_dir():
                    continue
                content = bytearray()
                with archive.open(item) as member:
                    while chunk := member.read(65536):
                        actual += len(chunk)
                        if actual > limits['max_expanded_bytes'] or len(content) + len(chunk) > item.file_size:
                            raise ProbeRejected('archive_limits_exceeded')
                        content.extend(chunk)
                if len(content) != item.file_size:
                    raise ProbeRejected()
                files[name] = bytes(content)
            if 'META-INF/manifest.xml' in files:
                manifest = xml(files['META-INF/manifest.xml'])
                if any(n.tag.endswith('}encryption-data') for n in manifest.iter()):
                    raise ProbeRejected('encrypted_file')
            for name, content in files.items():
                if name.endswith(('.xml', '.rels')):
                    xml(content)
            return files
    except ProbeRejected:
        raise
    except Exception as error:
        raise ProbeRejected() from error


def inspect_package(data, limits, format):
    if data.startswith(CFB_MAGIC):
        if 'EncryptedPackage'.encode('utf-16-le') in data:
            raise ProbeRejected('encrypted_file')
        raise ProbeRejected('file_type_mismatch')
    if not data.startswith(b'PK\x03\x04'):
        raise ProbeRejected('file_type_mismatch')
    files = package(data, limits)
    try:
        if format in ODF:
            if files['mimetype'] != ODF[format].encode('ascii'):
                raise ProbeRejected('file_type_mismatch')
            manifest = xml(files['META-INF/manifest.xml'])
            m = '{' + NS['manifest'] + '}'
            if manifest.tag != m + 'manifest':
                raise ProbeRejected()
            if any(n.tag == m + 'encryption-data' for n in manifest.iter()):
                raise ProbeRejected('encrypted_file')
            roots = [n for n in manifest if n.get(m + 'full-path') == '/']
            if len(roots) != 1 or roots[0].get(m + 'media-type') != ODF[format]:
                raise ProbeRejected('file_type_mismatch')
            content = xml(files['content.xml'])
            o = '{' + NS['office'] + '}'
            kind = {'odt': 'text', 'ods': 'spreadsheet', 'odp': 'presentation'}[format]
            if content.tag != o + 'document-content' or content.find(o + 'body/' + o + kind) is None:
                raise ProbeRejected('file_type_mismatch')
        else:
            main, content_type, root_name = MACRO[format]
            types = xml(files['[Content_Types].xml'])
            overrides = [n for n in types if n.tag == CT + 'Override' and n.get('PartName') == '/' + main]
            if types.tag != CT + 'Types' or len(overrides) != 1 or overrides[0].get('ContentType') != content_type:
                raise ProbeRejected('file_type_mismatch')
            root = xml(files[main])
            schema = {'docm': 'wordprocessingml', 'xlsm': 'spreadsheetml', 'pptm': 'presentationml'}[format]
            namespace = 'http://schemas.openxmlformats.org/' + schema + '/2006/main'
            if root.tag != '{' + namespace + '}' + root_name:
                raise ProbeRejected('file_type_mismatch')
            rels = xml(files['_rels/.rels'])
            office = [n for n in rels if n.get('Type') == OFFICE_REL + '/officeDocument']
            if (rels.tag != REL + 'Relationships' or len(office) != 1
                    or office[0].get('TargetMode', 'Internal') != 'Internal'
                    or target('', office[0].get('Target', '')) != main):
                raise ProbeRejected()
            if format == 'docm':
                if root.find('{' + namespace + '}body') is None:
                    raise ProbeRejected()
            else:
                rel_name = posixpath.join(posixpath.dirname(main), '_rels', posixpath.basename(main) + '.rels')
                relationships = xml(files[rel_name])
                by_id = {}
                for rel in relationships:
                    rid = rel.get('Id')
                    if not rid or rid in by_id:
                        raise ProbeRejected()
                    by_id[rid] = rel
                tag = 'sheet' if format == 'xlsm' else 'sldId'
                kind = 'worksheet' if format == 'xlsm' else 'slide'
                expected = 'worksheet' if format == 'xlsm' else 'sld'
                nodes = list(root.iter('{' + namespace + '}' + tag))
                if not nodes:
                    raise ProbeRejected()
                for node in nodes:
                    rel = by_id.get(node.get('{' + OFFICE_REL + '}id'))
                    if (rel is None or rel.get('TargetMode', 'Internal') != 'Internal'
                            or rel.get('Type') != OFFICE_REL + '/' + kind):
                        raise ProbeRejected()
                    member = target(main, rel.get('Target', ''))
                    # Broken local members remain a parser segment failure, but missing
                    # structural members cannot establish the claimed upload type.
                    if member not in files or xml(files[member]).tag != '{' + namespace + '}' + expected:
                        raise ProbeRejected()
        return files
    except ProbeRejected:
        raise
    except Exception as error:
        raise ProbeRejected() from error


def compound_streams(data, format):
    if not data.startswith(CFB_MAGIC):
        raise ProbeRejected('file_type_mismatch')
    if len(data) < 512 or len(data) % 512 or struct.unpack_from('<H', data, 28)[0] != 0xfffe:
        raise ProbeRejected()
    major, shift, mini_shift = (struct.unpack_from('<H', data, offset)[0] for offset in (26, 30, 32))
    if (major, shift) not in {(3, 9), (4, 12)} or mini_shift != 6:
        raise ProbeRejected()
    sector_count = len(data) // (1 << shift) - 1
    fat_count, mini_fat_count, difat_count = (struct.unpack_from('<I', data, offset)[0] for offset in (44, 64, 72))
    if not 0 < fat_count <= sector_count or mini_fat_count > sector_count or difat_count > sector_count:
        raise ProbeRejected()
    try:
        from xlrd.compdoc import CompDoc
        cfb = CompDoc(data, logfile=StringIO())
        if cfb.get_named_stream('EncryptedPackage') is not None or cfb.get_named_stream('EncryptionInfo') is not None:
            raise ProbeRejected('encrypted_file')
        name = {'doc': 'WordDocument', 'xls': 'Workbook', 'ppt': 'PowerPoint Document'}[format]
        stream = cfb.get_named_stream(name)
        if stream is None:
            raise ProbeRejected('file_type_mismatch')
        stream = bytes(stream)
        if format == 'doc':
            if len(stream) < 32 or stream[:2] != b'\xec\xa5':
                raise ProbeRejected()
            flags = struct.unpack_from('<H', stream, 10)[0]
            if flags & (0x100 | 0x8000):
                raise ProbeRejected('encrypted_file')
            table = cfb.get_named_stream('1Table' if flags & 0x200 else '0Table')
            if not table:
                raise ProbeRejected()
        elif format == 'ppt':
            user = cfb.get_named_stream('Current User')
            if user is None or len(user) < 20:
                raise ProbeRejected()
            token = struct.unpack_from('<I', user, 12)[0]
            if token == 0xf3d1c4df:
                raise ProbeRejected('encrypted_file')
            if token != 0xe391c05f or len(stream) < 8:
                raise ProbeRejected()
            _, _, length = struct.unpack_from('<HHI', stream)
            if length > len(stream) - 8:
                raise ProbeRejected()
        else:
            if len(stream) < 12 or struct.unpack_from('<HH', stream) != (0x809, 16):
                raise ProbeRejected('file_type_mismatch')
            if struct.unpack_from('<H', stream, 4)[0] != 0x600:
                raise ProbeRejected('file_type_mismatch')
            pos = 0
            while pos + 4 <= len(stream):
                code, size = struct.unpack_from('<HH', stream, pos)
                pos += 4
                if pos + size > len(stream):
                    raise ProbeRejected()
                if code == 0x2f:
                    raise ProbeRejected('encrypted_file')
                pos += size
                if code == 0xa:
                    break
            else:
                raise ProbeRejected()
        return stream
    except ProbeRejected:
        raise
    except Exception as error:
        raise ProbeRejected() from error


def inspect_rtf(data, limits):
    if not re.match(br'\{\\rtf[1-9][0-9]*\b', data):
        raise ProbeRejected('file_type_mismatch')
    depth, pos, closed = 0, 0, False
    while pos < len(data):
        char = data[pos]
        if closed:
            if data[pos:].strip():
                raise ProbeRejected()
            break
        if char == 123:
            depth += 1
            if depth > min(512, limits['max_archive_entries']):
                raise ProbeRejected('archive_limits_exceeded')
        elif char == 125:
            depth -= 1
            if depth < 0:
                raise ProbeRejected()
            closed = depth == 0
        elif char == 92:
            pos += 1
            if pos >= len(data):
                raise ProbeRejected()
            if data[pos] == 39:
                if len(data[pos + 1:pos + 3]) != 2 or not re.fullmatch(br'[0-9a-fA-F]{2}', data[pos + 1:pos + 3]):
                    raise ProbeRejected()
                pos += 2
            elif 65 <= data[pos] <= 90 or 97 <= data[pos] <= 122:
                match = re.match(br'([a-zA-Z]+)(-?[0-9]{1,12})?( ?)', data[pos:pos + 256])
                if not match:
                    raise ProbeRejected()
                pos += match.end() - 1
                if match[1] == b'bin':
                    amount = int(match[2] or b'-1')
                    if amount < 0 or amount > limits['max_expanded_bytes'] or pos + 1 + amount > len(data):
                        raise ProbeRejected()
                    pos += amount
        pos += 1
    if depth or not closed:
        raise ProbeRejected()


def inspect(path, limits, format):
    try:
        with open(path, 'rb') as source:
            data = source.read(limits['max_expanded_bytes'] + 1)
        if not data or len(data) > limits['max_expanded_bytes']:
            raise ProbeRejected('archive_limits_exceeded' if data else 'invalid_file')
        if format in ODF or format in MACRO:
            inspect_package(data, limits, format)
        elif format == 'rtf':
            inspect_rtf(data, limits)
        elif format in {'doc', 'xls', 'ppt'}:
            compound_streams(data, format)
        else:
            raise ProbeRejected('file_type_mismatch')
    except ProbeRejected:
        raise
    except Exception as error:
        raise ProbeRejected() from error


def validate_doc(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'doc')


def validate_xls(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'xls')


def validate_ppt(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'ppt')


def validate_docm(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'docm')


def validate_xlsm(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'xlsm')


def validate_pptm(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'pptm')


def validate_odt(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'odt')


def validate_ods(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'ods')


def validate_odp(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'odp')


def validate_rtf(stream, filename, max_bytes, timeout):
    from ._validation import validate_non_pdf
    return validate_non_pdf(stream, filename, max_bytes, timeout, 'rtf')
