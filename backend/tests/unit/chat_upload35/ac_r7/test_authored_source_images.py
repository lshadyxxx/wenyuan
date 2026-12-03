"""AC-R7 portable source-byte proofs; generated fixtures are not live acceptance."""
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import sys
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'))
from common import canonical_bytes, digest, InvalidEvidence
from checker import validate_locations
from normalization_proof import project_normalized, validate_authored_source_images
from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.batch_resources import bind_batch_resources
from app.processing.engines.builtin.archives import parse
from app.processing.engines.lightweight.handlers import parse_markdown
from app.processing.normalization.output import SourceUnit
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source import align


@pytest.fixture(autouse=True)
def offline():
    with patch('socket.socket.connect', side_effect=AssertionError('offline only')), patch(
            'socket.create_connection', side_effect=AssertionError('offline only')):
        yield


def fixture(fmt='mhtml', *, same_alt=False, inline=False):
    settings = Settings(_env_file=None)
    image = BytesIO()
    Image.new('RGB', (160, 90), 'white').save(image, format='PNG')
    image = image.getvalue()
    if fmt in ('md', 'markdown'):
        data = ('# Inspection'+chr(10)*2+'Before'+chr(10)*2+
                '![设备巡检记录与区域示意](../images/missing.png)'+chr(10)*2+'After').encode()
        output = parse_markdown(ParserInput(data, 'source.'+fmt, 'markdown', None), settings)
        output = bind_batch_resources(output, [], lambda _: pytest.fail('resource bytes must remain unavailable'), settings)
    else:
        second = 'Route map' if same_alt else 'Same route'
        body = ('<html><body><h1>Inspection</h1><p>Before</p>'+
                ('<p>Start ' if inline else '<p>')+'<img src="map.png" alt="Route map">'+
                (' End</p>' if inline else '</p>')+
                '<p><img src="map.png" alt="'+second+'"></p></body></html>')
        if fmt == 'mhtml':
            from email.mime.multipart import MIMEMultipart
            from email.mime.text import MIMEText
            from email.mime.image import MIMEImage
            message = MIMEMultipart('related', boundary='ac-r7-fixed-boundary', start='<main@ac-r7>')
            page = MIMEText(body, 'html', 'utf-8')
            page['Content-ID'] = '<main@ac-r7>'
            page['Content-Location'] = 'https://archive.invalid/index.html'
            picture = MIMEImage(image, 'png')
            picture['Content-Location'] = 'https://archive.invalid/map.png'
            message.attach(page)
            message.attach(picture)
            data = message.as_bytes()
        else:
            files = {'mimetype': b'application/epub+zip',
                'META-INF/container.xml': b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                'book.opf': b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest><item id="chapter" href="chapter.html" media-type="text/html"/><item id="picture" href="map.png" media-type="image/png"/></manifest><spine><itemref idref="chapter"/></spine></package>',
                'chapter.html': body.encode(), 'map.png': image}
            stream = BytesIO()
            with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            data = stream.getvalue()
        output = parse(ParserInput(data, 'source.'+fmt, fmt, None), settings)
    normalized = process_result(output, None, settings, lambda name: '/offline/'+name)
    resources = deepcopy(normalized['resources'])
    for resource in resources:
        if resource['state'] == 'stored':
            resource['sha256'] = digest(output.resources[resource['name']])
    source = dict(format='markdown' if fmt in ('md', 'markdown') else fmt, filename='source.'+fmt,
        source_hash=digest(data), units=[u.model_dump(mode='json', exclude_none=True) for u in output.units],
        segments=[v.model_dump(mode='json', exclude_none=True) for v in output.segments],
        diagnostics=[v.model_dump(mode='json', exclude_none=True) for v in output.diagnostics],
        resources=resources, manifest=__import__('json').loads(output.artifacts['source-manifest.json']) if fmt in ('epub','mhtml') else None)
    bundle = dict(text=normalized['markdown'], content_hash=digest(normalized['markdown'].encode()), locations=normalized['locations'])
    source['normalization_evidence'] = bundle
    ref = dict(actual_text=bundle['text'], span_start=0, span_end=len(bundle['text']),
        text_offset_basis='normalized_full_text', location_status='located', precise_location=False)
    case = dict(source=source, source_references=[ref], original=dict(sha256=digest(data), body_base64=base64.b64encode(data).decode()),
        resources=[dict(name=n, sha256=digest(v), body_base64=base64.b64encode(v).decode()) for n,v in output.files.items()])
    reproject(case)
    return case


