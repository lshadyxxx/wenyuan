"""Audit frozen source-authored fixtures without importing parsing or HTTP code."""
from __future__ import annotations
import email
from email.policy import default
import zipfile
from common import EXACT35, F6, F6_HASH, HERE, canonical_bytes, digest, pinned_path, read_json, require

def audit(manifest=None):
    manifest = manifest or read_json(HERE/'questions.json')
    problems, checked = [], []
    def check(name, fn):
        try:
            fn()
        except (ValueError, OSError, KeyError, zipfile.BadZipFile) as error:
            problems.append(name + ': ' + str(error))
    check('F6 immutable hash', lambda: require(digest(F6.read_bytes()) == F6_HASH == manifest['f6_expected_sha256'], 'F6 hash changed'))
    baseline = read_json(F6)
    cases = manifest['cases']
    check('exact extensions', lambda: require(len(cases) == 35 and {x['extension'] for x in cases} == EXACT35 and set(manifest['exact_extensions']) == EXACT35, 'all 35 extensions must appear separately, aliases cannot merge'))
    originals = {x['id']: x for x in baseline['positives']}
    for case in cases:
        def inspect_case(case=case):
            require(case['source_expectation'] == originals[case['fixture_id']], 'F6 independent facts/precision/coverage changed')
            require(case['extension'] == case['source_expectation']['extension'], 'extension alias collapsed')
            require(case['source_expectation']['upload_filename'].endswith('.'+case['extension']), 'upload extension mismatch')
            require(case['parser'] == 'default' and case['input_kind'] == 'parsed_text', 'wrong route or model input')
            require(case['answer_required_text'] == case['source_expectation']['required_text'] and case['answer_forbidden_text'] == case['source_expectation']['forbidden_text'], 'independent facts changed')
            require(case['question'] and case['minimum_real_main_model_calls'] >= 1, 'missing question/model requirement')
            if case['extension'] in ('docx','pptx'):
                require('mineru_cloud' in case['disabled_overrides'], 'closed MinerU route must stay closed')
        check(case['id'], inspect_case)
    inline = {x['id']:x for x in read_json(HERE/'inline-fixtures.json')}
    for group in ('positives','supplements','negatives'):
        for fixture in baseline[group]:
            def inspect_fixture(fixture=fixture, group=group):
                if 'path' in fixture:
                    data = pinned_path(fixture['path']).read_bytes()
                    require(digest(data) == fixture['sha256'], 'fixture bytes hash mismatch')
                    path = pinned_path(fixture['path'])
                    expected_members = fixture.get('archive_member_hashes', {})
                    if expected_members and zipfile.is_zipfile(path):
                        with zipfile.ZipFile(path) as archive:
                            require(len(archive.namelist()) == len(set(archive.namelist())), 'duplicate archive members')
                            for member, expected_hash in expected_members.items():
                                require(digest(archive.read(member)) == expected_hash, 'archive member hash mismatch: '+member)
                    elif expected_members and path.suffix == '.mhtml':
                        message = email.message_from_bytes(data, policy=default)
                        members = {}
                        index = 0
                        for part in message.walk():
                            if part.is_multipart():
                                continue
                            index += 1
                            ext = {'image/png':'png','text/html':'html'}.get(part.get_content_type())
                            if ext:
                                members['mime/part-'+str(index).zfill(4)+'.'+ext] = digest(part.get_payload(decode=True))
                        require(all(members.get(k)==v for k,v in expected_members.items()), 'decoded MIME member hash mismatch')
                else:
                    data = bytes.fromhex(fixture['payload_hex'])
                    require(digest(data) == inline[fixture['id']]['sha256'] and len(data) == inline[fixture['id']]['size_bytes'], 'inline bytes hash mismatch')
                checked.append(dict(id=fixture['id'],group=group,sha256=digest(data),size_bytes=len(data)))
            check(fixture['id'], inspect_fixture)
    modes = read_json(HERE/'modes.json')
    for fixture in modes['fixtures']:
        check(fixture['id'], lambda f=fixture: require(digest((HERE/f['path']).read_bytes()) == f['sha256'], 'mode fixture hash mismatch'))
    return dict(schema_version=1,created_at=__import__('common').utc_now(),executed_http=False,actual_calls=dict(http=0,main_model=0,ocr=0,mineru=0),
                scope='offline fixture/checker preparation only; no live acceptance result',f6_expected_sha256=digest(F6.read_bytes()),questions_sha256=digest((HERE/'questions.json').read_bytes()),
                script_hashes={p.name:digest(p.read_bytes()) for p in sorted(HERE.glob('*.py'))},modes_sha256=digest((HERE/'modes.json').read_bytes()),extensions=len(cases),fixtures_checked=len(checked),fixtures=checked,problems=problems,offline_audit_passed=not problems,live_passed=0)
