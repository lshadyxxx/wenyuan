"""F4 real synthetic fixtures; direct parsing and production normalization."""
import hashlib
from html import unescape
import importlib.util
from io import BytesIO
import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin.archives import FORMAT_HANDLERS, availability, parse, parse_bounded
from app.processing.engines.builtin.archives.safety import Bounds
from app.processing.formats.probes.archives import inspect, validate_epub, validate_mhtml, validate_xmind
from app.processing.formats.probes._checks import ProbeRejected
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source_manifest import (load_source_manifest, lookup_source_manifest, verify_source_manifest)

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35/F4'
MANIFEST = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
SPEC = importlib.util.spec_from_file_location('f4_generator', ROOT / 'generate_samples.py')
GEN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GEN)
GOOD = [s for s in MANIFEST['samples'] if not s.get('reject') and not s.get('empty')]
SETTINGS = Settings(_env_file=None)
LIMITS = {'max_expanded_bytes': 268435456, 'max_archive_entries': 2000, 'max_image_pixels': 40000000}


def source(sample):
    return ParserInput((ROOT / sample['file']).read_bytes(), sample['file'], sample['format'], None)


def test_exports_and_real_worktree():
    import app
    assert Path(app.__file__).resolve() == Path(__file__).resolve().parents[4] / 'app/__init__.py'
    assert set(FORMAT_HANDLERS) == {'epub', 'mhtml', 'xmind'}
    assert availability(SETTINGS) is None


@pytest.mark.parametrize('sample', MANIFEST['samples'], ids=lambda s: s['file'])
def test_fixtures_exact_source_hash(sample):
    data = (ROOT / sample['file']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sample['sha256']
    assert len(data) == sample['size']


@pytest.mark.parametrize('sample', GOOD, ids=lambda s: s['file'])
def test_actual_content_source_manifest_and_normalization(sample):
    original = source(sample)
    inspect(ROOT / sample['file'], LIMITS, sample['format'])
    output = parse(original, SETTINGS)
    assert output.raw_artifact.data == original.content
    assert output.raw_artifact.media_type == {'epub': 'application/epub+zip', 'mhtml': 'multipart/related', 'xmind': 'application/x-xmind'}[sample['format']]
    assert all(value in unescape(output.markdown) for value in sample['expected'])
    assert output.outcome == 'succeeded'
    assert output.reported_pages is None
    assert all(item.locator.kind != 'page' for item in output.units + output.segments)
    segment_keys = [s.locator.model_dump_json() for s in output.segments]
    assert len(segment_keys) == len(set(segment_keys))
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    locators = [i.locator for i in output.units + output.segments]
    locators += [i.locator for i in output.diagnostics if i.locator is not None]
    verify_source_manifest(manifest, original_data=original.content, derived_data=output.files, member_data=output.files, locators=locators)
    assert all(lookup_source_manifest(manifest, locator).target.kind == 'archive_member' for locator in locators)
    assert all(entry.target.member.filename in output.files for entry in manifest.entries)
    replay = deserialize_output(serialize_output(output))
    assert replay.model_dump() == output.model_dump()
    normalized = process_result(replay, None, SETTINGS, lambda name: '/private/' + name)
    assert normalized['parse_outcome'] == 'succeeded'
    assert normalized['page_states'] == [] and normalized['parsed_pages'] is None
    assert all(value in unescape(normalized['markdown']) for value in sample['expected'])
    assert normalized['locations']
    assert all(location['locator']['kind'] != 'page' for location in normalized['locations'])
    assert normalized['files']['source-manifest.json'] == output.artifacts['source-manifest.json']
    assert normalized['resources'] and all(resource['state'] == 'stored' for resource in normalized['resources'])
    for resource in normalized['resources']:
        assert resource['name'] in output.resources
        assert resource['reference'].startswith('resource://')
    verify_source_manifest(manifest, original_data=original.content, derived_data=normalized['files'], member_data=normalized['files'], locators=locators)
    first = manifest.entries[0].target.member.filename
    with pytest.raises(ValueError, match='sha256'):
        verify_source_manifest(manifest, original_data=original.content, derived_data=output.files, member_data=output.files | {first: b'tampered'})


def test_epub_uses_spine_not_zip_or_manifest_order():
    output = parse(ParserInput(GEN.zip_bytes(GEN.epub_files()), 'book.epub', 'epub', None), SETTINGS)
    assert output.markdown.index('Chapter One') < output.markdown.index('Chapter Two')
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    origins = [lookup_source_manifest(manifest, unit.locator).target.member.filename for unit in output.units]
    assert origins[0] == 'OEBPS/chapter-1.xhtml'
    assert origins[-1] == 'OEBPS/chapter-2.xhtml'
    assert len(output.resources) == 1
    assert all(output.files[entry.target.member.filename] for entry in manifest.entries)


def test_mime_main_start_charset_cid_location_and_decoded_member_hashes():
    output = parse(ParserInput(GEN.mhtml_bytes(), 'web.mhtml', 'mhtml', None), SETTINGS)
    assert 'SECONDARY_BODY_NOT_MAIN' not in output.markdown
    assert '始发上海' in output.markdown
    assert len(output.resources) == 1 and output.markdown.count('f4-derived/images/') == 2
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    main = next(e.target.member for e in manifest.entries if e.locator.kind == 'block')
    assert main.filename == 'mime/part-0002.html'
    assert '始发上海' in output.artifacts[main.filename].decode('gb18030')
    assert main.sha256 == hashlib.sha256(output.artifacts[main.filename]).hexdigest()
    assert b'SECONDARY_BODY_NOT_MAIN' in output.artifacts['mime/part-0003.html']
    assert any(d.code == 'coverage_limited' for d in output.diagnostics)


@pytest.mark.parametrize('name', ['modern-two-sheets.xmind', 'legacy-hierarchy.xmind'])
def test_xmind_topic_hierarchy_is_preserved(name):
    output = parse(ParserInput((ROOT/name).read_bytes(), name, 'xmind', None), SETTINGS)
    metadata = json.loads(next(value for key,value in output.artifacts.items() if key.endswith('/container.json')))
    topics = [item for item in metadata['hierarchy'] if item['kind'] == 'topic']
    assert topics[0]['depth'] == 0
    assert topics[1]['parent'] == topics[0]['path'] and topics[1]['depth'] == 1
    assert topics[2]['parent'] == topics[1]['path'] and topics[2]['depth'] == 2
    assert any(t['relation'] == 'detached' for t in topics)
    if name.startswith('modern'):
        assert all(u.locator.kind == 'json_path' for u in output.units)
        assert any(t['sheet'] == 1 for t in topics)
    else:
        assert all(u.locator.kind == 'block' for u in output.units)
    assert any(d.code == 'coverage_limited' for d in output.diagnostics)


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('empty')], ids=lambda s: s['file'])
def test_structurally_valid_empty_maps_original_and_reports_no_text(sample):
    output = parse(source(sample), SETTINGS)
    assert output.outcome == 'failed' and not output.units
    assert all(s.status == 'empty' for s in output.segments)
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    verify_source_manifest(manifest, original_data=source(sample).content, derived_data=output.files, member_data=output.files, locators=[s.locator for s in output.segments])
    with pytest.raises(ParserError) as error:
        process_result(output, None, SETTINGS, lambda name: name)
    assert error.value.code == 'no_text_content'


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if s.get('reject')], ids=lambda s: s['file'])
def test_known_hostile_files_rejected_in_probe_and_handler(sample):
    with pytest.raises(ProbeRejected) as error:
        inspect(ROOT / sample['file'], LIMITS, sample['format'])
    assert error.value.code == sample['reject']
    with pytest.raises(ParserError):
        parse(source(sample), SETTINGS)