def reproject(case):
    source = case['source']
    bundle = source['normalization_evidence']
    bundle['content_hash'] = digest(bundle['text'].encode())
    bundle['locations'] = align(bundle['text'], [SourceUnit.model_validate(u).alignment_unit() for u in source['units']])
    for ref in case['source_references']:
        ref['actual_text'] = bundle['text'][ref['span_start']:ref['span_end']]
        ref['source_locations'] = project_normalized(ref, source, bundle)


def validate(case):
    for ref in case['source_references']:
        validate_locations(ref, case['source'], dict(locator_kinds=['line'] if case['source']['format']=='markdown' else ['block'],
            manifest_required=case['source']['format']!='markdown'))
    validate_authored_source_images(case)


def authored(case):
    return [v for v in case['source_references'][0]['source_locations'] if v.get('normalization_proof', {}).get('authored_alt')]


@pytest.mark.parametrize('fmt', ['md','markdown','epub','mhtml'])
def test_exact_authored_source_is_text_and_full_original_is_rebuilt(fmt):
    case = fixture(fmt)
    before = deepcopy(case)
    validate(case)
    assert case == before
    for mapping in authored(case):
        proof = mapping['normalization_proof']
        assert 'normalization_syntax' not in mapping
        assert mapping['precise_location'] is False
        assert proof['original_sha256'] == case['original']['sha256']
        assert proof['full_text_sha256'] == case['source']['normalization_evidence']['content_hash']
        assert proof['source_units_sha256'] == digest(canonical_bytes(case['source']['units']))
    if fmt in ('md','markdown'):
        proof = authored(case)[0]['normalization_proof']
        assert proof['resource_state'] == 'missing'
        assert proof['original_line_number'] == 5
        assert proof['original_reference'] == '../images/missing.png'
        assert case['source']['resources'][0]['name'] is None
    else:
        proofs = [v['normalization_proof'] for v in authored(case)]
        assert [p['descriptor_index'] for p in proofs] == [0,1]
        assert [p['authored_alt'] for p in proofs] == ['Route map','Same route']
        assert len({p['descriptor_sha256'] for p in proofs}) == 2
        assert len({p['resource_sha256'] for p in proofs}) == 1
        assert [p['locator']['block_index'] for p in proofs] == [2,3]


@pytest.mark.parametrize('fmt', ['epub','mhtml'])
def test_inline_alt_surroundings_are_bound_to_entire_original_block(fmt):
    validate(fixture(fmt, inline=True))


@pytest.mark.parametrize('fmt', ['md','markdown','epub','mhtml'])
def test_invented_alt_and_recomputed_hashes_do_not_become_syntax(fmt):
    case = fixture(fmt)
    old = authored(case)[0]['normalization_proof']['authored_alt']
    new = '伪造状态确认' if fmt in ('md','markdown') else 'False map'
    delta = len(new)-len(old)
    source = case['source']
    for unit in source['units']:
        unit['text'] = unit['text'].replace(old,new)
    source['normalization_evidence']['text'] = source['normalization_evidence']['text'].replace(old,new)
    for resource in source['resources']:
        if resource['start'] > source['resources'][0]['start']:
            resource['start'] += delta
        resource['end'] += delta
    for ref in case['source_references']:
        ref['span_end'] += delta
    # Descriptor source bindings are regenerated too; original bytes still win.
    b = source['normalization_evidence']
    b['locations'] = align(b['text'], [SourceUnit.model_validate(u).alignment_unit() for u in source['units']])
    for resource in source['resources']:
        resource['source_locations'] = [v for v in b['locations'] if v['start'] <= resource['start'] < v['end']]
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


@pytest.mark.parametrize('fmt', ['md','epub','mhtml'])
@pytest.mark.parametrize('field', ['original_hash','original_bytes','unit_text','locator','source_id','full_text','segment','resource_hash','descriptor_range','descriptor_binding'])
def test_original_evidence_mutations_reject_even_after_reprojection(fmt, field):
    case = fixture(fmt)
    source = case['source']
    image = authored(case)[0]['normalization_proof']
    unit = source['units'][image['unit_index']]
    resource = source['resources'][0]
    if field == 'original_hash':
        case['original']['sha256'] = '0'*64
    elif field == 'original_bytes':
        case['original']['body_base64'] = base64.b64encode(b'forged original').decode()
    elif field == 'unit_text':
        source['units'][0]['text'] += '!'  # same normalized key must not hide byte changes
    elif field == 'locator':
        unit['locator']['line_start' if fmt=='md' else 'block_index'] = 99
    elif field == 'source_id':
        unit['source_id'] = 'other-member.html'
    elif field == 'full_text':
        source['normalization_evidence']['text'] = source['normalization_evidence']['text'].replace('Before','BEFORE')
    elif field == 'segment':
        source['segments'][0]['status'] = 'empty'
    elif field == 'resource_hash':
        resource['sha256'] = '0'*64
    elif field == 'descriptor_range':
        resource['start'] += 1
    elif field == 'descriptor_binding':
        resource['source_locations'] = deepcopy(source['normalization_evidence']['locations'][:1])
    with pytest.raises((InvalidEvidence, ValueError)):
        reproject(case)
        validate(case)


