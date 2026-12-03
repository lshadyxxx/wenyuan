"""AC normalized evidence v1 checker, NOT a guess at Q2 wire schema.

Only explicit adapters may produce this local shape from retained wire artifacts.
A passing synthetic case proves this checker only. Live acceptance also needs
raw HTTP artifacts, runtime attestation, model invocation and independent hooks.
"""
from __future__ import annotations
import base64
from collections import Counter
import re
from common import (EXACT35, ContractBlocked, InvalidEvidence, canonical_bytes, check_hash, digest,
                    require, safe_resource, validate_no_credentials)

IDENTITY = ('attachment_id','session_id','attempt_id','generation_id','source_hash')
from citation_oracle import CITATION

def normalized(value):
    # Only explicitly authored punctuation tolerance, never drop leading zeroes.
    return ''.join(c for c in value.casefold() if not c.isspace() and c not in ',，')

def contains(text, token, tolerant=False):
    if not tolerant:
        return token in text
    return normalized(token) in normalized(text)

def identity_equal(left, right):
    require(all(left.get(k) and left.get(k) == right.get(k) for k in IDENTITY), 'cross attachment/session/attempt/generation/hash evidence')

def validate_coverage(value, segments=None):
    require(isinstance(value, dict) and type(value.get('complete')) is bool, 'coverage complete flag required')
    total, available = value.get('total_units'), value.get('available_units')
    require(type(total) is int and type(available) is int and 0 <= available <= total, 'invalid coverage counts')
    require(isinstance(value.get('missing'), list) and isinstance(value.get('limitations'), list), 'explicit missing/limitations required')
    if value['complete']:
        require(not value['missing'] and not value['limitations'], 'false full coverage')
        require(available == total or segments is not None, 'complete coverage with empty units requires retained segments')
    if segments is not None:
        require(isinstance(segments, list) and len(segments) == total, 'coverage total differs from retained segments')
        from app.processing.normalization.output import ParseSegment
        for segment in segments:
            try:
                ParseSegment.model_validate(segment)
            except ValueError as error:
                raise InvalidEvidence('invalid retained parse segment') from error
        missing = [s for s in segments if s['status'] == 'failed' or s.get('provider_status') == 'unverified']
        count = sum(s['status'] == 'ok' and s.get('provider_status') != 'unverified' for s in segments)
        require(available == count and value['missing'] == missing, 'coverage counts/missing differ from retained segments')
        require(not value['complete'] or not missing, 'false full coverage from failed/unverified segments')

def validate_prompt(context, capture):
    require(context.get('state') == 'frozen' and context.get('frozen_at'), 'context not frozen')
    messages = context.get('prompt_messages')
    require(isinstance(messages, list) and len(messages) > 0, 'no prompt: cannot claim freeze')
    require(all(isinstance(m,dict) and set(m)=={'role','content'} and isinstance(m['content'],str) and m['role'] in ('system','user','assistant') for m in messages), 'prompt must be exact text-only messages; native file/page image/ASR deferred')
    require(capture.get('messages') == messages, 'final prompt messages differ from actual model-boundary capture')
    require(capture.get('messages_sha256') == digest(canonical_bytes(messages)), 'canonical message hash mismatch')
    require(capture.get('kind') in ('synthetic_checker','live_model_boundary'), 'capture provenance missing')
    require(capture.get('captured_before_model_call') is True, 'prompt was not frozen before invocation')
    # Coordinator msg_0e39746c50a8 freezes canonical logical-message bytes.
    # SDK HTTP request bytes are optional extra evidence, never claimed identical.
    logical = canonical_bytes(messages)
    require(capture.get('logical_messages_sha256') == digest(logical), 'exact final logical prompt bytes hash missing/incorrect')
    require(base64.b64decode(capture.get('logical_messages_bytes_base64',''),validate=True) == logical, 'logical prompt bytes mismatch')
    if 'request_body_base64' in capture or 'request_body_sha256' in capture:
        try:
            payload = base64.b64decode(capture.get('request_body_base64',''), validate=True)
        except ValueError as error:
            raise InvalidEvidence('invalid optional SDK request bytes capture') from error
        require(payload and capture.get('request_body_sha256') == digest(payload), 'optional SDK request bytes hash incorrect')
        import json
        decoded = json.loads(payload)
        require(decoded.get('messages') == messages, 'optional request bytes differ from frozen messages')
        require(not any(k in decoded for k in ('files','input_file','image_url','input_audio','file_id')), 'native file/image/audio input deferred')
        validate_no_credentials(decoded)


