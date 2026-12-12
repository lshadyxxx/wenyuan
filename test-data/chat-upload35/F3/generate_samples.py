"""Reproducible F3 fixtures; P0-O originals are read-only inputs."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

ROOT = Path(__file__).resolve().parent
INPUT = ROOT.parent / 'P0-O'


def archive(files):
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as zipped:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(2026, 10, 28, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            zipped.writestr(info, data)
    return out.getvalue()


def mutate(name, source, changes):
    with ZipFile(BytesIO(source)) as zipped:
        files = {n: zipped.read(n) for n in zipped.namelist() if not n.endswith('/')}
    for key, value in changes.items():
        files[key] = value(files.get(key, b'')) if callable(value) else value
    (ROOT / 'samples' / name).write_bytes(archive(files))


def main():
    (ROOT / 'samples').mkdir(exist_ok=True)
    for path in (INPUT / 'samples').iterdir():
        shutil.copyfile(path, ROOT / 'samples' / path.name)
    ods = (INPUT / 'samples/minimal.ods').read_bytes()
    def sheet_xml(rows):
        return ('''<?xml version="1.0"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
<office:body><office:spreadsheet><table:table table:name="F3">''' + rows +
'''</table:table></office:spreadsheet></office:body></office:document-content>''').encode()
    rows = '''<table:table-column table:number-columns-repeated="3" table:visibility="collapse"/>
<table:table-row-group><table:table-row table:number-rows-repeated="2"><table:table-cell office:value-type="string" table:number-columns-repeated="2"><text:p>F3<span/> A<text:s text:c="3"/>B<text:tab/>C<text:line-break/>D</text:p></table:table-cell></table:table-row></table:table-row-group>
<table:table-row><table:table-cell table:formula="of:=1+2" office:value-type="float" office:value="999"><text:p>3</text:p></table:table-cell></table:table-row>
<table:table-row><table:table-cell table:formula="of:=1+2" office:value-type="float"/></table:table-row>
<table:table-row><table:table-cell office:value-type="string" table:number-columns-spanned="2"><text:p>MERGED</text:p></table:table-cell><table:covered-table-cell/></table:table-row>'''
    mutate('nested-repeat.ods', ods, {'content.xml': sheet_xml(rows)})
    mutate('partial.ods', ods, {'content.xml': sheet_xml(
        '<table:table-row><table:table-cell office:value-type="string"><text:p>F3-GOOD-BEFORE</text:p></table:table-cell></table:table-row>'
        '<table:table-row><table:table-cell office:value-type="float" office:value="BAD" table:style-name="bad"/></table:table-row>'
        '<table:table-row><table:table-cell office:value-type="string"><text:p>F3-GOOD-AFTER</text:p></table:table-cell></table:table-row>').replace(
            b'<office:body>', b'<office:automatic-styles xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0"><number:number-style style:name="bad-number"><number:number number:decimal-places="2"/></number:number-style><style:style style:name="bad" style:data-style-name="bad-number"/></office:automatic-styles><office:body>')})
    mutate('budget.ods', ods, {'content.xml': sheet_xml('<table:table-row table:number-rows-repeated="999999999"><table:table-cell/></table:table-row>')})
    mutate('empty.ods', ods, {'content.xml': sheet_xml('<table:table-row><table:table-cell/></table:table-row>')})
    macro = (INPUT / 'samples/minimal.xlsm').read_bytes()
    mutate('active-external.xlsm', macro, {
        'xl/activeX/activeX1.bin': b'F3-INERT-ACTIVEX',
        'xl/embeddings/oleObject1.bin': b'F3-INERT-OBJECT',
        'xl/_rels/workbook.xml.rels': lambda b: b.replace(b'</Relationships>',
            b'<Relationship Id="evil" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLink" TargetMode="External" Target="https://example.invalid/secret"/></Relationships>')})
    with ZipFile(BytesIO(macro)) as zipped:
        vba = zipped.read('xl/vbaProject.bin')
    for fmt, folder, main in [('docm', 'word', 'document.xml'), ('pptm', 'ppt', 'presentation.xml')]:
        # Exact genuine VBA project bytes are treated as opaque data and removed.
        # Content main types and relationships match each macro container; this
        # does not assert the Excel-authored VBA is executable in Word/PowerPoint.
        mutate('opaque-vba.' + fmt, (INPUT / 'samples' / ('minimal.' + fmt)).read_bytes(), {
            folder + '/vbaProject.bin': vba,
            folder + '/_rels/' + main + '.rels': lambda b: b.replace(b'</Relationships>',
                b'<Relationship Id="F3VBA" Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject" Target="vbaProject.bin"/></Relationships>'),
            '[Content_Types].xml': lambda b: b.replace(b'</Types>',
                ('<Override PartName="/' + folder + '/vbaProject.bin" ContentType="application/vnd.ms-office.vbaProject"/></Types>').encode())})
    pptm = (INPUT / 'samples/minimal.pptm').read_bytes()
    mutate('partial.pptm', pptm, {'ppt/slides/slide2.xml': b'<sld xmlns="urn:f3:wrong"/>'})
    with ZipFile(BytesIO((INPUT / 'samples/minimal.docm').read_bytes())) as zipped:
        document = zipped.read('word/document.xml')
    mutate('empty.docm', (INPUT / 'samples/minimal.docm').read_bytes(), {
        'word/document.xml': b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>'})
    # Corrupt only a FORMULA record's token length, preserving the other sheet.
    import struct
    data = (INPUT/'samples/minimal.xls').read_bytes()
    from xlrd.compdoc import CompDoc
    stream = bytes(CompDoc(data).get_named_stream('Workbook'))
    from app.processing.engines.builtin.extended_office.xls import records
    # Find a unique real record in the CFB bytes, never relabel modern XML as XLS.
    from app.processing.engines.builtin.extended_office.xls import formula_metadata
    assert formula_metadata(stream)[0]
    pos = 0
    while pos + 4 <= len(stream):
        code, size = struct.unpack_from('<HH', stream, pos)
        if code == 6 and size >= 22:
            record = stream[pos:pos+size+4]
            offset = data.find(record)
            if offset >= 0 and data.find(record, offset+1) < 0:
                variant = bytearray(data)
                struct.pack_into('<H', variant, offset+24, 8224)
                (ROOT/'samples/partial.xls').write_bytes(variant)
                break
        pos += 4 + size
    else:
        raise AssertionError('no unique real FORMULA found')
    manifest = {path.relative_to(ROOT).as_posix(): {'size': path.stat().st_size, 'sha256': sha256(path.read_bytes()).hexdigest()}
                for path in sorted((ROOT / 'samples').iterdir())}
    (ROOT / 'fixture-manifest.json').write_text(json.dumps({'version': 1, 'origin': 'P0-O originals plus F3 variants', 'files': manifest}, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
