"""Source-authored acceptance facts; never learn expectations from parser outputs."""
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
EXACT35 = frozenset('pdf doc docx xls xlsx ppt pptx epub mhtml xmind txt md markdown csv json xml html htm yaml yml log jpg jpeg png gif bmp tiff webp docm pptm xlsm odt ods odp rtf'.split())
AUDIO6 = ('mp3', 'wav', 'm4a', 'flac', 'ogg', 'aac')

def digest(data):
    return sha256(data).hexdigest()

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def build_matrix():
    original = {x['format']: x for x in reversed(read_json(ROOT / 'test-data/expected/fixtures-manifest.json')['files'])}
    cases = []
    def add(ext, path, tokens, kinds, provenance, expected_hash=None, **extra):
        source = ROOT / path
        cases.append(dict(id='positive-' + ext, extension=ext,
            format={'md':'markdown','yml':'yaml','jpeg':'jpg','htm':'html'}.get(ext,ext),
            path=path, upload_filename='F6-source.' + ext,
            sha256=expected_hash or (digest(source.read_bytes()) if source.exists() else None),
            required_text=tokens, forbidden_text=[], locator_kinds=kinds, expectation_source=provenance, **extra))
    for ext in ('pdf','docx','xlsx','pptx','txt','md','markdown','csv','json','html','htm','png','jpg','jpeg'):
        f = original[{'markdown':'md','htm':'html','jpeg':'jpg'}.get(ext,ext)]
        if ext == 'pdf':
            tokens,kinds = ['A001','26,296','IN-2026-001','IN-2026-044'],['page']
        elif ext in ('png','jpg','jpeg'):
            tokens,kinds = ['EQ-003','23.6','0.50','GW-01'],['image']
        else:
            tokens = ['MAT-001','MAT-005'] if ext in ('csv','xlsx') else ['MAT-001','2514'] if ext == 'json' else ['2514','0.50']
            kinds = ['sheet_row'] if ext in ('xlsx','csv') else ['slide'] if ext == 'pptx' else ['block'] if ext in ('docx','html','htm') else ['json_path'] if ext == 'json' else ['line']
        add(ext,'test-data/'+f['path'],tokens,kinds,'test-data/expected/01-basic-formats.json; 01-table-parsing-text.json; fixture author README',f['sha256'],numeric_punctuation_insensitive=True)
    for case in cases:
        if case['extension']=='pdf':case['expected_pages']=[1,2,3,4,5]
        if case['extension']=='xlsx':case['expected_sheets']=['物料明细','字段类型']
        if case['extension']=='pptx':case['expected_slides']=[1,2,3]
        if case['extension']=='csv':case['procurement_totals']=True
    structured = read_json(ROOT/'test-data/chat-upload35/F1/manifest.json')
    for ext in ('xml','yaml','yml','log'):
        f=next(x for x in structured['samples'] if x['file']=='equipment.'+ext)
        add(ext,'test-data/chat-upload35/F1/'+f['file'],f['expected'],['line'],'F1/manifest.json synthetic source facts; F1 approved literal physical-line source contract',f['sha256'])
    images = [
        ('gif','animated.gif','887ef1fa9a627dd3599e923eafb265dd857f30529bbf420404766f07afa5597f',['F2 GIF FIRST ONLY 1357']),
        ('bmp','text.bmp','abcdd00b80ebf5a22a17fe8172a6e47b860a187a3893c0958d52f73368c99b0f',['F2 BMP ORIGINAL 2468']),
        ('tiff','two-pages.tiff','c1c147a5da3258e6d1a837c710b5fe7ae73b891a70a723703953015867c22849',['F2 TIFF PAGE ONE 4101','F2 TIFF PAGE TWO 8202']),
        ('webp','text.webp','b3a446991adfe4afd394f1ea57ff3e8a4cb99edc0959be25c27252e36e0cd072',['F2 WEBP ORIGINAL 3690'])]
    for ext,name,h,tokens in images:
        add(ext,'test-data/chat-upload35/F2/'+name,tokens,['image'],'F2/generate.py source text and published F2/manifest.json',h,manifest_required=True,original_pages=[1,2] if ext=='tiff' else [],diagnostic_codes=['coverage_limited'] if ext=='gif' else [])
        if ext=='gif': cases[-1]['forbidden_text']=['9753','F2 GIF LATER EXCLUDED']
    office_files=read_json(ROOT/'test-data/chat-upload35/F3/fixture-manifest.json')['files']
    for ext in ('doc','xls','ppt','docm','xlsm','pptm','odt','ods','odp','rtf'):
        word=ext in ('doc','docm','odt','rtf'); sheet=ext in ('xls','xlsm','ods')
        add(ext,'test-data/chat-upload35/F3/samples/minimal.'+ext,
            ['P0O-DOC-TEXT','P0O-TABLE','00123'] if word else ['P0O-XLS-TEXT','P0O-HIDDEN-ROW','P0O-HIDDEN-COL','P0O-HIDDEN-SHEET'] if sheet else ['P0O-PPT-TEXT','P0O-HIDDEN-SLIDE','P0O-SPEAKER-NOTES-1'],
            ['block'] if word else ['sheet_row'] if sheet else ['slide'],
            'P0-O generate_libreoffice.py authoring; F3 byte-identical copies and source manifest',office_files['samples/minimal.'+ext]['sha256'],manifest_required=True,derived_precision_required=True,no_original_pdf_page_claim=True,diagnostic_codes=['hidden_region'] if sheet or not word else [],hidden_regions_required=sheet,speaker_notes_required=not word and not sheet)
    archives=read_json(ROOT/'test-data/chat-upload35/F4/manifest.json')
    for ext,name,kinds in [('epub','ordered-chapters.epub',['block']),('mhtml','mime-inline.mhtml',['block']),('xmind','modern-two-sheets.xmind',['json_path'])]:
        f=next(x for x in archives['samples'] if x['file']==name)
        add(ext,'test-data/chat-upload35/F4/'+name,f['expected'],kinds,'F4/generate_samples.py and source-authored manifest; NOT expected-output.json',f['sha256'],manifest_required=True,archive_member_hashes=f['decoded_members'])
    assert len(cases)==35 and {x['extension'] for x in cases}==EXACT35
    supplements=[]
    for f in structured['samples']:
        if f['file'].startswith('legacy.'):
            ext=f['file'].rsplit('.',1)[-1]
            supplements.append(dict(id='F1-legacy-'+ext,extension=ext,format={'yml':'yaml'}.get(ext,ext),
                path='test-data/chat-upload35/F1/'+f['file'],upload_filename=f['file'],sha256=f['sha256'],
                required_text=f['expected'],forbidden_text=[],locator_kinds=['line'],
                diagnostic_codes=['encoding_selected'],expectation_source='F1 source-authored manifest and declared GB18030 encoding'))
    for name,kinds in [('legacy-hierarchy.xmind',['block']),('unsafe-html.mhtml',['block'])]:
        f=next(x for x in archives['samples'] if x['file']==name);ext=f['format']
        supplements.append(dict(id='F4-'+name,extension=ext,format=ext,path='test-data/chat-upload35/F4/'+name,
            upload_filename=name,sha256=f['sha256'],required_text=f['expected'],forbidden_text=[],locator_kinds=kinds,
            manifest_required=True,archive_member_hashes=f['decoded_members'],
            diagnostic_codes=['safety_content_omitted'] if name.startswith('unsafe-') else [],
            expectation_source='F4 source-author manifest; XML XMind hierarchy and inert unsafe HTML'))
    def office_supplement(name,tokens,**extra):
        ext=name.rsplit('.',1)[-1];primary=next(c for c in cases if c['extension']==ext)
        value={**primary,**extra,'id':'F3-'+name,'path':'test-data/chat-upload35/F3/samples/'+name,
            'upload_filename':name,'sha256':office_files['samples/'+name]['sha256'],'required_text':tokens,
            'expectation_source':'F3 generate_samples.py and P0-O build_variants.py/extract_xls.py source-author variants'}
        supplements.append(value)
    sheet_tokens=['P0O-XLS-TEXT','P0O-HIDDEN-ROW','P0O-HIDDEN-COL','P0O-HIDDEN-SHEET']
    for ext in ('xls','xlsm','ods'):
        office_supplement('stale-cache.'+ext,sheet_tokens+['999'],formula_cache_value='999')
        name=('empty-cache.' if ext=='xls' else 'missing-cache.')+ext
        office_supplement(name,sheet_tokens,diagnostic_codes=['hidden_region','formula_cache_missing'],formula_cache_missing=True)
    for ext in ('docm','pptm'):
        primary=next(c for c in cases if c['extension']==ext)
        office_supplement('opaque-vba.'+ext,primary['required_text'],diagnostic_codes=primary['diagnostic_codes']+['safety_content_omitted'],vba_omitted=True)
    office_supplement('active-external.xlsm',sheet_tokens,diagnostic_codes=['hidden_region','safety_content_omitted'],vba_omitted=True)
    negatives=[dict(id='audio-'+ext,extension=ext,upload_filename='F6-deferred.'+ext,payload_hex=(b'RIFF'+bytes(4)+b'WAVEfmt '+bytes(32)).hex(),expected_http=[422],expected_codes=['unsupported_format'],expectation_source='approved Q24 audio deferment') for ext in AUDIO6]
    for group,manifest in [('F1',structured),('F4',archives)]:
        for f in manifest['samples']:
            if f.get('reject'):
                case=dict(id=group+'-'+f['file'],extension=f['file'].rsplit('.',1)[-1],path='test-data/chat-upload35/'+group+'/'+f['file'],sha256=f['sha256'],upload_filename=f['file'],expected_http=[422],expectation_source=group+' source-authored rejection manifest')
                if isinstance(f['reject'],str):case['expected_codes']=[f['reject']]
                negatives.append(case)
    p0_files={f['path']:f for f in read_json(ROOT/'test-data/chat-upload35/P0-O/fixture-manifest.json')}
    for name in ['encrypted.odt']+[prefix+'.'+ext for prefix in ('spoof','truncated') for ext in ('doc','xls','ppt','docm','xlsm','pptm','odt','ods','odp','rtf')]:
        f=p0_files['negative/'+name]
        negatives.append(dict(id='F3-'+name,extension=name.rsplit('.',1)[-1],path='test-data/chat-upload35/P0-O/negative/'+name,
            sha256=f['sha256'],upload_filename=name,expected_http=[422],expectation_source='approved P0-O synthetic malformed/encrypted source fixture; no upstream-encrypted files'))
    for ext in sorted(EXACT35):
        negatives.append(dict(id='corrupt-'+ext,extension=ext,upload_filename='F6-corrupt.'+ext,payload_hex=(bytes(8)+b'F6 INVALID BINARY CONTAINER'+bytes(8)).hex(),expected_http=[422],expectation_source='independent synthetic invalid container with NUL bytes'))
    return dict(schema_version=1,synthetic=True,not_parser_output=True,exact_extensions=sorted(EXACT35),audio_extensions=list(AUDIO6),positives=cases,supplements=supplements,negatives=negatives)

def audit(matrix):
    problems=[]
    if len(matrix['positives'])!=35 or {x['extension'] for x in matrix['positives']}!=EXACT35:problems.append('matrix must contain exactly approved 35 extensions')
    for case in matrix['positives']+matrix.get('supplements',[])+matrix['negatives']:
        if 'path' not in case:continue
        path=ROOT/case['path']
        if not path.is_file():problems.append(case['id']+': missing '+case['path'])
        elif not case.get('sha256') or digest(path.read_bytes())!=case['sha256']:problems.append(case['id']+': hash mismatch')
    return dict(executed_http=False,positives=len(matrix['positives']),supplements=len(matrix.get('supplements',[])),negatives=len(matrix['negatives']),problems=problems,fixture_only_passed=not problems)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--freeze',action='store_true');parser.add_argument('--output',type=Path);args=parser.parse_args()
    target=HERE/'expected.json'
    if args.freeze:
        with target.open('x',encoding='utf-8') as stream:json.dump(build_matrix(),stream,ensure_ascii=False,indent=2)
    result=audit(read_json(target))
    if args.output:args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(0 if result['fixture_only_passed'] else 2)