@pytest.mark.parametrize('fmt', ['epub', 'mhtml', 'xmind'])
def test_public_bounded_probe_real_subprocess(fmt):
    sample = next(s for s in GOOD if s['format'] == fmt)
    probe = {'epub': validate_epub, 'mhtml': validate_mhtml, 'xmind': validate_xmind}[fmt]
    stream = BytesIO(source(sample).content)
    verified = probe(stream, sample['file'], 2000000, 10)
    assert verified.format == fmt and verified.sha256 == sample['sha256']
    assert verified.pages is None and stream.tell() == 0


@pytest.mark.parametrize('sample', GOOD, ids=lambda s:s['file'])
def test_expected_decoded_member_hash_inventory(sample):
    from email import policy
    from email.parser import BytesParser
    from zipfile import ZipFile
    data=source(sample).content
    if sample['format']=='mhtml':
        message=BytesParser(policy=policy.default).parsebytes(data)
        extensions={'text/html':'html','image/png':'png'}
        decoded={}
        for index,part in enumerate((p for p in message.walk() if not p.is_multipart()),1):
            name=f'mime/part-{index:04d}.'+extensions.get(part.get_content_type(),'bin')
            decoded[name]=part.get_payload(decode=True)
    else:
        with ZipFile(BytesIO(data)) as archive:
            decoded={name:archive.read(name) for name in archive.namelist()}
    actual={name:hashlib.sha256(value).hexdigest() for name,value in decoded.items()}
    assert actual==sample['decoded_members']
    result=parse(source(sample),SETTINGS)
    manifest=load_source_manifest(result.artifacts['source-manifest.json'])
    assert all(entry.target.member.sha256==actual[entry.target.member.filename] for entry in manifest.entries)


def test_epub_captured_chapter_link_metadata():
    result=parse(ParserInput(GEN.zip_bytes(GEN.epub_files()),'book.epub','epub',None),SETTINGS)
    metadata=json.loads(next(value for key,value in result.artifacts.items() if key.endswith('/container.json')))
    assert metadata['spine']==['OEBPS/chapter-1.xhtml','OEBPS/chapter-2.xhtml']
    assert metadata['links']==[{'member':'OEBPS/chapter-1.xhtml','target_member':'OEBPS/chapter-2.xhtml',
                               'reference':'chapter-2.xhtml#two','label':'Next chapter'}]


@pytest.mark.parametrize('sample', [s for s in MANIFEST['samples'] if not s.get('reject')], ids=lambda s:s['file'])
def test_saved_source_manifest_evidence_is_reproducible(sample):
    result=parse(source(sample),SETTINGS)
    saved=(ROOT/(sample['file']+'.source-manifest.json')).read_bytes()
    assert result.artifacts['source-manifest.json']==saved
    evidence=json.loads((ROOT/'expected-output.json').read_text(encoding='utf-8'))[sample['file']]
    assert evidence['files']=={name:hashlib.sha256(value).hexdigest() for name,value in result.files.items()}
    assert evidence['source_manifest_sha256']==hashlib.sha256(saved).hexdigest()


def test_availability_reports_missing_existing_dependency_without_install(monkeypatch):
    import builtins
    original_import=builtins.__import__
    def missing(name,*args,**kwargs):
        if name=='defusedxml.ElementTree':
            raise ImportError('fixture missing dependency')
        return original_import(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',missing)
    assert 'defusedxml' in availability(SETTINGS)
