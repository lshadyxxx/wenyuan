"""Container aliases, expansion, MIME/XSS, XML entities, versions and deadlines."""
import importlib.util
from io import BytesIO
from pathlib import Path
import socket
import stat
import time
import warnings
from zipfile import ZipFile, ZipInfo

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin.archives import parse, parse_bounded
from app.processing.engines.builtin.archives.safety import (Bounds, ArchiveInvalid, ArchiveLimit, read_zip, safe_path)
from app.processing.formats.probes.archives import inspect
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.normalization.pipeline import process_result

ROOT=Path(__file__).resolve().parents[5]/'test-data/chat-upload35/F4'
SPEC=importlib.util.spec_from_file_location('f4_safety_generator', ROOT/'generate_samples.py')
GEN=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GEN)
SETTINGS=Settings(_env_file=None)


def run(files, fmt='xmind', bounds=None):
    source=ParserInput(GEN.zip_bytes(files), 'sample.'+fmt, fmt, None)
    return parse_bounded(source,bounds or Bounds())


@pytest.mark.parametrize('name', ['/absolute', '../traverse', 'a/../b', 'a/./b', 'a//b', 'a\\b',
    'C:drive', 'a%2fb', 'a?query', 'a#fragment', 'a\x00b', 'a\nb', 'CON.txt', 'aux', 'COM1', 'a.', 'a ',
    'e\u0301.txt', '//host/share', 'a/<b>', 'a/|b', 'a/*b', ''])
def test_unsafe_and_alias_paths_rejected(name):
    with pytest.raises(ArchiveInvalid):
        safe_path(name)


@pytest.mark.parametrize('extra', ['../escape', 'content.JSON', 'content.json/child', 'resources/../map.png', 'a%2fb', 'CON.txt', 'e\u0301.txt'])
def test_all_members_checked_including_unreferenced(extra):
    with pytest.raises(ArchiveInvalid):
        run(GEN.modern_files()|{extra:b'blocked'})


def test_duplicate_name_and_case_directory_alias():
    buffer=BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        with ZipFile(buffer,'w') as archive:
            archive.writestr('content.json',b'[]')
            archive.writestr('content.json',b'[]')
    with pytest.raises(ArchiveInvalid):
        read_zip(buffer.getvalue(),Bounds())
    with pytest.raises(ArchiveInvalid):
        run(GEN.modern_files()|{'CONTENT.JSON/child':b'bad'})


@pytest.mark.parametrize('mode', [stat.S_IFLNK|0o777, stat.S_IFIFO|0o600, stat.S_IFSOCK|0o600])
def test_symlink_and_special_files_rejected(mode):
    buffer=BytesIO()
    with ZipFile(buffer,'w') as archive:
        info=ZipInfo('link')
        info.create_system=3
        info.external_attr=mode<<16
        archive.writestr(info,b'target')
    with pytest.raises(ArchiveInvalid):
        read_zip(buffer.getvalue(),Bounds())


@pytest.mark.parametrize('bounds', [Bounds(input_bytes=64),Bounds(entries=2),Bounds(expanded_bytes=128),
    Bounds(text_chars=16),Bounds(nodes=2),Bounds(seconds=0),Bounds(depth=2)])
def test_input_expansion_entry_text_tree_and_time_budgets(bounds):
    with pytest.raises((ArchiveInvalid,ArchiveLimit)):
        run(GEN.modern_files(),bounds=bounds)


def test_compression_ratio_even_for_unreferenced_member():
    with pytest.raises(ArchiveLimit):
        run(GEN.modern_files()|{'unused.txt':b'A'*100000})


def test_corrupt_member_crc_rejected():
    data=bytearray(GEN.zip_bytes({'content.json':b'[{"rootTopic":{"title":"okay"}}]'}, compression=0))
    offset=data.index(b'okay')
    data[offset]=ord('n')
    with pytest.raises(ArchiveInvalid):
        read_zip(bytes(data),Bounds())


@pytest.mark.parametrize('xml_payload', [
    '<!DOCTYPE x [<!ENTITY data SYSTEM "file:///C:/Windows/win.ini">]><x>&data;</x>',
    '<!DOCTYPE x SYSTEM "http://127.0.0.1:9/entity"><x/>',
    '<!DOCTYPE x [<!ENTITY a "repeat">]><x>&a;&a;</x>',
])
@pytest.mark.parametrize('fmt', ['epub','xmind'])
def test_dtd_and_entity_rejected_without_network(xml_payload,fmt,monkeypatch):
    def forbidden(*args,**kwargs):
        pytest.fail('network called')
    monkeypatch.setattr(socket,'create_connection',forbidden)
    files=GEN.epub_files() if fmt=='epub' else GEN.legacy_files()
    files['META-INF/container.xml' if fmt=='epub' else 'content.xml']=xml_payload
    with pytest.raises(ArchiveInvalid):
        run(files,fmt)