@pytest.mark.parametrize('field', ['authored_alt','descriptor_index','descriptor_sha256','unit_index','unit_start','unit_end','locator','source_unit_sha256','source_units_sha256','original_sha256','full_start','full_end','full_text_sha256','resource_sha256','manifest_target','image_target'])
def test_mapping_proof_mutations_cannot_reuse_another_occurrence(field):
    case = fixture()
    target = authored(case)[1]['normalization_proof']
    other = authored(case)[0]['normalization_proof']
    value = other.get(field)
    if target.get(field) == value:
        value = 'forged' if isinstance(value,str) else 999
    target[field] = deepcopy(value)
    with pytest.raises(InvalidEvidence):
        validate(case)


@pytest.mark.parametrize('mutation', ['reuse','duplicate','swap','source_binding','resource_handle'])
def test_shared_handle_descriptors_require_exact_original_positions(mutation):
    case = fixture()
    resources = case['source']['resources']
    if mutation == 'reuse':
        resources[1].update(start=resources[0]['start'],end=resources[0]['end'])
    elif mutation == 'duplicate':
        resources.append(deepcopy(resources[0]))
    elif mutation == 'swap':
        resources.reverse()
    elif mutation == 'source_binding':
        resources[1]['source_locations'] = deepcopy(resources[0]['source_locations'])
    else:
        resources[1]['reference'] = 'resource://invented'
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


@pytest.mark.parametrize('mutation', ['member_name','member_hash','block_member','image_member','derived_hash','artifact_bytes','artifact_hash','artifact_duplicate','artifact_absent'])
@pytest.mark.parametrize('fmt', ['epub','mhtml'])
def test_archive_manifest_and_exact_member_bytes_cannot_be_forged(fmt, mutation):
    case = fixture(fmt)
    manifest = case['source']['manifest']
    entry = next(e for e in manifest['entries'] if e['locator'].get('block_index') == 2)
    image = next(e for e in manifest['entries'] if e['locator']['kind'] == 'image')
    if mutation == 'member_name':
        entry['target']['member']['filename'] = 'forged.html'
    elif mutation == 'member_hash':
        entry['target']['member']['sha256'] = '0'*64
    elif mutation == 'block_member':
        case['source']['units'][2]['source_id'] = 'forged.html'
        entry['target']['member']['filename'] = 'forged.html'
    elif mutation == 'image_member':
        image['target']['member']['filename'] = 'other.png'
    elif mutation == 'derived_hash':
        manifest['derived'][-1]['sha256'] = '0'*64
    else:
        name = entry['target']['member']['filename']
        artifact = next(r for r in case['resources'] if r['name'] == name)
        if mutation == 'artifact_bytes':
            artifact['body_base64'] = base64.b64encode(b'forged').decode()
            artifact['sha256'] = digest(b'forged')
        elif mutation == 'artifact_hash':
            artifact['sha256'] = '0'*64
        elif mutation == 'artifact_duplicate':
            case['resources'].append(deepcopy(artifact))
        else:
            case['resources'].remove(artifact)
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


def test_excerpt_still_checks_unadopted_full_text():
    case = fixture('mhtml')
    ref = case['source_references'][0]
    ref['span_start'],ref['span_end'] = 0,10
    ref['location_status'] = 'partial'
    reproject(case)
    validate(case)
    case['source']['normalization_evidence']['text'] = case['source']['normalization_evidence']['text'].replace('Same route','False path')
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


def test_missing_markdown_image_never_claims_stored_state_or_pixels():
    for field, value in [('state','stored'),('url','/invented'),('name','image.png'),('sha256','0'*64)]:
        case = fixture('md')
        case['source']['resources'][0][field] = value
        with pytest.raises(InvalidEvidence):
            reproject(case)
            validate(case)


