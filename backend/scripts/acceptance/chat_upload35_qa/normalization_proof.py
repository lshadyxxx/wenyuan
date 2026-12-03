"""Retained normalization proofs; no authored expectations or answer text as oracle."""
from copy import deepcopy
from base64 import urlsafe_b64encode
import hashlib
import re
from common import ContractBlocked, canonical_bytes, check_hash, digest, require, safe_resource


def canonical_locator(value):
    from app.processing.normalization.source import LOCATOR_ADAPTER
    if isinstance(value, dict) and 'kind' not in value and 'page' in value:
        value = dict(value, kind='page')
    return LOCATOR_ADAPTER.validate_python(value).model_dump(mode='json', exclude_none=True)


# Structural tags emitted by the retained HTML/MinerU table producers. No text,
# arbitrary attributes, script, comments or image captions are removed here.
TABLE_TAG = re.compile(r'</?(?:table|caption|tr|td|th)(?:\s+(?:rowspan|colspan)="[1-9][0-9]{0,3}")*\s*>', re.I)


def table_syntax(text, start, end):
    return [(m.start(), m.end(), 'html-table-tags/v1') for m in TABLE_TAG.finditer(text, start, end)]


def bound_authored_image(full, source, resource, descriptor_index):
    """Bind a particular use, not the first descriptor sharing an image handle.

    Original bytes are rebuilt separately by validate_authored_source_images.
    Missing Markdown resources prove authored text only, never image pixels.
    """
    markdown = source['format'] in ('markdown', 'md')
    if markdown and resource.get('state') != 'missing':
        return None
    if not markdown and resource.get('state') != 'stored':
        return None
    a, b = resource.get('start'), resource.get('end')
    require(type(a) is int and type(b) is int and 0 <= a < b <= len(full), 'authored image descriptor span invalid')
    require(sum(r.get('start') == a and r.get('end') == b for r in source['resources']) == 1,
            'authored image descriptor position ambiguous')
    token = re.fullmatch(r'!\[([^]]+)\]\(([^)]+)\)', full[a:b])
    if token is None:
        return None
    alt, target = token[1], token[2]
    bundle = source.get('normalization_evidence') or {}
    bindings = [v for v in bundle.get('locations', []) if v['start'] <= a < v['end']]
    require(bindings and resource.get('source_locations') == bindings, 'authored image descriptor source binding mismatch')
    matches = [(i, u) for i, u in enumerate(source['units'])
               if u['text'].count(alt) == 1 and any(
                   canonical_locator(u['locator']) == canonical_locator(v.get('locator', {}))
                   and u.get('source_id') == v.get('source_id') for v in bindings)]
    if len(matches) != 1:
        return None
    i, unit = matches[0]
    where = canonical_locator(unit['locator'])
    proof = dict(algorithm='bound-original-markdown-image/v1' if markdown else 'bound-resource-authored-archive-alt/v1',
                 authored_alt=alt, descriptor_index=descriptor_index, descriptor_sha256=digest(canonical_bytes(resource)),
                 unit_index=i, unit_start=unit['text'].index(alt), unit_end=unit['text'].index(alt)+len(alt),
                 locator=where, source_unit_sha256=digest(canonical_bytes(unit)), resource_state=resource['state'],
                 original_sha256=source['source_hash'], source_units_sha256=digest(canonical_bytes(source['units'])))
    if markdown:
        require(where['kind'] == 'line' and where['line_start'] == where['line_end'] and not unit.get('source_id'),
                'authored Markdown image requires original physical line')
        require(all(resource.get(k) is None for k in ('name', 'reference', 'url', 'sha256', 'media_type', 'width', 'height')),
                'missing Markdown image falsely claims stored resource')
        lines = full.split(chr(10))
        number = where['line_start']
        require(number <= len(lines) and full[a:b] in lines[number-1], 'authored Markdown image belongs to another line')
        proof.update(original_reference=target, original_line_number=number,
                     original_line_sha256=digest(lines[number-1].encode('utf-8')))
    else:
        require(where['kind'] == 'block', 'authored archive image requires original block')
        name = safe_resource(resource['name'])
        handle = 'resource://' + urlsafe_b64encode(hashlib.sha256(name.encode()).digest()[:16]).decode().rstrip('=')
        require(target == resource.get('reference') == handle and check_hash(resource.get('sha256')),
                'authored archive image handle/hash mismatch')
        manifest = source.get('manifest') or {}
        require(manifest.get('adapter') == dict(name='builtin-archives-'+source['format'], version='f4-v1'),
                'authored archive image adapter mismatch')
        blocks = [e for e in manifest.get('entries', []) if canonical_locator(e['locator']) == where]
        images = [e for e in manifest.get('entries', []) if e['locator'].get('kind') == 'image'
                  and e['locator'].get('resource') == name]
        derived = [d for d in manifest.get('derived', []) if d['filename'] == name and d['sha256'] == resource['sha256']]
        require(len(blocks) == len(images) == len(derived) == 1, 'authored archive image requires unique manifest targets')
        block_target, image_target = blocks[0]['target'], images[0]['target']
        require(block_target.get('kind') == image_target.get('kind') == 'archive_member'
                and unit.get('source_id') == block_target['member']['filename']
                and image_target['member']['sha256'] == resource['sha256'], 'authored archive image member identity mismatch')
        proof.update(resource_name=name, resource_sha256=resource['sha256'], source_id=unit['source_id'],
                     manifest_target=deepcopy(block_target), image_target=deepcopy(image_target))
    return a, b, proof