def validate_locations(ref, source, expectation):
    locations = ref.get('source_locations', [])
    require(isinstance(locations, list) and locations, 'missing source mappings')
    from app.processing.normalization.source import LOCATOR_ADAPTER
    units = source.get('units', [])
    require(isinstance(units,list) and units, 'no retained source units')
    covered = []
    transformed = any(v.get('normalization_proof') for v in locations)
    if transformed:
        from normalization_proof import project_normalized
        bundle = source.get('normalization_evidence')
        require(isinstance(bundle, dict), 'retained normalization proof bundle missing')
        require(locations == project_normalized(ref, source, bundle), 'normalized mapping proof differs from independent reconstruction')
    for location in locations:
        if location.get('normalization_syntax'):
            require(transformed, 'unproven normalization syntax')
            covered.append((location['start'],location['end']))
            continue
        if 'source_candidates' in location:
            require(transformed and location.get('mapping') == 'structural'
                    and location.get('ambiguity') == 'one_of_original_page_sources'
                    and location.get('precise_location') is False and not ref.get('precise_location'),
                    'alternative source precision/ambiguity invalid')
            require('locator' not in location and 'unit_index' not in location, 'alternative sources claim unique location')
            require(not expectation.get('no_original_pdf_page_claim') and 'page' in expectation['locator_kinds'], 'alternative PDF page source forbidden')
            require(not expectation.get('manifest_required') and not expectation.get('derived_precision_required'), 'alternative sources require explicit manifest proof')
            for candidate in location['source_candidates']:
                require(candidate['locator']['page'] in expectation.get('expected_pages', []), 'invented alternative original PDF page')
            covered.append((location['start'], location['end']))
            continue
        # Local normalized offsets: actual_text Python Unicode codepoints.
        start, end, index = location.get('start'), location.get('end'), location.get('unit_index')
        ustart, uend = location.get('unit_start'), location.get('unit_end')
        require(type(start) is int and type(end) is int and 0 <= start < end <= len(ref['actual_text']), 'reference offset out of bounds')
        require(type(index) is int and 0 <= index < len(units), 'source unit index out of bounds')
        unit = units[index]
        require(type(ustart) is int and type(uend) is int and 0 <= ustart < uend <= len(unit['text']), 'source unit offset out of bounds')
        if not location.get('normalization_proof'):
            require(ref['actual_text'][start:end] == unit['text'][ustart:uend], 'source text mapping mismatch')
        locator = location.get('locator')
        LOCATOR_ADAPTER.validate_python(locator)
        require(locator == unit.get('locator'), 'location belongs to another source unit')
        require(locator['kind'] in expectation['locator_kinds'], 'wrong locator precision/kind')
        require(location.get('mapping') in ('exact','structural','derived'), 'mapping precision missing')
        if locator['kind'] == 'page':
            require(locator['page'] in expectation.get('expected_pages', []), 'invented original PDF page')
        if expectation.get('no_original_pdf_page_claim'):
            require(locator['kind'] != 'page', 'converted Office page misrepresented as original PDF')
        if expectation.get('derived_precision_required'):
            require(location.get('precision_label') and location.get('manifest_target'), 'derived precision/source manifest target required')
        if expectation.get('manifest_required'):
            entries=source.get('manifest',{}).get('entries',[])
            matches=[entry for entry in entries if LOCATOR_ADAPTER.validate_python(entry.get('locator')).model_dump(mode='json',exclude_none=True)==locator]
            require(len(matches)==1 and location.get('manifest_target')==matches[0].get('target'), 'source locator/manifest target mismatch')
        covered.append((start,end))
    # Every non-whitespace character of actual adopted text must map, not just a token.
    for pos,char in enumerate(ref['actual_text']):
        require(char.isspace() or any(start <= pos < end for start,end in covered), 'adopted text contains unmapped characters')
    return locations

def validate_manifest(source, original, resources, expectation):
    manifest = source.get('manifest')
    if expectation.get('manifest_required'):
        require(manifest is not None, 'immutable source manifest required')
    if not manifest:
        return
    from app.processing.normalization.source_manifest import load_source_manifest
    parsed = load_source_manifest(canonical_bytes(manifest))
    require(parsed.original.sha256 == original['sha256'] == source['source_hash'], 'manifest original hash mismatch')
    by_name = {r['name']:r for r in resources}
    for artifact in parsed.derived:
        require(artifact.filename in by_name and by_name[artifact.filename]['sha256']==artifact.sha256, 'derived artifact bytes/hash absent or wrong')
    targets = [entry.target.model_dump(mode='json',exclude_none=True) for entry in parsed.entries]
    for expected_page in expectation.get('original_pages', []):
        require(any(t.get('kind')=='original_page' and t.get('page_number')==expected_page for t in targets), 'TIFF original page not mapped')
    members = {t['member']['filename']:t['member']['sha256'] for t in targets if t['kind']=='archive_member'}
    # Some archive metadata members have no text locator; retain all source hashes separately.
    for name,value in expectation.get('archive_member_hashes',{}).items():
        require(source.get('archive_member_hashes',{}).get(name)==value, 'archive member source hash mismatch')
    for name,value in members.items():
        require(expectation.get('archive_member_hashes',{}).get(name)==value, 'mapped archive member not from authored fixture')

