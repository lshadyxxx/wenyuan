"""Bounded public upload wrappers, using real isolated probe processes."""
from io import BytesIO
from pathlib import Path
import pytest
from app.core.errors import ApiError
from app.processing.formats.probes import extended_office as probes
from app.processing.formats.probes._checks import ProbeRejected

ROOT = Path(__file__).resolve().parents[5]/'test-data/chat-upload35'
EXTENSIONS = ['doc','xls','ppt','docm','xlsm','pptm','odt','ods','odp','rtf']
LIMITS = {'max_archive_entries': 2000, 'max_expanded_bytes': 268435456}


@pytest.mark.parametrize('extension', EXTENSIONS)
def test_real_file_public_probe_wrapper(extension, monkeypatch):
    # Shared validation strips PYTHONPATH from child env. Keep actual subprocess
    # execution but select the ticket-local interpreter with vetted xlrd installed.
    from app.processing.formats.probes import _validation
    isolated = ROOT/'F3/.venv/Scripts/python.exe'
    if isolated.is_file():
        monkeypatch.setattr(_validation.sys, 'executable', str(isolated))
    path = ROOT/'F3/samples'/('minimal.'+extension)
    stream = BytesIO(path.read_bytes())
    stream.seek(3)
    result = getattr(probes,'validate_'+extension)(stream,path.name,104857600,10)
    assert result.format==extension
    assert result.size==len(stream.getvalue())
    assert len(result.sha256)==64
    assert stream.tell()==0


@pytest.mark.parametrize('extension', EXTENSIONS)
@pytest.mark.parametrize('prefix', ['spoof','truncated'])
def test_reject_spoof_and_truncation(extension,prefix):
    path=ROOT/'P0-O/negative'/(prefix+'.'+extension)
    with pytest.raises(ProbeRejected):
        probes.inspect(path,LIMITS,extension)


@pytest.mark.parametrize('name',['upstream-encrypted.doc','upstream-encrypted.xls',
                                 'upstream-encrypted.ppt','upstream-encrypted.docm','encrypted.odt'])
def test_encrypted_rejected_before_handlers(name):
    with pytest.raises(ProbeRejected) as error:
        probes.inspect(ROOT/'P0-O/negative'/name,LIMITS,name.rsplit('.',1)[-1])
    assert error.value.code=='encrypted_file'


@pytest.mark.parametrize('extension',EXTENSIONS)
def test_public_probe_max_bytes_and_empty(extension):
    validator=getattr(probes,'validate_'+extension)
    with pytest.raises(ApiError):
        validator(BytesIO(b''),'empty.'+extension,1000,5)
    with pytest.raises(ApiError):
        validator(BytesIO(b'x'*33),'big.'+extension,32,5)


@pytest.mark.parametrize('extension',['docm','xlsm','pptm','odt','ods','odp'])
def test_archive_entry_and_expand_budget(extension):
    path=ROOT/'F3/samples'/('minimal.'+extension)
    with pytest.raises(ProbeRejected) as error:
        probes.inspect(path,{'max_archive_entries':1,'max_expanded_bytes':268435456},extension)
    assert error.value.code=='archive_limits_exceeded'


@pytest.mark.parametrize('data',[b'{\\rtf1 broken',b'{\\rtf1 \\bin100 xx}',
                                bytes([123,92])+b"rtf1 "+bytes([92,39])+b"zz}",b'{\\rtf1 ok}trailing',
                                b'{\\rtf1 '+b'{'*600+b'}'*601])
def test_rtf_structural_negative(data,tmp_path):
    path=tmp_path/'bad.rtf'; path.write_bytes(data)
    with pytest.raises(ProbeRejected):
        probes.inspect(path,LIMITS,'rtf')


def test_probe_child_timeout_is_reported(monkeypatch):
    import subprocess
    from app.processing.formats.probes import _validation
    def expired(*a,**kw):
        raise subprocess.TimeoutExpired('probe',.01)
    monkeypatch.setattr(_validation.subprocess,'run',expired)
    with pytest.raises(ApiError) as error:
        probes.validate_rtf(BytesIO(b'{\\rtf1 ok}'),'test.rtf',100,.01)
    assert error.value.code=='file_validation_timeout'

@pytest.mark.parametrize('variant', ['traversal', 'absolute', 'backslash', 'duplicate', 'symlink', 'ratio', 'dtd', 'utf16-dtd', 'external-structure'])
def test_malicious_zip_structures(variant, tmp_path):
    from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
    import warnings
    path = ROOT/'F3/samples/minimal.xlsm'
    with ZipFile(BytesIO(path.read_bytes())) as z:
        files = {n:z.read(n) for n in z.namelist()}
    if variant == 'dtd':
        files['evil.xml'] = b'<!DOCTYPE a [<!ENTITY b "expanded">]><a>&b;</a>'
    elif variant == 'utf16-dtd':
        files['evil.xml'] = '<!DOCTYPE a [<!ENTITY b "expanded">]><a>&b;</a>'.encode('utf-16')
    elif variant == 'external-structure':
        files['_rels/.rels'] = files['_rels/.rels'].replace(b'Target="xl/workbook.xml"', b'TargetMode="External" Target="https://example.invalid/workbook.xml"')
    elif variant == 'ratio':
        files['bomb.txt'] = b'x'*2000000
    stream = BytesIO()
    with ZipFile(stream,'w',ZIP_DEFLATED) as z:
        for name,data in files.items():
            z.writestr(name,data)
        if variant in {'traversal','absolute','backslash'}:
            z.writestr({'traversal':'../escape','absolute':'/escape','backslash':'folder/escape'}[variant],b'bad')
        elif variant == 'duplicate':
            with warnings.catch_warnings():
                warnings.simplefilter('ignore',UserWarning)
                z.writestr('xl/workbook.xml',files['xl/workbook.xml'])
        elif variant == 'symlink':
            info=ZipInfo('unsafe-link');info.create_system=3;info.external_attr=0o120777<<16
            z.writestr(info,b'/etc/passwd')
    wire = stream.getvalue()
    if variant == 'backslash':
        # ZipInfo normalizes Windows path separators; mutate both ZIP name
        # headers afterward to test hostile bytes instead of its sanitized name.
        wire = wire.replace(b'folder/escape', b'folder' + bytes([92]) + b'escape')
    candidate=tmp_path/'malicious.xlsm';candidate.write_bytes(wire)
    with pytest.raises(ProbeRejected):
        probes.inspect(candidate,LIMITS,'xlsm')


def test_type_spoof_across_valid_office_families():
    for actual, claimed in [('odt','ods'),('docm','pptm'),('xls','doc'),('doc','ppt')]:
        with pytest.raises(ProbeRejected):
            probes.inspect(ROOT/'F3/samples'/('minimal.'+actual),LIMITS,claimed)


def test_malformed_cfb_header_budget(tmp_path):
    import struct
    data=bytearray((ROOT/'F3/samples/minimal.xls').read_bytes())
    struct.pack_into('<I',data,44,0xffffffff)
    candidate=tmp_path/'bad.xls';candidate.write_bytes(data)
    with pytest.raises(ProbeRejected):
        probes.inspect(candidate,LIMITS,'xls')