def bound_images(full, source):
    proven = []
    resources = source.get('resources', [])
    for descriptor_index, resource in enumerate(resources):
        if source.get('format') in ('markdown', 'md', 'epub', 'mhtml'):
            authored = bound_authored_image(full, source, resource, descriptor_index)
            if authored is not None:
                proven.append(authored)
                continue
        if resource.get('state') != 'stored':
            continue
        name = safe_resource(resource['name'])
        a,b = resource.get('start'),resource.get('end')
        require(type(a) is int and type(b) is int and 0 <= a < b <= len(full), 'resource syntax span invalid')
        handle = 'resource://' + urlsafe_b64encode(hashlib.sha256(name.encode()).digest()[:16]).decode().rstrip('=')
        require(resource.get('reference') == handle and check_hash(resource.get('sha256')), 'resource syntax handle/hash mismatch')
        require(sum(r.get('reference') == handle for r in resources) == 1, 'resource syntax descriptor ambiguous')
        token = re.fullmatch(r'!\[([^]]*)\]\((resource://[A-Za-z0-9_-]+)\)', full[a:b])
        if token is None or token[2] != handle:
            raise ContractBlocked('resource syntax differs from bound descriptor span')
        alt = token[1]
        alt_source = []
        if alt and source.get('format') in ('html', 'htm'):
            alt_source = [(i, u) for i, u in enumerate(source['units'])
                          if canonical_locator(u['locator'])['kind'] == 'block'
                          and u['text'].count(alt) == 1]
        if alt and len(alt_source) != 1:
            manifest = source.get('manifest') or {}
            matches = [e for e in manifest.get('entries', []) if e.get('locator', {}).get('kind') == 'image' and e['locator'].get('resource') == name]
            derived = [d for d in manifest.get('derived', []) if d.get('filename') == name and d.get('sha256') == resource['sha256']]
            # This literal is generated by builtin archives/xmind.py, not
            # recognized image text or a user-authored caption.
            if not (alt == 'Topic image' and manifest.get('adapter') == dict(name='builtin-archives-xmind', version='f4-v1')
                    and len(matches) == 1 and len(derived) == 1
                    and matches[0].get('target', {}).get('kind') == 'archive_member'
                    and matches[0]['target']['member']['sha256'] == resource['sha256']):
                continue
        proof = dict(algorithm='bound-resource-image/v1', resource_name=name,
                     resource_sha256=resource['sha256'], descriptor_sha256=digest(canonical_bytes(resource)))
        if alt and len(alt_source) == 1:
            i, unit = alt_source[0]
            at = unit['text'].index(alt)
            proof.update(algorithm='bound-resource-authored-html-alt/v1', authored_alt=alt, unit_index=i,
                         unit_start=at, unit_end=at+len(alt), locator=canonical_locator(unit['locator']),
                         source_unit_sha256=digest(canonical_bytes(unit)))
        proven.append((a,b,proof))
    return proven


def without_images(text, images):
    for _,_,proof in images:
        # Only the exact captured safe destination may be stripped from a
        # retained unit; text after the image remains independently mapped.
        if proof.get('resource_name'):
            text = re.sub(r'!\[\]\(' + re.escape(proof['resource_name']) + r'\)', '', text)
    return text



