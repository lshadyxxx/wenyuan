"""Rebuild synthetic P0-S evidence; no OCR, converters or external services."""
from email.message import EmailMessage
from email import policy
import hashlib
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from PIL import Image, ImageDraw, TiffImagePlugin

from app.processing.normalization.source_manifest import (
    build_source_manifest, serialize_source_manifest,
)

ROOT = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(relative, data):
    path = ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def zip_bytes(members):
    buffer = BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_STORED) as archive:
        for name, data in members.items():
            info = ZipInfo(name, date_time=(2026, 10, 28, 0, 0, 0))
            info.compress_type = ZIP_STORED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def archive_case(name, media_type, source, members, expected, adapter):
    write(name, source)
    entries = []
    for index, (member_name, member_type, text) in enumerate(expected):
        entries.append({
            'locator': {'kind': 'block', 'block_index': index, 'block_kind': 'paragraph'},
            'target': {'kind': 'archive_member', 'member': {
                'filename': member_name, 'media_type': member_type,
                'sha256': digest(members[member_name]),
            }},
        })
    manifest = build_source_manifest(
        original_filename=name, original_media_type=media_type, original_data=source,
        adapter_name=adapter, adapter_version='fixture-v1', entries=entries,
    )
    manifest_name = name + '.source-manifest.json'
    write(manifest_name, serialize_source_manifest(manifest))
    return {
        'filename': name, 'media_type': media_type, 'sha256': digest(source),
        'manifest': manifest_name, 'manifest_sha256': manifest.sha256,
        'members': [
            {'filename': member_name, 'media_type': member_type,
             'sha256': digest(members[member_name]), 'expected_text': text,
             'locator': entries[index]['locator']}
            for index, (member_name, member_type, text) in enumerate(expected)
        ],
    }


