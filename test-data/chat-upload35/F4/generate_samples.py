"""Deterministic synthetic files with known chapter/topic/member facts."""
from email import policy, encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.parser import BytesParser
import hashlib
from io import BytesIO
import json
from pathlib import Path
import struct
from zipfile import ZipFile, ZipInfo, ZIP_STORED, ZIP_DEFLATED

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent


def zip_bytes(files, compression=ZIP_DEFLATED):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            info = ZipInfo(name, (2026, 10, 28, 0, 0, 0))
            info.compress_type = ZIP_STORED if name == 'mimetype' else compression
            archive.writestr(info, data.encode('utf-8') if isinstance(data, str) else data)
    return buffer.getvalue()


def image_bytes():
    image = Image.new('RGB', (160, 90), 'white')
    ImageDraw.Draw(image).text((8, 12), 'F4 INLINE 00123', fill='black')
    buffer = BytesIO()
    image.save(buffer, format='PNG')
    image.close()
    return buffer.getvalue()


def epub_files(empty=False):
    body1 = '<p>Chapter One: 起运港上海 00123</p><p><a href="chapter-2.xhtml#two">Next chapter</a></p><p><img src="images/map.png" alt="Route map"/></p>'
    body2 = '<h1 id="two">Chapter Two</h1><p>Arrival Rotterdam 2514.00</p><table><tr><th>Port</th><th>Cost</th></tr><tr><td>Shanghai</td><td>2514.00</td></tr></table>'
    return {
        'mimetype': b'application/epub+zip',
        'META-INF/container.xml': '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        'OEBPS/package.opf': '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book"><metadata/><manifest><item id="two" href="chapter-2.xhtml" media-type="application/xhtml+xml"/><item id="one" href="chapter-1.xhtml" media-type="application/xhtml+xml"/><item id="map" href="images/map.png" media-type="image/png"/></manifest><spine><itemref idref="one"/><itemref idref="two"/></spine></package>',
        'OEBPS/chapter-2.xhtml': '<html xmlns="http://www.w3.org/1999/xhtml"><body>' + ('' if empty else body2) + '</body></html>',
        'OEBPS/chapter-1.xhtml': '<html xmlns="http://www.w3.org/1999/xhtml"><body>' + ('' if empty else body1) + '</body></html>',
        'OEBPS/images/map.png': image_bytes(),
    }


def mhtml_bytes(empty=False, malicious=False):
    message = MIMEMultipart('related', boundary='F4-BOUNDARY-20261028', type='text/html', start='<main@f4>')
    html = '<html><body>' + ('' if empty else '<h1>MHTML 运输</h1><p>始发上海 00123</p><p>Arrival 2514.00</p><p><img src="cid:route@f4" alt="Route map"/></p><p><img src="map.png" alt="Same route"/></p>')
    if malicious:
        html += '<script>F4_SCRIPT_EXECUTION</script><iframe src="http://127.0.0.1:9/leak"></iframe><p><a href="javascript:alert(1)">Unsafe label</a><img src="https://example.invalid/tracker.png" alt="External caption"/></p><p>&lt;img src=x onerror=alert(1)&gt;</p>'
    html += '</body></html>'
    main = MIMEBase('text', 'html', charset='gb18030')
    main.set_payload(html.encode('gb18030'))
    encoders.encode_quopri(main)
    main['Content-ID'] = '<main@f4>'
    main['Content-Location'] = 'https://archive.invalid/book/index.html'
    secondary = MIMEBase('text', 'html', charset='utf-8')
    secondary.set_payload('<html><body><p>SECONDARY_BODY_NOT_MAIN</p></body></html>'.encode())
    encoders.encode_base64(secondary)
    secondary['Content-Location'] = 'https://archive.invalid/book/other.html'
    image = MIMEBase('image', 'png')
    image.set_payload(image_bytes())
    encoders.encode_base64(image)
    image['Content-ID'] = '<route@f4>'
    image['Content-Location'] = 'https://archive.invalid/book/map.png'
    message.attach(image)
    message.attach(main)
    message.attach(secondary)
    return message.as_bytes(policy=policy.default.clone(linesep='\n'))


def modern_files(empty=False):
    root = {'id': 'r1', 'title': 'Root Logistics', 'children': {'attached': [
        {'id': 'c1', 'title': 'Origin Shanghai', 'labels': ['00123'], 'notes': {'plain': {'content': 'Pickup 08:30'}},
         'children': {'attached': [{'id': 'g1', 'title': 'Grandchild warehouse'}]}},
        {'id': 'c2', 'title': 'Arrival Rotterdam 2514.00', 'image': {'src': 'xap:resources/map.png'}, 'href': 'https://example.invalid'},
    ], 'detached': [{'id': 'd1', 'title': 'Detached Risk'}]}}
    if empty:
        root = {'id': 'empty', 'title': ''}
    sheets = [{'id': 's1', 'title': '' if empty else 'Shipment Sheet', 'rootTopic': root}]
    if not empty:
        sheets.append({'id': 's2', 'title': 'Second Sheet', 'rootTopic': {'id': 'r2', 'title': 'Root Second'}})
    return {'content.json': json.dumps(sheets, ensure_ascii=False),
            'metadata.json': '{"creator":{"name":"F4 synthetic generator"}}',
            'manifest.json': '{"file-entries":{"content.json":{},"resources/map.png":{}}}',
            'resources/map.png': image_bytes()}