def exact_gfm_row(fragment, unit):
    lines = [line.strip() for line in fragment.splitlines() if line.strip()]
    if len(lines) != 1 or not lines[0].startswith('|') or not lines[0].endswith('|'):
        return False
    # Only literal cell separators and whitespace change. Decimal punctuation,
    # comparison operators, units and all words must remain exactly present.
    cells = lines[0][1:-1].split('|')
    if any(chr(92) in cell for cell in cells):
        return False
    return ' '.join(' '.join(cells).split()) == ' '.join(unit.split())


def alternative_table_rows(full, start, end, units, used):
    """Prove complete literal rows without choosing a repeated PDF page."""
    from html import unescape
    rows, covered = [], set()
    cell_pattern = r'<(td|th)(?:\s+(?:rowspan|colspan)="[1-9][0-9]{0,3}")*\s*>([^<]*)</\1>'
    for row in re.finditer(r'<tr>.*?</tr>', full[start:end], re.S | re.I):
        a, b = start + row.start(), start + row.end()
        body = row.group()[4:-5]
        cells = list(re.finditer(cell_pattern, body, re.I))
        if not cells or re.sub(cell_pattern, '', body, flags=re.I).strip():
            return None
        literal = ' '.join(unescape(' '.join(c[2] for c in cells)).split())
        matches = [(i, u) for i, u in enumerate(units) if ' '.join(u['text'].split()) == literal]
        # Singleton and non-PDF gaps remain under the existing unique-unit rule.
        if len(matches) < 2 or any(i in used or not (u.get('source_id') or '').startswith('mineru:3.4.4:')
                                   or canonical_locator(u['locator'])['kind'] != 'page' for i, u in matches):
            return None
        if len({canonical_locator(u['locator'])['page'] for _, u in matches}) != len(matches):
            return None
        rows.append((a, b, matches))
        covered.update(range(a, b))
    remainder = ''.join(c for i, c in enumerate(full[start:end], start) if i not in covered)
    if not rows or TABLE_TAG.sub('', remainder).strip():
        return None
    return rows


def validate_alternative_sources(case):
    """Rebuild PDF units from retained bytes; projected hashes are not an oracle.

    FrozenQ2Adapter validates artifact receipt scope before projection. This
    checker gate still rejects changing units and regenerating the proof.
    """
    import base64
    import json
    from io import BytesIO
    from pathlib import PurePosixPath
    from zipfile import ZipFile
    alternatives = [v for r in case['source_references'] for v in r['source_locations'] if 'source_candidates' in v]
    source = case['source']
    transformed_pdf = source.get('format') == 'pdf' and any(v.get('normalization_proof') for r in case['source_references'] for v in r['source_locations'])
    if not alternatives and not transformed_pdf:
        return
    from pypdf import PdfReader
    from app.processing.normalization.source import mineru_page_layout_units
    require(source.get('format') == 'pdf', 'alternative sources require original PDF')
    original = base64.b64decode(case['original']['body_base64'], validate=True)
    require(digest(original) == source['source_hash'] == case['original']['sha256'], 'alternative source original bytes/hash mismatch')
    page_count = len(PdfReader(BytesIO(original)).pages)
    matches = [r for r in case.get('resources', []) if r['name'] == '__raw_result.zip']
    require(len(matches) == 1, 'alternative sources require unique retained provider ZIP')
    resource = matches[0]
    for field in ('attachment_id', 'session_id', 'attempt_id', 'generation_id', 'source_hash'):
        require(resource.get(field) == source.get(field) and source.get(field), 'alternative source provider identity mismatch')
    data = base64.b64decode(resource['body_base64'], validate=True)
    require(digest(data) == resource['sha256'], 'alternative source provider ZIP hash mismatch')
    with ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), 'duplicate provider ZIP members')
        layouts = [n for n in names if PurePosixPath(n).name == 'layout.json']
        require(len(layouts) == 1, 'alternative sources require unique pre-merge layout')
        info = archive.getinfo(safe_resource(layouts[0]))
        require(not info.flag_bits & 1 and info.file_size <= 32*1024*1024
                and info.file_size <= max(1048576, info.compress_size*300), 'alternative source layout byte budget exceeded')
        layout_bytes = archive.read(info)
    replayed = mineru_page_layout_units(json.loads(layout_bytes), page_count)
    require(replayed is not None, 'alternative source layout schema unsupported')
    units = []
    for raw in replayed[0]:
        where = dict(raw['locator'])
        source_id = where.pop('source_id')
        units.append(dict(text=raw['text'], locator=dict(kind='page', **where), source_id=source_id))
    require(units == source['units'], 'alternative source units differ from retained provider layout')
    require(all(1 <= c['locator']['page'] <= page_count for v in alternatives for c in v['source_candidates']),
            'alternative source page outside original PDF')