def generate():
    pages = []
    for index, (text, color) in enumerate([('TIFF PAGE ONE 00123', (170, 20, 30)), ('TIFF PAGE TWO 2514.00', (20, 90, 170))]):
        page = Image.new('RGB', (360, 120), 'white')
        ImageDraw.Draw(page).text((20, 40), text, fill='black', font_size=20)
        ImageDraw.Draw(page).rectangle((0, 0, 9, 9), fill=color)
        page.tag_v2 = TiffImagePlugin.ImageFileDirectory_v2()
        page.tag_v2[270] = text
        pages.append(page)
    buffer = BytesIO()
    try:
        pages[0].save(buffer, format='TIFF', save_all=True, append_images=pages[1:], compression='raw', tiffinfo={270: 'P0-S rendered pages: TIFF PAGE ONE 00123; TIFF PAGE TWO 2514.00'})
    finally:
        for page in pages:
            page.close()
    tiff_data = buffer.getvalue()
    write('two-pages.tiff', tiff_data)
    derived, entries, page_expectations = {}, [], []
    with Image.open(BytesIO(tiff_data)) as source:
        for frame in range(source.n_frames):
            source.seek(frame)
            image = source.convert('RGB')
            try:
                png = BytesIO()
                image.save(png, format='PNG')
                name = f'images/page-{frame + 1}.png'
                data = png.getvalue()
                write(name, data)
                derived[name] = ('image/png', data)
                locator = {'kind': 'image', 'resource': name}
                entries.append({'locator': locator, 'target': {'kind': 'original_page', 'page_number': frame + 1}})
                page_expectations.append({
                    'page_number': frame + 1, 'resource': name, 'sha256': digest(data),
                    'pixels_sha256': digest(image.tobytes()), 'size': list(image.size),
                    'marker_rgb': list(image.getpixel((0, 0))),
                    'expected_description': source.tag_v2[270], 'locator': locator,
                })
            finally:
                image.close()
    manifest = build_source_manifest(
        original_filename='two-pages.tiff', original_media_type='image/tiff',
        original_data=tiff_data, adapter_name='pillow', adapter_version=Image.__version__,
        derived=derived, entries=entries,
    )
    write('two-pages.tiff.source-manifest.json', serialize_source_manifest(manifest))
    tiff_case = {
        'filename': 'two-pages.tiff', 'media_type': 'image/tiff', 'sha256': digest(tiff_data),
        'manifest': 'two-pages.tiff.source-manifest.json', 'manifest_sha256': manifest.sha256,
        'page_count': len(entries), 'pages': page_expectations,
    }

    epub_members = {
        'mimetype': b'application/epub+zip',
        'META-INF/container.xml': b'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        'OEBPS/package.opf': b'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">p0-s-synthetic</dc:identifier><dc:title>P0-S chapters</dc:title><dc:language>en</dc:language><meta property="dcterms:modified">2026-10-28T00:00:00Z</meta></metadata><manifest><item id="one" href="chapter-1.xhtml" media-type="application/xhtml+xml"/><item id="two" href="chapter-2.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine><itemref idref="one"/><itemref idref="two"/></spine></package>',
        'OEBPS/chapter-1.xhtml': '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>One</title></head><body><p>EPUB CHAPTER ONE 00123 第一章</p></body></html>'.encode(),
        'OEBPS/chapter-2.xhtml': '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Two</title></head><body><p>EPUB CHAPTER TWO 2514.00 第二章</p></body></html>'.encode(),
        'OEBPS/nav.xhtml': b'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><ol><li><a href="chapter-1.xhtml">One</a></li><li><a href="chapter-2.xhtml">Two</a></li></ol></nav></body></html>',
    }
    epub = archive_case('two-chapters.epub', 'application/epub+zip', zip_bytes(epub_members), epub_members, [
        ('OEBPS/chapter-1.xhtml', 'application/xhtml+xml', 'EPUB CHAPTER ONE 00123 第一章'),
        ('OEBPS/chapter-2.xhtml', 'application/xhtml+xml', 'EPUB CHAPTER TWO 2514.00 第二章'),
    ], 'epub-fixture')

    xmind_members = {
        'content.json': json.dumps([{'id': 'sheet-1', 'title': 'Synthetic sheet', 'rootTopic': {'id': 'root', 'title': 'XMIND ROOT 00123', 'children': {'attached': [{'id': 'child', 'title': 'XMIND CHILD 2514.00'}]}}}], ensure_ascii=False, separators=(',', ':')).encode(),
        'metadata.json': b'{"creator":{"name":"P0-S fixture","version":"1"},"marker":"XMIND METADATA fixture-v1"}',
        'manifest.json': b'{"file-entries":{"content.json":{},"metadata.json":{}}}',
    }
    xmind = archive_case('two-members.xmind', 'application/x-xmind', zip_bytes(xmind_members), xmind_members, [
        ('content.json', 'application/json', 'XMIND ROOT 00123'),
        ('metadata.json', 'application/json', 'XMIND METADATA fixture-v1'),
    ], 'xmind-json-fixture')

    mime = EmailMessage(policy=policy.default)
    mime['MIME-Version'] = '1.0'
    mime.set_type('multipart/related')
    mime.set_boundary('p0-s-fixed-boundary-v1')
    mime_members = {'index.html': b'<html><body><p>MHTML MAIN 00123</p></body></html>', 'sections/second.html': '<html><body><p>MHTML SECOND 2514.00 第二段</p></body></html>'.encode()}
    for name, data in mime_members.items():
        part = EmailMessage(policy=policy.default)
        part.set_content(data, maintype='text', subtype='html', cte='base64')
        part['Content-Location'] = name
        mime.attach(part)
    mhtml = archive_case('two-members.mhtml', 'multipart/related', mime.as_bytes(), mime_members, [
        ('index.html', 'text/html', 'MHTML MAIN 00123'),
        ('sections/second.html', 'text/html', 'MHTML SECOND 2514.00 第二段'),
    ], 'mime-fixture')

    cases = {'version': 1, 'boundary': 'synthetic local format/hash/mapping verification; no OCR/conversion/service acceptance', 'tiff': tiff_case, 'archives': [epub, mhtml, xmind]}
    write('expected.json', (json.dumps(cases, ensure_ascii=False, indent=2) + '\n').encode())
    print(json.dumps({'tiff_sha256': tiff_case['sha256'], 'archives': {case['filename']: case['sha256'] for case in cases['archives']}}, indent=2))


if __name__ == '__main__':
    generate()