def check_case(case, spec, *, live=False):
    errors = []
    blocked = False
    def verify():
        require(case.get('case_id') == spec['id'] and case.get('extension') == spec['extension'], 'case identity mismatch')
        require(case.get('status') == 'completed', 'unfinished/skipped case cannot pass')
        require(case.get('input_kind') == 'parsed_text', 'parsed text citation is not model-native file/page image/ASR')
        require(case.get('model_calls',{}).get('main_model',0) >= 1, 'at least one main model answer required for each extension')
        snapshot = case['attachment']
        state = snapshot.get('parse_status')
        require(state in ('ready','partially_ready'), 'no_text/failed/timeout/expired is not positive QA pass')
        require(snapshot.get('source_hash') == spec['source_expectation']['sha256'], 'fixture source hash mismatch')
        require(snapshot.get('source_hash') and all(snapshot.get(k) for k in IDENTITY), 'frozen identity incomplete')
        require(snapshot.get('parser') != 'mineru_cloud' or spec['extension'] not in ('docx','pptx'), 'closed DOCX/PPTX MinerU route')
        validate_coverage(snapshot['coverage'], case.get('source', {}).get('segments'))
        source = case['source']
        identity_equal(source,snapshot)
        require(source.get('coverage') == snapshot['coverage'], 'snapshot/source coverage mismatch')
        context = case['context']
        require(context.get('run_id') == case['run_id'] and context.get('mode') == 'attachment', 'run/context mode mismatch')
        require(context.get('selected_knowledge_base_ids') == [], 'attachment positive must use KB[]')
        require(context.get('selected_attachment_ids') == [snapshot['attachment_id']], 'each extension needs its own attachment selection')
        require(case.get('submitted_selection') == {k:snapshot[k] for k in IDENTITY}, 'source is not the submitted attempt/generation')
        validate_prompt(context,case['prompt_capture'])
        require(case.get('answer_state') == 'succeeded', 'failed/interrupted answer cannot pass')
        answer = case['answer']
        refs = case['source_references']
        require(refs and all(r.get('source_kind')=='attachment' for r in refs), 'attachment source references missing')
        numbers = [r.get('ref_no') for r in refs]
        require(all(type(n) is int and n>0 for n in numbers) and len(numbers)==len(set(numbers)), 'invalid/duplicate reference numbers')
        cited = {int(x) for x in CITATION.findall(answer)}
        require(cited and cited == set(context['cited_ref_nos']) and cited.issubset(set(numbers)), 'forged or non-answer citation numbers')
        included = context.get('included', [])
        require(included and len({r.get('ref_no') for r in included})==len(included), 'included evidence missing/duplicated')
        require(all(r['ref_no'] in {i['ref_no'] for i in included} for r in refs), 'cited source was never included')
        for selected in context.get('retrieved',[]) + included:
            identity_equal(selected,snapshot)
        expectation = spec['source_expectation']
        for ref in refs:
            identity_equal(ref,snapshot)
            require(not ref.get('document_id') and not ref.get('knowledge_base_id'), 'hidden Document/KB identity in attachment source')
            require(ref.get('actual_text') and ref.get('content_hash') == digest(ref['actual_text'].encode('utf-8')), 'actual text hash mismatch')
            adopted = next(i for i in included if i['ref_no']==ref['ref_no'])
            require(adopted == ref, 'reference differs from frozen included evidence')
            require(any(ref['actual_text'] in m['content'] for m in context['prompt_messages']), 'actual_text absent from final prompt')
            validate_locations(ref,source,expectation)
        require(case.get('semantic_review',{}).get('verdict') != 'fail', 'independent semantic review failed')
        tolerant = expectation.get('numeric_punctuation_insensitive',False)
        for token in expectation.get('required_text', []):
            require(any(contains(r['actual_text'],token,tolerant) for r in refs), 'required original source fact absent: '+token)
        for token in spec['answer_required_text']:
            exact_answer = contains(answer,token,tolerant)

            # Tie the fact to a marker in its local answer sentence, not an unrelated global ref.
            clauses = list(re.finditer('[^。；;'+chr(10)+']+',answer))
            markers = list(CITATION.finditer(answer))
            matching = [clause for clause in clauses if contains(clause.group(),token,tolerant)]
            local_numbers = {int(m.group(1)) for clause in matching for m in markers if clause.start() <= m.start() and m.end() <= clause.end()}
            if not (exact_answer and any(r['ref_no'] in local_numbers and contains(r['actual_text'],token,tolerant) for r in refs)):
                from fact_support import reviewed_support
                reviewed_support(case,token,refs,contains=contains,tolerant=tolerant,citation=CITATION)
        for token in spec['answer_forbidden_text']:
            require(not contains(answer,token,tolerant), 'forbidden answer fact: '+token)
            require(not any(contains(r['actual_text'],token,tolerant) for r in refs), 'forbidden frozen fact')
        codes = {d['code'] for d in source.get('diagnostics',[])}
        require(set(expectation.get('diagnostic_codes',[])) <= codes, 'required precision/coverage diagnostic absent')
        if spec['extension']=='gif':
            require(source['coverage']['limitations'] and not source['coverage']['complete'], 'GIF first-frame coverage not explicit')
        if state=='partially_ready':
            require(source['coverage']['complete'] is False, 'partial source falsely marked complete')
            require(source['coverage']['missing'] or source['coverage']['limitations'], 'partial coverage missing explanation')
        validate_coverage(source['coverage'], source.get('segments'))
        if case.get('claims_full_document'):
            require(source['coverage']['complete'] and not context.get('truncated',False), 'unjustified full-document claim')
        original = case['original']
        require(original.get('sha256') == snapshot['source_hash'] and original.get('status_code') == 200, 'original bytes hash/status incorrect')
        require(original.get('computed_from_bytes') is True and original.get('etag'), 'original body and ETag evidence missing')
        require(digest(base64.b64decode(original.get('body_base64',''),validate=True)) == original['sha256'], 'original retained bytes do not match hash')
        require(original['etag'].strip(chr(34)) == snapshot['source_hash'], 'original ETag not exact hash; adapter must document alternate contract')
        resources = case.get('resources',[])
        for resource in resources:
            safe_resource(resource['name'])
            identity_equal(resource,snapshot)
            require(resource.get('computed_from_bytes') is True and check_hash(resource.get('sha256')), 'resource bytes hash evidence missing')
            require(digest(base64.b64decode(resource.get('body_base64',''),validate=True)) == resource['sha256'], 'resource retained bytes do not match hash')
        from normalization_proof import validate_alternative_sources, validate_authored_html_alts, validate_authored_source_images
        validate_alternative_sources(case)
        validate_authored_html_alts(case)
        validate_authored_source_images(case)
        validate_manifest(source,original,resources,expectation)
        if case.get('acceptance_blockers'):
            raise ContractBlocked('; '.join(case['acceptance_blockers']))
        if live:
            require(case.get('provenance')=='live_http' and case['prompt_capture']['kind']=='live_model_boundary', 'synthetic case cannot count live')
            require(case.get('raw_evidence_index_sha256') and case.get('model_call_receipt_sha256'), 'raw HTTP/model receipts required')
            require(case.get('retrieval_observation',{}).get('kb_retrieval_calls')==0 and case['retrieval_observation'].get('evidence_sha256'), 'KB zero retrieval needs diagnostic/log evidence')
            db = case.get('database_observation',{})
            require(db.get('coordinator_message_id') and db.get('evidence_sha256'), 'absence of Document/hiddenKB needs injected read-only verification')
            require(db.get('new_document_ids')==[] and db.get('new_hidden_kb_ids')==[], 'attachment created Document/hiddenKB')
            require(case.get('semantic_review',{}).get('verdict')=='pass' and case['semantic_review'].get('reviewer') and case['semantic_review'].get('notes'), 'token checks cannot substitute semantic citation review')
        validate_no_credentials(case)
    try:
        verify()
    except (ValueError,KeyError,TypeError,IndexError) as error:
        blocked = isinstance(error, ContractBlocked)
        errors.append(str(error))
    return dict(case_id=spec['id'],extension=spec['extension'],checker_passed=not errors,live_passed=bool(live and not errors),classification='blocked' if blocked else case.get('attachment',{}).get('parse_status',case.get('status','missing')),errors=errors)

def summarize(cases, specs, *, live=False):
    by_id = {case.get('case_id'):case for case in cases}
    counts = Counter(case.get('case_id') for case in cases)
    results=[]
    for spec in specs:
        case=by_id.get(spec['id'],{})
        result=check_case(case,spec,live=live)
        if counts[spec['id']] != 1:
            result['errors'].append('missing or duplicate case evidence')
            result.update(checker_passed=False,live_passed=False)
        results.append(result)
    exact = len(specs)==35 and {x['extension'] for x in specs}==EXACT35 and len(cases)==35 and len(by_id)==35
    unique_attachments = len({c.get('attachment',{}).get('attachment_id') for c in cases})==35
    return dict(results=results,exact_35_extensions=exact,unique_attachment_per_extension=unique_attachments,
                checker_passed=sum(r['checker_passed'] for r in results),live_passed=sum(r['live_passed'] for r in results),
                acceptance_passed=bool(live and exact and unique_attachments and all(r['live_passed'] for r in results)),
                synthetic_checker_only=not live)