def validate_authored_html_alts(case):
    """Bind authored alt text and block identity to exact original HTML bytes.

    No OCR is performed. Replacing images with their authored alt before
    static parsing independently recovers original block numbering/text.
    """
    import base64
    from bs4 import BeautifulSoup, NavigableString, Comment
    from app.core.config import Settings
    from app.processing.engines import ParserInput
    from app.processing.engines.builtin.html import parse
    from app.processing.engines.builtin.markdown import decode_text, Images

    proofs = [v['normalization_proof'] for r in case['source_references'] for v in r['source_locations']
              if v.get('normalization_proof', {}).get('algorithm') == 'bound-resource-authored-html-alt/v1']
    if not proofs:
        return
    source = case['source']
    require(source.get('format') in ('html', 'htm'), 'authored alt requires original HTML')
    data = base64.b64decode(case['original']['body_base64'], validate=True)
    require(digest(data) == source['source_hash'] == case['original']['sha256'], 'authored alt original bytes/hash mismatch')
    settings = Settings(_env_file=None)
    encoding = next((d.get('details',{}).get('encoding') for d in source.get('diagnostics',[])
                     if d.get('code') == 'encoding_selected'), None)
    text, _ = decode_text(data, html=True, encoding=encoding)
    soup = BeautifulSoup(text, 'html.parser')
    for node in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        node.extract()
    for tag in list(soup.find_all(['script','style','head','template','iframe','object','embed','noscript'])):
        tag.decompose()
    # A second parse uses internal markers only to recover which original
    # block actually contained each image. Markers never enter evidence text.
    marked = BeautifulSoup(str(soup), 'html.parser')
    marker_prefix = 'WKALT' + digest(data)
    require(marker_prefix not in text, 'authored alt marker collides with original')
    marker_images = list(marked.find_all('img'))
    images, authored = Images(settings), []
    for index, image in enumerate(list(soup.find_all('img'))):
        alt, uri = str(image.get('alt','')), str(image.get('src',''))
        if uri.lower().startswith('data:'):
            name = images.data_uri(uri)
            if name:
                authored.append((alt, name, digest(images.resources[name]), marker_prefix+str(index)))
        image.replace_with(NavigableString(alt))
        marker_images[index].replace_with(NavigableString(marker_prefix+str(index)))
    marked_units = parse(ParserInput(str(marked).encode('utf-8'), source.get('filename','original.html'), 'html', None), settings).units
    original_units = parse(ParserInput(str(soup).encode('utf-8'), source.get('filename','original.html'), 'html', None), settings).units
    original_units = [u.model_dump(mode='json', exclude_none=True) for u in original_units]
    for proof in proofs:
        markers = [v[3] for v in authored if v[:3] == (proof['authored_alt'],proof['resource_name'],proof['resource_sha256'])]
        require(markers, 'authored alt/resource absent from original HTML')
        block_images = [u for u in marked_units if canonical_locator(u.locator.model_dump(mode='json', exclude_none=True)) == proof['locator']
                        and any(marker in u.text for marker in markers)]
        require(len(block_images) == 1, 'authored alt original image belongs to another block')
        unit = source['units'][proof['unit_index']]
        matches = [u for u in original_units if canonical_locator(u['locator']) == proof['locator'] and u['text'] == unit['text']]
        require(len(matches) == 1 and matches[0] == unit, 'authored alt block differs from original HTML')