def legacy_files(empty=False):
    body = '' if empty else '<title>Legacy Logistics</title><notes><plain>Legacy note 00123</plain></notes><children><topics type="attached"><topic id="lc1"><title>Legacy Shanghai</title><children><topics type="attached"><topic id="lg1"><title>Legacy Grandchild</title></topic></topics></children></topic><topic id="lc2"><title>Legacy Rotterdam 2514.00</title><xhtml:img xhtml:src="xap:resources/map.png"/></topic></topics><topics type="detached"><topic id="ld1"><title>Legacy Detached</title></topic></topics></children>'
    return {'content.xml': '<xmap-content xmlns="urn:xmind:xmap:xmlns:content:2.0" xmlns:xhtml="http://www.w3.org/1999/xhtml" version="2.0"><sheet id="ls1"><title>' + ('' if empty else 'Legacy Sheet') + '</title><topic id="lr1">' + body + '</topic></sheet></xmap-content>',
            'META-INF/manifest.xml': '<manifest xmlns="urn:xmind:xmap:xmlns:manifest:1.0"><file-entry full-path="content.xml" media-type="text/xml"/></manifest>',
            'resources/map.png': image_bytes()}


def encrypted_zip(data):
    value = bytearray(data)
    for signature, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
        cursor = 0
        while (cursor := value.find(signature, cursor)) >= 0:
            flags = struct.unpack_from('<H', value, cursor + offset)[0]
            struct.pack_into('<H', value, cursor + offset, flags | 1)
            cursor += 4
    return bytes(value)


def generate():
    samples = []
    def save(name, data, format, expected=None, reject=None, empty=False):
        (ROOT / name).write_bytes(data)
        record = {'file': name, 'format': format, 'sha256': hashlib.sha256(data).hexdigest(),
                  'size': len(data), 'expected': expected or []}
        if not reject:
            if format == 'mhtml':
                decoded_members = {}
                suffixes = {'text/html': 'html', 'image/png': 'png'}
                message = BytesParser(policy=policy.default).parsebytes(data)
                for index, part in enumerate((p for p in message.walk() if not p.is_multipart()), 1):
                    name = f'mime/part-{index:04d}.' + suffixes.get(part.get_content_type(), 'bin')
                    decoded_members[name] = part.get_payload(decode=True)
            else:
                with ZipFile(BytesIO(data)) as archive:
                    decoded_members = {name: archive.read(name) for name in archive.namelist()}
            record['decoded_members'] = {name: hashlib.sha256(value).hexdigest()
                                         for name, value in decoded_members.items()}
        if reject:
            record['reject'] = reject
        if empty:
            record['empty'] = True
        samples.append(record)
    save('ordered-chapters.epub', zip_bytes(epub_files()), 'epub', ['起运港上海 00123', 'Arrival Rotterdam 2514.00'])
    save('mime-inline.mhtml', mhtml_bytes(), 'mhtml', ['MHTML 运输', '始发上海 00123', 'Arrival 2514.00'])
    save('modern-two-sheets.xmind', zip_bytes(modern_files()), 'xmind', ['Root Logistics', 'Origin Shanghai', 'Grandchild warehouse', 'Detached Risk', 'Root Second'])
    save('legacy-hierarchy.xmind', zip_bytes(legacy_files()), 'xmind', ['Legacy Logistics', 'Legacy Shanghai', 'Legacy Grandchild', 'Legacy Detached'])
    save('unsafe-html.mhtml', mhtml_bytes(malicious=True), 'mhtml', ['Unsafe label', 'External caption'])
    for format, data in [('epub', zip_bytes(epub_files(True))), ('mhtml', mhtml_bytes(True)), ('xmind', zip_bytes(modern_files(True)))]:
        save('empty.' + format, data, format, empty=True)
    save('corrupt.epub', b'PK\x03\x04broken', 'epub', reject='invalid_file')
    save('spoof.xmind', zip_bytes({'unrelated.txt': 'not XMind'}), 'xmind', reject='file_type_mismatch')
    save('encrypted.epub', encrypted_zip(zip_bytes(epub_files())), 'epub', reject='encrypted_file')
    save('traversal.xmind', zip_bytes(modern_files() | {'../escape': b'blocked'}), 'xmind', reject='invalid_file')
    save('expansion.xmind', zip_bytes(modern_files() | {'bomb.txt': b'A' * 1000000}), 'xmind', reject='archive_limits_exceeded')
    save('corrupt.mhtml', b'MIME-Version: 1.0\nContent-Type: multipart/related; boundary=gone\n\nnot multipart', 'mhtml', reject='file_type_mismatch')
    from app.core.config import Settings
    from app.processing.engines import ParserInput
    from app.processing.engines.builtin.archives import parse
    settings = Settings(_env_file=None)
    outputs = {}
    for sample in samples:
        if sample.get('reject'):
            continue
        name = sample['file']
        original = (ROOT / name).read_bytes()
        result = parse(ParserInput(original, name, sample['format'], None), settings)
        manifest_bytes = result.artifacts['source-manifest.json']
        (ROOT / (name + '.source-manifest.json')).write_bytes(manifest_bytes)
        outputs[name] = {
            'outcome': result.outcome, 'markdown': result.markdown,
            'units': [unit.model_dump(exclude_none=True) for unit in result.units],
            'segments': [segment.model_dump(exclude_none=True) for segment in result.segments],
            'diagnostics': [diagnostic.model_dump(exclude_none=True) for diagnostic in result.diagnostics],
            'files': {key: hashlib.sha256(value).hexdigest() for key, value in result.files.items()},
            'source_manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        }
    (ROOT / 'expected-output.json').write_text(
        json.dumps(outputs, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8', newline=chr(10))
    (ROOT / 'manifest.json').write_text(json.dumps({'synthetic': True, 'samples': samples}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    generate()