@pytest.mark.parametrize('replacement', ['version="9.0"', 'version="1.0"'])
def test_xmind_unsupported_xml_versions_rejected(replacement):
    files=GEN.legacy_files()
    files['content.xml']=files['content.xml'].replace('version="2.0"',replacement)
    with pytest.raises(ArchiveInvalid):
        run(files)


@pytest.mark.parametrize('content', ['{}','[]','[{"rootTopic":[]}]','[{"rootTopic":{"title":42}}]',
    '[{"rootTopic":{"title":"one","title":"two"}}]',
    '[{"rootTopic":{"children":{"unknown":[]}}}]','[{"rootTopic":{"children":[]}}]',
    '[{"rootTopic":{"notes":{"plain":"wrong"}}}]','[{"rootTopic":{"image":"wrong"}}]'])
def test_malformed_xmind_json_rejected(content):
    with pytest.raises(ArchiveInvalid):
        run({'content.json':content})


def test_json_preferred_when_legacy_fallback_present():
    result=run(GEN.modern_files()|GEN.legacy_files())
    assert 'Root Logistics' in result.markdown and 'Legacy Logistics' not in result.markdown
    assert any('fallback' in d.message for d in result.diagnostics)


def test_epub2_supported_and_missing_spine_rejected():
    files=GEN.epub_files()
    files['OEBPS/package.opf']=files['OEBPS/package.opf'].replace('version="3.0"','version="2.0"')
    assert 'Chapter One' in run(files,'epub').markdown
    files['OEBPS/package.opf']=files['OEBPS/package.opf'].replace('idref="one"','idref="absent"')
    with pytest.raises(ArchiveInvalid):
        run(files,'epub')


def test_epub_encryption_xml_rejected():
    files=GEN.epub_files()|{'META-INF/encryption.xml':'<encryption><EncryptedData/></encryption>'}
    with pytest.raises(ParserError) as error:
        parse(ParserInput(GEN.zip_bytes(files),'encrypted.epub','epub',None),SETTINGS)
    assert error.value.code=='encrypted_file'


def test_xss_external_links_and_xml_text_cannot_create_active_markdown(monkeypatch):
    def forbidden(*args,**kwargs):
        pytest.fail('external request attempted')
    monkeypatch.setattr(socket,'create_connection',forbidden)
    output=parse(ParserInput(GEN.mhtml_bytes(malicious=True),'unsafe.mhtml','mhtml',None),SETTINGS)
    for value in ['F4_SCRIPT_EXECUTION','<script','<iframe','javascript:','https://example.invalid/tracker.png','<img src=x']:
        assert value not in output.markdown
    assert r'&lt;img src=x onerror=alert\(1\)&gt;' in output.markdown
    assert 'Unsafe label' in output.markdown and 'External caption' in output.markdown
    assert any(d.code=='safety_content_omitted' for d in output.diagnostics)
    normalized=process_result(output,None,SETTINGS,lambda name:'/private/'+name)
    assert all(resource['state']=='stored' for resource in normalized['resources'])


def test_mime_invalid_base64_duplicate_alias_bad_charset_and_encryption():
    original=GEN.mhtml_bytes()
    cases=[original.replace(b'Content-Transfer-Encoding: base64',b'Content-Transfer-Encoding: bad',1),
           original.replace(b'charset="gb18030"',b'charset="no-such-charset"'),
           original.replace(b'<route@f4>',b'<main@f4>',1),
           original.replace(b'Content-Type: multipart/related',b'Content-Type: multipart/encrypted',1)]
    for data in cases:
        with pytest.raises(ParserError):
            parse(ParserInput(data,'bad.mhtml','mhtml',None),SETTINGS)


def test_mime_entry_decoded_bytes_and_timeout_limits():
    source=ParserInput(GEN.mhtml_bytes(),'web.mhtml','mhtml',None)
    for bounds in [Bounds(entries=2),Bounds(expanded_bytes=32),Bounds(seconds=0),Bounds(input_bytes=64)]:
        with pytest.raises(ArchiveInvalid):
            parse_bounded(source,bounds)


