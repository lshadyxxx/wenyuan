"""F3 real-format regression. No service/model is mocked into acceptance."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
from dataclasses import replace

import pytest

from app.core.config import Settings
from app.core.parsing_errors import ParserError
from app.processing.engines import ParserInput
from app.processing.engines.builtin.extended_office import parse, availability, FORMAT_HANDLERS
from app.processing.engines.builtin.extended_office import conversion, ooxml
from app.processing.engines.builtin.extended_office.common import MEDIA
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.normalization.result import validate_result
from app.processing.normalization.pipeline import normalize_tables, process_result
from app.processing.normalization.source import remap
from app.processing.normalization.source_manifest import load_source_manifest, verify_source_manifest, lookup_source_manifest

ROOT = Path(__file__).resolve().parents[5] / 'test-data/chat-upload35'
F3 = ROOT / 'F3'


def source(name):
    return ParserInput((F3 / 'samples' / name).read_bytes(), name, name.rsplit('.', 1)[-1], None)


def evidence(output, original):
    assert output.raw_artifact.data == original.content
    assert output.raw_artifact.extension == original.format
    assert output.raw_artifact.media_type.lower() == MEDIA[original.format]
    replay = deserialize_output(serialize_output(output))
    assert serialize_output(replay) == serialize_output(output)
    manifest = load_source_manifest(replay.artifacts['source-manifest.json'])
    locators = [v.locator for v in [*replay.units, *replay.segments]]
    verify_source_manifest(manifest, original_data=original.content, derived_data=replay.files, locators=locators)
    for locator in locators:
        assert locator.kind != 'page'
        entry = lookup_source_manifest(manifest, locator)
        assert entry is not None
        assert entry.target.kind == 'derived_position'
        assert '派生' in entry.target.label
        assert entry.target.artifact in output.artifacts
    assert manifest.original.sha256 == hashlib.sha256(original.content).hexdigest()
    if output.outcome != 'failed':
        normalized = validate_result(replay, None, Settings())
        assert normalized['locations'], original.filename
        pipeline = process_result(replay, None, Settings(), lambda name: '/f3/resources/' + name)
        assert pipeline['locations']
        assert not any(r['state'] == 'unsafe_path' for r in pipeline['resources'])
        for location in pipeline['locations']:
            assert lookup_source_manifest(manifest, location['locator']) is not None
        transformed = normalize_tables(output.markdown)
        mapped = remap(normalized['locations'], output.markdown, transformed)
        assert mapped, original.filename
        for location in mapped:
            assert lookup_source_manifest(manifest, location['locator']) is not None


@pytest.mark.parametrize('extension,marker', [
    ('docm','P0O-DOC-TEXT'), ('xlsm','P0O-XLS-TEXT'), ('pptm','P0O-PPT-TEXT'),
    ('odt','P0O-DOC-TEXT'), ('ods','P0O-XLS-TEXT'), ('odp','P0O-PPT-TEXT'), ('xls','P0O-XLS-TEXT'),
])
def test_real_native_formats(extension, marker):
    original = source('minimal.' + extension)
    output = parse(original, Settings())
    assert marker in output.markdown
    assert output.outcome == 'succeeded'
    assert availability(extension, Settings()) is None
    evidence(output, original)


@pytest.mark.parametrize('extension', ['xls', 'xlsm', 'ods'])
def test_stale_formula_cache_is_999_never_recalculated(extension):
    original = source('stale-cache.' + extension)
    output = parse(original, Settings())
    assert '999' in output.markdown
    assert '1+2' not in output.markdown
    evidence(output, original)


@pytest.mark.parametrize('name', ['empty-cache.xls', 'missing-cache.xlsm', 'missing-cache.ods'])
def test_missing_cache_is_not_zero_or_formula_text(name):
    original = source(name)
    output = parse(original, Settings())
    assert '公式结果不可用' in output.markdown
    assert any(d.code == 'formula_cache_missing' for d in output.diagnostics)
    assert '1+2' not in output.markdown
    evidence(output, original)


@pytest.mark.parametrize('extension', ['xls', 'xlsm', 'ods'])
def test_hidden_rows_columns_and_sheets_preserve_original_numbering(extension):
    output = parse(source('minimal.' + extension), Settings())
    assert 'P0O-HIDDEN-SHEET' in output.markdown
    findings = [d for d in output.diagnostics if d.code == 'hidden_region']
    assert any(d.details['sheet_hidden'] for d in findings)
    assert any(d.details['row_hidden'] for d in findings)
    assert any(d.details['hidden_columns'] for d in findings)
    assert any(u.locator.row == 2 for u in output.units)


@pytest.mark.parametrize('extension', ['odp', 'pptm'])
def test_hidden_slides_and_separate_notes(extension):
    output = parse(source('minimal.' + extension), Settings())
    assert 'P0O-HIDDEN-SLIDE' in output.markdown
    for n in (1, 2):
        assert any(u.locator.slide == n and u.locator.part == 'notes' and
                   'P0O-SPEAKER-NOTES-' + str(n) in u.text for u in output.units)
    assert any(d.code == 'hidden_region' and d.details.get('slide_hidden') for d in output.diagnostics)


def test_native_odf_nested_groups_repeats_whitespace_and_cache():
    original = source('nested-repeat.ods')
    output = parse(original, Settings())
    assert [u.locator.row for u in output.units] == [1, 2, 3, 4, 5]
    assert '999' in output.markdown and '公式结果不可用' in output.markdown
    assert 'MERGED' in output.markdown
    assert any(d.code == 'hidden_region' for d in output.diagnostics)
    evidence(output, original)


def test_native_odf_partial_semantic_row_failure_preserves_other_rows():
    original = source('partial.ods')
    output = parse(original, Settings())
    assert output.outcome == 'partially_succeeded'
    assert 'F3-GOOD-BEFORE' in output.markdown and 'F3-GOOD-AFTER' in output.markdown
    assert next(s for s in output.segments if s.locator.row == 2).status == 'failed'
    evidence(output, original)


def test_odf_budget_bounded_before_expansion():
    with pytest.raises(ParserError) as error:
        parse(source('budget.ods'), Settings())
    assert error.value.code == 'archive_budget_exceeded'


@pytest.mark.parametrize('name', ['empty.ods', 'empty.docm'])
def test_empty_text_is_no_text_content_and_not_ocr_failure(name):
    original = source(name)
    output = parse(original, Settings())
    assert all(s.status == 'empty' for s in output.segments)
    evidence(output, original)
    with pytest.raises(ParserError) as error:
        validate_result(output, None, Settings())
    assert error.value.code == 'no_text_content'


def test_active_content_and_external_relationships_removed_with_cache_unchanged():
    from zipfile import ZipFile
    original = source('active-external.xlsm')
    with ZipFile(BytesIO(original.content)) as z:
        original_sheet = z.read('xl/worksheets/sheet1.xml')
    output = parse(original, Settings())
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    with ZipFile(BytesIO(output.artifacts[manifest.derived[0].filename])) as z:
        assert z.read('xl/worksheets/sheet1.xml') == original_sheet
        for name in z.namelist():
            assert not any(v in name.lower() for v in ('vbaproject', 'activex', 'embeddings', 'externallinks'))
            if name.endswith('.rels'):
                assert b'TargetMode="External"' not in z.read(name)
    assert any(d.code == 'safety_content_omitted' for d in output.diagnostics)
    evidence(output, original)


def test_external_structural_relationship_rejected():
    from zipfile import ZipFile, ZIP_DEFLATED
    original = source('minimal.xlsm')
    out = BytesIO()
    with ZipFile(BytesIO(original.content)) as z, ZipFile(out, 'w', ZIP_DEFLATED) as dest:
        for name in z.namelist():
            data = z.read(name)
            if name == 'xl/_rels/workbook.xml.rels':
                data = data.replace(b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"',
                    b'TargetMode="External" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"')
            dest.writestr(name, data)
    with pytest.raises(ParserError):
        parse(replace(original, content=out.getvalue()), Settings())


@pytest.mark.parametrize('extension', ['doc', 'ppt', 'rtf'])
def test_actual_uno_derived_bytes_run_through_current_handlers(extension, monkeypatch):
    # Real conversion executed in disposable Linux image; this test intentionally
    # substitutes only transport, not the derived Office bytes or app extraction.
    original = source('minimal.' + extension)
    modern = 'pptx' if extension == 'ppt' else 'docx'
    data = (F3 / 'fixtures' / 'converted' / ('minimal.' + extension + '.' + modern)).read_bytes()
    monkeypatch.setattr(conversion, 'convert_legacy', lambda *_: (modern, data, {'version': '7.4.7.2'}))
    output = parse(original, Settings())
    assert ('P0O-PPT-TEXT' if extension == 'ppt' else 'P0O-DOC-TEXT') in output.markdown
    assert any(d.code == 'conversion_applied' for d in output.diagnostics)
    evidence(output, original)


def test_uno_unavailable_does_not_disable_native_formats(monkeypatch):
    monkeypatch.setattr(conversion.sys, 'platform', 'win32')
    for extension in ['doc', 'ppt', 'rtf']:
        assert availability(extension, Settings())
    for extension in ['docm', 'xlsm', 'pptm', 'odt', 'ods', 'odp', 'xls']:
        assert availability(extension, Settings()) is None


def test_wrong_format_and_unavailable_dependency(monkeypatch):
    assert availability('pdf', Settings())
    with pytest.raises(ParserError):
        parse(replace(source('minimal.ods'), format='pdf'), Settings())
    import xlrd
    monkeypatch.setattr(xlrd, '__version__', '9.9')
    assert availability('xls', Settings())
    assert availability('odt', Settings()) is None


def test_real_fixture_hashes_are_current():
    manifest = json.loads((F3/'fixture-manifest.json').read_text())
    for name, expected in manifest['files'].items():
        data = (F3/name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected['sha256']

def test_partial_xls_formula_metadata_failure_preserves_other_sheet():
    original = source('partial.xls')
    output = parse(original, Settings())
    assert output.outcome == 'partially_succeeded'
    assert 'P0O-HIDDEN-SHEET' in output.markdown
    assert any(s.status == 'failed' and s.locator.sheet == 'Visible' for s in output.segments)
    evidence(output, original)


def test_partial_slide_failure_preserves_other_slide(monkeypatch):
    # Upload probe rejects broken root identity; extraction also protects local
    # replay when a previously validated member is corrupted after upload.
    original = source('partial.pptm')
    from app.processing.formats.probes.extended_office import package
    monkeypatch.setattr(ooxml, 'checked', lambda src, cfg: package(src.content, {'max_archive_entries': 2000, 'max_expanded_bytes': 268435456}))
    output = parse(original, Settings())
    assert output.outcome == 'partially_succeeded'
    assert 'P0O-PPT-TEXT' in output.markdown
    assert any(s.locator.slide == 2 and s.status == 'failed' for s in output.segments)
    evidence(output, original)

def test_converter_parent_timeout_signals_and_waits_for_worker(monkeypatch):
    import subprocess
    settings = Settings(office_conversion_timeout_seconds=1)
    monkeypatch.setattr(conversion, 'runtime_reason', lambda _: None)
    monkeypatch.setattr(conversion.signal, 'SIGKILL', 9, raising=False)
    class Process:
        pid = 2147483000
        returncode = None
        calls = 0
        def communicate(self, *args, **kwargs):
            self.calls += 1
            raise subprocess.TimeoutExpired('fake',1)
        def wait(self, timeout=None):
            self.returncode = -15
    process = Process()
    killed = []
    moments = iter([0., 10., 10., 10.])
    monkeypatch.setattr(conversion.time, 'monotonic', lambda: next(moments, 10.))
    monkeypatch.setattr(conversion.subprocess, 'Popen', lambda *a, **k: process)
    monkeypatch.setattr(conversion.os, 'killpg', lambda pid,sig: killed.append((pid,sig)), raising=False)
    with pytest.raises(ParserError) as error:
        conversion.convert_legacy(source('minimal.rtf'),settings)
    assert error.value.code == 'parser_local_timeout'
    assert killed and process.returncode == -15


def test_converter_parent_rejects_unsafe_output_path(monkeypatch):
    settings = Settings()
    monkeypatch.setattr(conversion, 'runtime_reason', lambda _: None)
    monkeypatch.setattr(conversion.signal, 'SIGKILL', 9, raising=False)
    class Process:
        pid = 2147483000
        returncode = 0
        def communicate(self, *args, **kwargs):
            pass
    def launch(*args, **kwargs):
        kwargs['stdout'].write(b'{"output":"../../escape.docx","version":"7.4.7.2"}')
        return Process()
    monkeypatch.setattr(conversion.subprocess, 'Popen', launch)
    monkeypatch.setattr(conversion.os, 'killpg', lambda *args: None, raising=False)
    with pytest.raises(ParserError) as error:
        conversion.convert_legacy(source('minimal.rtf'),settings)
    assert error.value.code == 'invalid_layout'

@pytest.mark.parametrize('extension',['docm','pptm'])
def test_opaque_real_vba_removed_in_each_macro_container(extension):
    from zipfile import ZipFile
    original=source('opaque-vba.'+extension)
    with ZipFile(BytesIO(original.content)) as z:
        name=next(n for n in z.namelist() if n.endswith('vbaProject.bin'))
        assert hashlib.sha256(z.read(name)).hexdigest()=='0ced1464b3677e98f5e3a8c5d80135e18dc98dca39299f1a8cfd2a00999fbf9f'
    output=parse(original,Settings())
    manifest=load_source_manifest(output.artifacts['source-manifest.json'])
    with ZipFile(BytesIO(output.artifacts[manifest.derived[0].filename])) as z:
        assert all('vba' not in n.lower() for n in z.namelist())
    assert any(d.code=='safety_content_omitted' for d in output.diagnostics)
    evidence(output,original)


def test_external_formula_actions_removed_while_cached_value_and_identity_survive():
    from zipfile import ZipFile, ZIP_DEFLATED
    from xml.etree.ElementTree import fromstring, tostring, SubElement
    original = source('stale-cache.xlsm')
    stream = BytesIO()
    with ZipFile(BytesIO(original.content)) as archive, ZipFile(stream, 'w', ZIP_DEFLATED) as dest:
        for name in archive.namelist():
            data = archive.read(name)
            if name == 'xl/worksheets/sheet1.xml':
                worksheet = fromstring(data)
                formula = next(worksheet.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}f'))
                assert formula.text == '1+2'
                formula.text = 'WEBSERVICE("https://example.invalid/")'
                data = tostring(worksheet)
            if name == 'xl/workbook.xml':
                workbook = fromstring(data)
                ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
                names = SubElement(workbook, ns+'definedNames')
                SubElement(names, ns+'definedName', {'name':'Auto_Open'}).text = 'CALL("bad")'
                data = tostring(workbook)
            dest.writestr(name, data)
    original = replace(original, content=stream.getvalue())
    output = parse(original, Settings())
    assert '999' in output.markdown and 'WEBSERVICE' not in output.markdown
    assert output.raw_artifact.data == original.content
    manifest = load_source_manifest(output.artifacts['source-manifest.json'])
    with ZipFile(BytesIO(output.artifacts[manifest.derived[0].filename])) as archive:
        sheet = archive.read('xl/worksheets/sheet1.xml')
        assert b'WEBSERVICE' not in sheet and b'example.invalid' not in sheet
        ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        workbook = fromstring(archive.read('xl/workbook.xml'))
        assert workbook.find(ns+'definedNames') is None
        assert workbook.find(ns+'calcPr').get('calcMode') == 'manual'
        assert workbook.find(ns+'calcPr').get('fullCalcOnLoad') == '0'
        assert workbook.find(ns+'calcPr').get('forceFullCalc') == '0'
        formulas = list(fromstring(sheet).iter(ns+'f'))
        assert formulas and any(not f.text for f in formulas)
    evidence(output, original)