def test_alt_on_another_format_does_not_gain_authored_archive_proof():
    case = fixture('epub')
    case['source']['format'] = 'xmind'
    with pytest.raises(InvalidEvidence):
        reproject(case)


@pytest.mark.parametrize('fmt', ['md','epub','mhtml'])
def test_changed_original_bytes_with_recomputed_source_hash_still_reject_retained_units(fmt):
    case = fixture(fmt)
    original = base64.b64decode(case['original']['body_base64'])
    if fmt == 'md':
        original = original.replace('设备巡检记录与区域示意'.encode(), '伪造状态确认'.encode())
    elif fmt == 'epub':
        stream = BytesIO()
        with ZipFile(BytesIO(original)) as archive, ZipFile(stream, 'w', ZIP_DEFLATED) as replacement:
            for name in archive.namelist():
                replacement.writestr(name, archive.read(name).replace(b'Route map',b'False map') if name=='chapter.html' else archive.read(name))
        original = stream.getvalue()
    else:
        # The retained MIME HTML part is base64 encoded.
        from email import policy
        from email.parser import BytesParser
        from email.encoders import encode_base64
        message = BytesParser(policy=policy.default).parsebytes(original)
        part = next(p for p in message.walk() if p.get_content_type()=='text/html')
        content = part.get_payload(decode=True).replace(b'Route map',b'False map')
        del part['Content-Transfer-Encoding']
        part.set_payload(content)
        encode_base64(part)
        original = message.as_bytes()
    case['original'].update(sha256=digest(original),body_base64=base64.b64encode(original).decode())
    case['source']['source_hash'] = digest(original)
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


@pytest.mark.parametrize('fmt', ['epub','mhtml'])
def test_forged_surrounding_block_text_cannot_reuse_original_alt(fmt):
    case = fixture(fmt, inline=True)
    source = case['source']
    unit = next(u for u in source['units'] if 'Start Route map' in u['text'])
    unit['text'] = unit['text'].replace('Start','False')
    source['normalization_evidence']['text'] = source['normalization_evidence']['text'].replace('Start','False')
    reproject(case)
    with pytest.raises(InvalidEvidence, match='units differ'):
        validate(case)


@pytest.mark.parametrize('fmt', ['epub','mhtml'])
def test_same_alt_in_two_original_blocks_stays_ambiguous_without_location_evidence(fmt):
    # align intentionally omits indistinguishable repeated block text. No rule
    # may choose a first block merely because a handle or alt matches.
    with pytest.raises(InvalidEvidence):
        fixture(fmt,same_alt=True)


@pytest.mark.parametrize('field', ['original_line_number','original_line_sha256','original_reference','resource_state'])
def test_markdown_original_line_proof_mutation_rejected(field):
    case = fixture('md')
    proof = authored(case)[0]['normalization_proof']
    proof[field] = 99 if field=='original_line_number' else 'forged'
    with pytest.raises(InvalidEvidence):
        validate(case)


@pytest.mark.parametrize('fmt', ['md','epub','mhtml'])
def test_deleting_descriptor_and_image_shell_cannot_downgrade_to_plain_unverified_alt(fmt):
    case = fixture(fmt)
    source = case['source']
    bundle = source['normalization_evidence']
    descriptor = source['resources'][0]
    before = bundle['text'][:descriptor['start']]
    after = bundle['text'][descriptor['end']:]
    alt = authored(case)[0]['normalization_proof']['authored_alt']
    delta = len(alt)-(descriptor['end']-descriptor['start'])
    source['resources'].pop(0)
    for other in source['resources']:
        other['start'] += delta
        other['end'] += delta
    bundle['text'] = before+alt+after
    for ref in case['source_references']:
        ref['span_end'] += delta
    bundle['locations'] = align(bundle['text'], [SourceUnit.model_validate(u).alignment_unit() for u in source['units']])
    for other in source['resources']:
        other['source_locations'] = [v for v in bundle['locations'] if v['start'] <= other['start'] < v['end']]
    with pytest.raises(InvalidEvidence):
        reproject(case)
        validate(case)


def test_strict_checker_requires_original_source_byte_gate():
    from checker import check_case
    from common import ContractBlocked
    from synthetic import sample_case
    case, spec = sample_case()
    assert check_case(case,spec)['checker_passed']
    with patch('normalization_proof.validate_authored_source_images', side_effect=ContractBlocked('required original-byte gate')) as gate:
        result = check_case(case,spec)
    gate.assert_called_once_with(case)
    assert not result['checker_passed']
    assert result['errors'] == ['required original-byte gate']