def test_unsafe_inline_images_are_omitted_and_pixel_limits_reject():
    files=GEN.epub_files()
    files['OEBPS/images/map.png']=b'not PNG'
    result=run(files,'epub')
    assert not result.resources and 'Route map' in result.markdown
    assert any(d.code=='safety_content_omitted' for d in result.diagnostics)
    with pytest.raises(ArchiveLimit):
        run(GEN.epub_files(),'epub',Bounds(image_pixels=100))


def test_probe_limits_are_enforced_before_reading(tmp_path):
    path=tmp_path/'book.epub'
    path.write_bytes(GEN.zip_bytes(GEN.epub_files()))
    for limits in [{'max_expanded_bytes':16,'max_archive_entries':2000},
                   {'max_expanded_bytes':2000000,'max_archive_entries':2}]:
        with pytest.raises(ProbeRejected) as error:
            inspect(path,limits,'epub')
        assert error.value.code=='archive_limits_exceeded'


def test_mime_8bit_preserves_decoded_original_octets_and_crlf():
    from email import encoders, policy
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from app.processing.normalization.source_manifest import load_source_manifest
    message=MIMEMultipart('related',boundary='8BIT')
    part=MIMEBase('text','html',charset='gb18030')
    original='<html><body><p>八位原件 上海 00123</p></body></html>'.encode('gb18030')
    part.set_payload(original)
    part['Content-Transfer-Encoding']='8bit'
    message.attach(part)
    raw=message.as_bytes(policy=policy.SMTP)
    output=parse(ParserInput(raw,'octets.mhtml','mhtml',None),SETTINGS)
    assert '八位原件 上海 00123' in output.markdown
    manifest=load_source_manifest(output.artifacts['source-manifest.json'])
    member=manifest.entries[0].target.member.filename
    assert output.artifacts[member]==original


@pytest.mark.parametrize('transfer', ['base64','quoted-printable','7bit','unknown'])
def test_mime_malformed_transfer_payload_rejected(transfer):
    data=('MIME-Version: 1.0\nContent-Type: multipart/related; boundary=F4\n\n--F4\n'
          'Content-Type: text/html; charset=utf-8\nContent-Transfer-Encoding: '+transfer+'\n\n'
          '<html>invalid =QQ @@@</html>\n--F4--\n').encode()
    if transfer=='7bit':
        data=data.replace(b'invalid',b'\xff')
    with pytest.raises(ParserError):
        parse(ParserInput(data,'bad.mhtml','mhtml',None),SETTINGS)


@pytest.mark.parametrize('family',['json','xml'])
def test_xmind_rich_notes_strip_active_namespaced_elements(family):
    import json
    if family=='json':
        files={'content.json':json.dumps([{'title':'Sheet','rootTopic':{'title':'Root',
            'notes':{'html':{'content':'<html><body><p>Useful notes 00123</p><script>LEAK_SCRIPT</script></body></html>'}}}}])}
    else:
        files=GEN.legacy_files()
        files['content.xml']=files['content.xml'].replace('<plain>Legacy note 00123</plain>',
            '<html><xhtml:p>Useful notes 00123</xhtml:p><xhtml:script>LEAK_SCRIPT</xhtml:script></html>')
    output=run(files)
    assert 'Useful notes 00123' in output.markdown
    assert 'LEAK_SCRIPT' not in output.markdown
    assert '<script' not in output.markdown


def test_modern_json_labels_and_notes_use_actual_field_paths():
    result=run(GEN.modern_files())
    paths=[unit.locator.path for unit in result.units]
    assert '$[0].rootTopic.children.attached[0].labels' in paths
    assert '$[0].rootTopic.children.attached[0].notes.plain.content' in paths


def test_svg_external_images_and_markdown_injected_alt_are_safe():
    files=GEN.epub_files()
    files['OEBPS/package.opf']=files['OEBPS/package.opf'].replace('map.png','map.svg').replace('image/png','image/svg+xml')
    files['OEBPS/chapter-1.xhtml']=files['OEBPS/chapter-1.xhtml'].replace('map.png','map.svg').replace('Route map', 'bad](&quot;javascript:alert(1)&quot;)')
    files['OEBPS/images/map.svg']='<svg xmlns="http://www.w3.org/2000/svg"><script>LEAK_SCRIPT</script></svg>'
    output=run(files,'epub')
    assert not output.resources
    assert '<svg' not in output.markdown and 'LEAK_SCRIPT' not in output.markdown
    assert '](' not in output.markdown
    assert any(d.code=='safety_content_omitted' for d in output.diagnostics)