def validate_authored_source_images(case):
    """Rebuild source evidence from original bytes, never projected hashes.

    The retained lightweight Markdown route and f4 archive route are explicit.
    No URL/file loader, OCR, model, storage or service is used. Rebuilding the
    complete body also binds non-adopted gaps and repeated image occurrences.
    """
    import base64
    from app.core.config import Settings
    from app.processing.engines import ParserInput
    from app.processing.normalization.pipeline import process_result
    from app.processing.normalization.source_manifest import load_source_manifest

    source = case['source']
    if source.get('format') not in ('markdown', 'md', 'epub', 'mhtml'):
        return
    bundle = source.get('normalization_evidence')
    if not bundle:
        return
    data = base64.b64decode(case['original']['body_base64'], validate=True)
    require(digest(data) == source['source_hash'] == case['original']['sha256'],
            'authored source original bytes/hash mismatch')
    settings = Settings(_env_file=None)
    markdown = source['format'] in ('markdown', 'md')
    inp = ParserInput(data, source['filename'], 'markdown' if markdown else source['format'], None)
    if markdown:
        # This proof supports the actual retained missing-reference route only;
        # a different parser or a stored/batch image needs its own byte proof.
        from app.processing.engines.lightweight.handlers import parse_markdown
        from app.processing.engines.batch_resources import bind_batch_resources
        def unavailable(_):
            raise ContractBlocked('missing Markdown resource bytes unavailable')
        output = bind_batch_resources(parse_markdown(inp, settings), [], unavailable, settings)
        require(not output.resources and all(r.get('state') == 'missing' for r in source['resources']),
                'original Markdown missing resource cannot prove image bytes')
        require([d.model_dump(mode='json', exclude_none=True) for d in output.diagnostics] == source.get('diagnostics'),
                'original Markdown missing-resource diagnostics differ')
        from app.processing.engines.lightweight.decoding import decode
        from app.processing.engines.lightweight.handlers import lines
        original_lines = lines(decode(data, settings)[0])
        normalized_lines = bundle['text'].split(chr(10))
        for ref in case['source_references']:
            for location in ref['source_locations']:
                proof = location.get('normalization_proof', {})
                if proof.get('algorithm') != 'bound-original-markdown-image/v1':
                    continue
                number = proof['original_line_number']
                require(1 <= number <= min(len(original_lines), len(normalized_lines))
                        and original_lines[number-1] == normalized_lines[number-1]
                        and digest(original_lines[number-1].encode('utf-8')) == proof['original_line_sha256'],
                        'authored Markdown image differs from exact original physical line')
    else:
        from app.processing.engines.builtin.archives import parse
        output = parse(inp, settings)
        expected_manifest = load_source_manifest(output.artifacts['source-manifest.json']).model_dump(mode='json', exclude_none=True)
        try:
            actual_manifest = load_source_manifest(canonical_bytes(source.get('manifest'))).model_dump(mode='json', exclude_none=True)
        except (ValueError, TypeError) as error:
            raise ContractBlocked('authored archive manifest invalid') from error
        require(expected_manifest == actual_manifest, 'authored archive manifest differs from original members')
        for name, expected in output.files.items():
            matches = [r for r in case.get('resources', []) if r['name'] == name]
            require(len(matches) == 1, 'authored archive original member/resource bytes absent or ambiguous')
            artifact = matches[0]
            actual = base64.b64decode(artifact['body_base64'], validate=True)
            require(actual == expected and digest(actual) == artifact['sha256'],
                    'authored archive original member/resource bytes/hash mismatch')
    require([u.model_dump(mode='json', exclude_none=True) for u in output.units] == source['units'],
            'authored source units differ from original bytes')
    require([v.model_dump(mode='json', exclude_none=True) for v in output.segments] == source.get('segments'),
            'authored source segments differ from original bytes')
    rebuilt = process_result(output, None, settings, lambda name: '/offline/' + name)
    require(rebuilt['markdown'] == bundle['text'] and digest(rebuilt['markdown'].encode('utf-8')) == bundle['content_hash'],
            'authored source full normalized text differs from original bytes')
    require(rebuilt['locations'] == bundle['locations'], 'authored source locations differ from original bytes')
    require(len(rebuilt['resources']) == len(source['resources']), 'authored image descriptor roster differs from original bytes')
    for expected, actual in zip(rebuilt['resources'], source['resources']):
        # Private delivery URL is verified by the live adapter's frozen identity.
        # All occurrence, state, geometry, handle and source fields stay exact.
        require({k:v for k,v in expected.items() if k != 'url'} ==
                {k:v for k,v in actual.items() if k not in ('url', 'sha256')},
                'authored image descriptor differs from original occurrence')
        if expected['state'] == 'stored':
            require(actual.get('sha256') == digest(output.resources[expected['name']]),
                    'authored image resource hash differs from original member')
        else:
            require(not actual.get('sha256') and actual.get('url') is None,
                    'missing authored image falsely claims available resource')