def test_epub_local_relative_image_and_percent_encoding_bind_safely():
    files=GEN.epub_files()
    files['OEBPS/chapter-1.xhtml']=files['OEBPS/chapter-1.xhtml'].replace('images/map.png','../OEBPS/images/map%2epng')
    output=run(files,'epub')
    assert len(output.resources)==1
    normalized=process_result(output,None,SETTINGS,lambda name:'/private/'+name)
    assert all(r['state']=='stored' for r in normalized['resources'])


def test_equal_raster_bytes_in_distinct_members_have_distinct_manifest_identity():
    files=GEN.epub_files()
    files['OEBPS/images/other.png']=files['OEBPS/images/map.png']
    files['OEBPS/package.opf']=files['OEBPS/package.opf'].replace('</manifest>',
        '<item id="other" href="images/other.png" media-type="image/png"/></manifest>')
    files['OEBPS/chapter-1.xhtml']=files['OEBPS/chapter-1.xhtml'].replace('</body>',
        '<img src="images/other.png" alt="Second map"/></body>')
    output=run(files,'epub')
    assert len(output.resources)==2
    from app.processing.normalization.source_manifest import load_source_manifest
    manifest=load_source_manifest(output.artifacts['source-manifest.json'])
    images=[entry for entry in manifest.entries if entry.locator.kind=='image']
    assert len(images)==2
    assert images[0].target.member.filename != images[1].target.member.filename


def test_reserved_artifact_namespace_cannot_overwrite_member_bytes():
    files=GEN.epub_files()|{'f4-derived/container.json':'original metadata'}
    output=run(files,'epub')
    assert 'f4-derived-/container.json' in output.artifacts
    assert all(name.startswith('f4-derived-/images/') for name in output.resources)


def test_path_components_cannot_alias_case_across_distinct_members():
    with pytest.raises(ArchiveInvalid):
        run(GEN.modern_files()|{'Resources/other.png':GEN.image_bytes()})


def test_inline_caption_brackets_and_newlines_still_bind_after_normalization():
    files=GEN.epub_files()
    files['OEBPS/chapter-1.xhtml']=files['OEBPS/chapter-1.xhtml'].replace('Route map','Map [A]&#10;Line 2')
    result=run(files,'epub')
    normalized=process_result(result,None,SETTINGS,lambda name:'/private/'+name)
    assert len(normalized['resources'])==1
    assert normalized['resources'][0]['state']=='stored'
    assert normalized['resources'][0]['name'] in result.resources


def test_mime_multipart_alternative_selects_preferred_html_and_keeps_originals():
    from email import encoders, policy
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    message=MIMEMultipart('related',boundary='RELATED')
    alternative=MIMEMultipart('alternative',boundary='ALTERNATIVE')
    for subtype,content in [('plain','Plain fallback'),('html','<html><body><p>Preferred HTML 00123</p></body></html>')]:
        part=MIMEBase('text',subtype,charset='utf-8')
        part.set_payload(content.encode())
        encoders.encode_base64(part)
        alternative.attach(part)
    message.attach(alternative)
    output=parse(ParserInput(message.as_bytes(policy=policy.default),'alternative.mhtml','mhtml',None),SETTINGS)
    assert 'Preferred HTML 00123' in output.markdown and 'Plain fallback' not in output.markdown
    assert output.artifacts['mime/part-0001.txt']==b'Plain fallback'


def test_xmind_json_html_notes_have_depth_budget():
    import json
    markup='<div>'*140+'deep'+'</div>'*140
    files={'content.json':json.dumps([{'rootTopic':{'title':'Root','notes':{'html':{'content':markup}}}}])}
    with pytest.raises(ArchiveLimit):
        run(files)


def test_mime_path_header_cannot_write_files(tmp_path):
    from email import policy, encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    message=MIMEMultipart('related',boundary='PATHS')
    main=MIMEBase('text','html',charset='utf-8')
    main.set_payload(b'<html><body><p>Captured body 00123</p></body></html>')
    encoders.encode_base64(main)
    main['Content-Location']='file:///C:/Windows/win.ini'
    main['Content-Disposition']='inline; filename="../../escape.html"'
    message.attach(main)
    output=parse(ParserInput(message.as_bytes(policy=policy.default),'paths.mhtml','mhtml',None),SETTINGS)
    assert 'mime/part-0001.html' in output.artifacts
    assert not any('escape' in name or '..' in name or ':' in name for name in output.files)