def project_normalized(ref, source, bundle):
    from app.processing.normalization.output import SourceUnit
    from app.processing.normalization.source import align, key, visible
    full = bundle['text']
    require(bundle.get('content_hash') == digest(full.encode('utf-8')), 'normalization proof full-text hash mismatch')
    start, end = ref['span_start'], ref['span_end']
    require(ref.get('text_offset_basis') == 'normalized_full_text' and type(start) is int and type(end) is int and 0 <= start < end <= len(full), 'normalization proof span invalid')
    require(ref['actual_text'] == full[start:end], 'normalization proof adopted text mismatch')
    require(ref.get('location_status') in ('located','partial','unavailable') and type(ref.get('precise_location')) is bool, 'normalization proof precision invalid')
    if ref['precise_location']:
        require(start == 0 and end == len(full) and all(not v.get('partial') and v.get('mapping') != 'region' for v in bundle['locations']), 'wire precise_location overclaims excerpt/region mapping')
    for tag in re.finditer(r'<[A-Za-z/!][^>]*>', full):
        if TABLE_TAG.fullmatch(tag.group()) is None:
            raise ContractBlocked('unsupported normalized HTML syntax cannot be discarded')
    units = source['units']
    # Reproduce the producer's actual algorithm, including ordered duplicate handling.
    # A hash/normalized key alone never proves a location.
    replayed = align(full, [SourceUnit.model_validate(u).alignment_unit() for u in units])
    if replayed != bundle['locations']:
        raise ContractBlocked('retained normalization locations cannot be reproduced from source units')
    images = bound_images(full, source)
    for token in re.finditer(r'!\[[^]]*\]\([^)]*\)', full):
        if not any(a == token.start() and b == token.end() for a,b,_ in images):
            raise ContractBlocked('normalized image syntax lacks independently bound resource/caption proof')
    spans, alternatives, used = [], [], set()
    for location in bundle['locations']:
        a, b = location['start'], location['end']
        where = canonical_locator(location.get('locator', {k:location[k] for k in ('kind','page','bbox') if k in location}))
        fragment_key = visible(full[a:b])[0]
        matches = [(i,u) for i,u in enumerate(units) if canonical_locator(u['locator']) == where and u.get('source_id') == location.get('source_id') and key(u['text']) == fragment_key]
        if len(matches) != 1 or not fragment_key:
            raise ContractBlocked('normalized location has ambiguous or unproven source-unit transformation')
        i, unit = matches[0]
        spans.append((a,b,i,location))
        used.add(i)
    # align() can omit a short heading that also occurs in body text. Only a
    # unique unused unit can prove that entire bounded gap; never search answers.
    cursor = 0
    gaps = []
    for a,b,_,_ in sorted(spans):
        require(a >= cursor, 'overlapping retained normalization locations')
        if a > cursor:
            gaps.append((cursor,a))
        cursor = b
    if cursor < len(full):
        gaps.append((cursor,len(full)))
    syntax = [(a,b,proof['algorithm']) for a,b,proof in images]
    for a,b in gaps:
        fragment = full[a:b]
        if not fragment.strip():
            continue
        if all(not line.strip() or re.fullmatch(r'\s*\|[ |:-]*\|\s*',line) for line in fragment.splitlines()):
            syntax.append((a,b,'markdown-empty-table-header/v1'))
            continue
        tags = table_syntax(full, a, b)
        tags += [(max(a,low),min(b,high),proof['algorithm']) for low,high,proof in images if low < b and high > a]
        syntax.extend(tag for tag in tags if tag[2] == 'html-table-tags/v1')
        residual = ''.join(c for offset,c in enumerate(fragment, a) if not any(low <= offset < high for low,high,_ in tags))
        if not residual.strip():
            continue
        rows = alternative_table_rows(full, a, b, units, used)
        if rows is not None:
            alternatives.extend(rows)
            used.update(i for _, _, candidates in rows for i, _ in candidates)
            continue
        matches = [(i,u) for i,u in enumerate(units) if i not in used and key(without_images(u['text'], images)) and (visible(fragment)[0] == key(without_images(u['text'], images)) or exact_gfm_row(fragment, u['text']))]
        if len(matches) != 1:
            raise ContractBlocked(f'adopted normalized text has unproven gap content at {a}:{b}')
        i,unit = matches[0]
        _, begins, ends = visible(fragment)
        if exact_gfm_row(fragment, unit['text']):
            begins, ends = [0], [len(fragment)]
        spans.append((a + begins[0], a + ends[-1], i,dict(locator=unit['locator'],mapping='exact',gap_unit=True)))
        # Markdown prefix/suffix punctuation is structural only around the
        # uniquely proven unit, never an excuse to drop other gap characters.
        for low,high in ((a,a+begins[0]),(a+ends[-1],b)):
            remainder = full[low:high]
            if remainder.strip() and all(c.isspace() or c in '#*-|' for c in TABLE_TAG.sub('',remainder)):
                syntax.append((low,high,'bounded-unit-markup/v1'))
        used.add(i)
    result=[]
    for a,b,i,original in sorted(spans):
        low, high = max(a,start), min(b,end)
        if low >= high or not full[low:high].strip():
            continue
        unit = units[i]
        where = canonical_locator(unit['locator'])
        item=dict(start=low-start,end=high-start,unit_index=i,unit_start=0,unit_end=len(unit['text']),locator=where,
                  mapping='structural',wire_mapping=original.get('mapping'),wire_precise_location=ref.get('precise_location'),normalization_proof=dict(
                      algorithm='normalization.source.align+visible+key/v1',full_start=a,full_end=b,
                      source_unit_sha256=digest(canonical_bytes(unit)),location_replayed=not original.get('gap_unit',False)))
        if original.get('partial'):
            item['partial']=True
        manifest=source.get('manifest')
        if manifest:
            matches=[e for e in manifest['entries'] if canonical_locator(e['locator'])==where]
            require(len(matches)==1,'source locator lacks unique manifest target')
            item['manifest_target']=deepcopy(matches[0]['target'])
            if matches[0]['target']['kind']=='derived_position':
                item['mapping']='derived'
                item['precision_label']=matches[0]['target']['label']
        result.append(item)
    for a, b, matches in alternatives:
        low, high = max(a, start), min(b, end)
        if low >= high:
            continue
        require(not ref['precise_location'], 'alternative sources cannot claim precise location')
        candidates = [dict(unit_index=i, unit_start=0, unit_end=len(u['text']),
                           locator=canonical_locator(u['locator']), source_id=u['source_id'],
                           source_unit_sha256=digest(canonical_bytes(u))) for i, u in matches]
        result.append(dict(start=low-start, end=high-start, mapping='structural',
                           ambiguity='one_of_original_page_sources', precise_location=False,
                           source_candidates=candidates, normalization_proof=dict(
                               algorithm='literal-table-row-alternative-sources/v1',
                               full_start=a, full_end=b, full_text_sha256=bundle['content_hash'],
                               row_sha256=digest(full[a:b].encode('utf-8')),
                               candidates_sha256=digest(canonical_bytes(candidates)),
                               source_units_sha256=digest(canonical_bytes(units)))))
    # Generated blank Markdown table headers have no source data. Bind them to
    # this full-text hash and explicitly identify them as syntax, not a source unit.
    for a,b,algorithm in syntax:
        low,high=max(a,start),min(b,end)
        if low<high:
            proof = dict(algorithm=algorithm,full_start=a,full_end=b,full_text_sha256=bundle['content_hash'])
            proof.update(next((p for x,y,p in images if x == a and y == b), {}))
            item = dict(start=low-start, end=high-start, mapping='structural', normalization_proof=proof)
            if proof.get('authored_alt'):
                item.update({k:deepcopy(proof[k]) for k in ('unit_index','unit_start','unit_end','locator')})
                item['precise_location'] = False
                if proof.get('manifest_target'):
                    item['manifest_target'] = deepcopy(proof['manifest_target'])
                    item['source_id'] = proof['source_id']
            else:
                item['normalization_syntax'] = True
            result.append(item)
    covered={i for v in result for i in range(v['start'],v['end'])}
    if any(not c.isspace() and i not in covered for i,c in enumerate(ref['actual_text'])):
        raise ContractBlocked('adopted normalized text contains unproven transformed characters')
    return sorted(result,key=lambda v:(v['start'],v['end']))
