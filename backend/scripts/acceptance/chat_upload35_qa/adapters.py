"""Q2 v2/A1 wire -> local checker v1, with explicit proof for every projection.

Never import unmerged Q2 code, invent model receipts, or assume absent hooks mean zero.
Offline normalization must opt into synthetic provenance and can never count live.
"""
from __future__ import annotations
import base64
from copy import deepcopy
import json
from urllib.parse import parse_qs, unquote, urlsplit
from checker import CITATION, IDENTITY, identity_equal, validate_coverage, validate_locations, validate_manifest, validate_prompt
from common import ContractBlocked, InvalidEvidence, canonical_bytes, check_hash, digest, require, safe_resource, validate_no_credentials
from observations import DirectoryObservations, PROFILE, blob_bytes, model_capture, scoped

BLOCKERS = [
    'Real Q2 v2 HTTP samples and actual model-boundary receipts await integrated AC; synthetic tests are not acceptance',
    'Live model/retrieval/database/source_context/artifact observations require coordinator hooks and exact run identities',
    'A1 resources expose only bound image resources; non-resource derived artifacts require read-only retained byte receipts',
    'Non-exact normalized-text to retained-unit mappings stay blocked; markup/conversion ambiguity is not guessed',
    'Reviewed indexed KB bindings, four-mode collection, lifecycle control hooks and U2 live verification remain separate AC work',
]


def attachment_identity(value, *, response=False):
    result = {key: value.get('id' if response and key == 'attachment_id' else key) for key in IDENTITY}
    require(all(isinstance(v, str) and v for v in result.values()) and check_hash(result['source_hash']), 'incomplete frozen attachment identity')
    return result


def raw_index(raw):
    """Raw HTTP journal entries bind their literal body to both hash and parsed JSON."""
    records = raw.get('http_journal')
    require(isinstance(records, list) and records, 'retained HTTP journal missing')
    seen = set()
    index = []
    for record in records:
        seq = record.get('seq')
        require(type(seq) is int and seq > 0 and seq not in seen, 'HTTP sequence duplicate/invalid')
        seen.add(seq)
        body = base64.b64decode(record.get('response_body_base64', ''), validate=True)
        require(record.get('response_sha256') == digest(body), 'raw HTTP response bytes/hash mismatch')
        if record.get('request_body_base64') is not None:
            request = base64.b64decode(record['request_body_base64'], validate=True)
            require(record.get('request_sha256') == digest(request), 'raw HTTP request bytes/hash mismatch')
        index.append(deepcopy(record))
    return digest(canonical_bytes(index))


def bind_json(raw, key, path):
    value = raw[key]
    records = [r for r in raw['http_journal'] if r.get('path') == path and r.get('status_code') in (200, 201, 202)]
    require(records, 'missing raw HTTP body: '+key)
    require(json.loads(base64.b64decode(records[-1]['response_body_base64'], validate=True)) == value, 'parsed '+key+' differs from retained HTTP body')
    return value


def locator(raw):
    from app.processing.normalization.source import LOCATOR_ADAPTER
    if 'locator' in raw:
        value = raw['locator']
    else:
        # Legacy PDF alignment wire omits kind, but carries explicit page.
        value = {k: raw[k] for k in ('kind', 'page', 'bbox') if k in raw}
        if 'kind' not in value and 'page' in value:
            value['kind'] = 'page'
    return LOCATOR_ADAPTER.validate_python(value).model_dump(mode='json', exclude_none=True)


def project_locations(ref, source, bundle):
    try:
        return _project_exact_locations(ref, source, bundle)
    except ContractBlocked:
        from normalization_proof import project_normalized
        return project_normalized(ref, source, bundle)


def _project_exact_locations(ref, source, bundle):
    text, start, end = ref['actual_text'], ref.get('span_start'), ref.get('span_end')
    require(ref.get('text_offset_basis') == 'normalized_full_text', 'unknown source text offset basis')
    full = bundle['text']
    require(type(start) is int and type(end) is int and 0 <= start < end <= len(full), 'span outside normalized full text')
    require(full[start:end] == text, 'actual_text does not match normalized full-text span')
    require(ref.get('location_status') in ('located', 'partial', 'unavailable') and type(ref.get('precise_location')) is bool, 'unknown location status/precision')
    locations = ref.get('source_locations')
    require(isinstance(locations, list), 'source_locations must be a list')
    expected = [v for v in bundle['locations'] if type(v.get('start')) is int and type(v.get('end')) is int and v['start'] < end and v['end'] > start]
    require(locations == expected, 'source_locations differ from retained normalized full-text locations')
    if not locations:
        raise ContractBlocked('source locations unavailable; cannot prove exact retained-unit mapping')
    projected = []
    for original in locations:
        a, b = original.get('start'), original.get('end')
        require(type(a) is int and type(b) is int and 0 <= a < b <= len(full), 'full source location out of bounds')
        where = locator(original)
        fragment = full[a:b]
        candidates = []
        for i, unit in enumerate(source['units']):
            if locator(unit) != where or (original.get('source_id') is not None and unit.get('source_id') != original['source_id']):
                continue
            body = unit.get('text')
            if not isinstance(body, str) or not body:
                continue
            at = fragment.find(body)
            if at >= 0 and fragment.find(body, at+1) < 0 and not fragment[:at].strip() and not fragment[at+len(body):].strip():
                low, high = max(start, a+at), min(end, a+at+len(body))
                if low < high:
                    candidates.append(dict(start=low-start, end=high-start, unit_index=i, unit_start=low-a-at, unit_end=high-a-at, locator=where))
        if len(candidates) != 1:
            raise ContractBlocked('normalized location has no unique exact source-unit mapping; markup/duplicate/conversion requires retained real mapping sample')
        item = candidates[0]
        precision = original.get('mapping')
        require(precision in ('exact', 'region', 'structural', 'derived'), 'unknown mapping precision')
        item['mapping'] = 'structural' if precision == 'region' else precision
        item['wire_mapping'] = precision
        if original.get('partial'):
            item['partial'] = True
        if ref['precise_location']:
            require(start == 0 and end == len(full) and not original.get('partial') and precision != 'region', 'wire precise_location overclaims excerpt/region mapping')

        manifest = source.get('manifest')
        if manifest:
            matches = [v for v in manifest['entries'] if locator(v) == where]
            require(len(matches) == 1, 'source locator lacks unique manifest target')
            item['manifest_target'] = deepcopy(matches[0]['target'])
            if matches[0]['target']['kind'] == 'derived_position':
                item['mapping'] = 'derived'
                item['precision_label'] = matches[0]['target']['label']
        projected.append(item)
    covered = {i for item in projected for i in range(item['start'], item['end'])}
    if any(not c.isspace() and i not in covered for i, c in enumerate(text)):
        raise ContractBlocked('adopted normalized text contains characters absent from retained units')
    return projected


def coverage_projection(snapshot, source, bundle, *, warnings=None):
    """A1 runner rule; retain explicit extra warnings instead of erasing them."""
    coverage = deepcopy(snapshot['coverage'])
    validate_coverage(coverage, source.get('segments'))
    require(snapshot.get('diagnostics') == source['diagnostics'], 'attachment/source diagnostic mismatch')
    segments = source['segments']
    require(isinstance(segments, list) and segments, 'retained parse segments missing')
    missing = [s for s in segments if s.get('status') == 'failed' or s.get('provider_status') == 'unverified']
    require(all(s.get('status') in ('ok', 'failed', 'empty') for s in segments), 'unknown segment status')
    available = sum(s['status'] == 'ok' and s.get('provider_status') != 'unverified' for s in segments)
    required = {d['code'] for d in source['diagnostics'] if d.get('severity') != 'info'}
    if not bundle['locations'] or any(v.get('partial') for v in bundle['locations']):
        required.add('source_location_incomplete')
    if warnings is not None:
        require(isinstance(warnings, list) and all(isinstance(v, str) for v in warnings), 'invalid retained warnings')
        required.update(warnings)
        require(set(coverage['limitations']) == required, 'coverage limitations differ from retained diagnostics/warnings/locations')
    else:
        require(required <= set(coverage['limitations']), 'coverage omits diagnosed limitations')
        # Extra limitations are explicit wire observations, not inferred away.
    require(coverage['total_units'] == len(segments) and coverage['available_units'] == available and coverage['missing'] == missing, 'coverage segment counts/missing mismatch')
    require(coverage['complete'] == (not missing and not coverage['limitations']), 'coverage complete contradicts segments/limitations')
    require(snapshot['parse_status'] == ('ready' if coverage['complete'] else 'partially_ready'), 'parse classification contradicts coverage')
    return coverage, dict(rule='A1.runner:segments-failed-or-unverified;available-ok-not-unverified;limitations=diagnostics+retained-warnings+source-location-incomplete',
        segment_status_counts=dict(ok=sum(s['status'] == 'ok' for s in segments), empty=sum(s['status'] == 'empty' for s in segments), failed=sum(s['status'] == 'failed' for s in segments), unverified=sum(s.get('provider_status') == 'unverified' for s in segments)), segments_sha256=digest(canonical_bytes(segments)), warnings_verified=warnings is not None, extra_wire_limitations=sorted(set(coverage['limitations'])-required))


class FrozenQ2Adapter:
    contract_id = 'Q2-source-v2-A1-2026-10-28/local-evidence-v1'
    ready = True

    def __init__(self, observations=None):
        self.observations = DirectoryObservations(observations)

    def preflight(self, runtime=None):
        if runtime is None:
            raise ContractBlocked('explicit runtime and observations capabilities required before HTTP; '+ '; '.join(BLOCKERS))
        return self.observations.preflight(runtime)

    def supplementary_observations(self, run_id):
        return self.observations.load(run_id)

    def main_model_call_count(self, raw, runtime=None):
        if runtime is None:
            raise ContractBlocked('runtime-bound actual model receipt required; no question-count inference')
        _, count, _ = model_capture(raw.get('observations', {}), run_id=raw['run']['id'], session_id=raw['session']['id'], runtime=runtime, live=True)
        return count

    def resource_descriptors(self, source):
        result, seen = [], {}
        identity = attachment_identity(source)
        for entry in source.get('resources', []):
            state = entry.get('state')
            require(state in ('stored', 'filtered_icon', 'missing', 'unreadable', 'unsafe_path', 'external_not_imported', 'unsupported_image_type'), 'unknown A1 resource state')
            if state != 'stored':
                continue  # Explicitly unavailable image, never fetched and never fabricated.
            name = safe_resource(entry.get('name'))
            require(check_hash(entry.get('sha256')) and isinstance(entry.get('media_type'), str), 'stored resource bytes hash/media_type missing')
            path = '/api/v1/sessions/'+identity['session_id']+'/attachments/'+identity['attachment_id']+'/resources/'+name
            url = urlsplit(entry.get('url', ''))
            require(not url.scheme and not url.netloc and not url.fragment and unquote(url.path) == path, 'resource URL not bound to frozen attachment')
            query = parse_qs(url.query, keep_blank_values=True)
            require(query == {k:[identity[v]] for k, v in (('version', 'source_hash'), ('attempt_id', 'attempt_id'), ('generation_id', 'generation_id'))}, 'resource URL generation/hash mismatch')
            descriptor = dict(name=name, sha256=entry['sha256'], media_type=entry['media_type'], etag_contract='A1 resource GET has no ETag; verify retained bytes SHA256')
            require(name not in seen or seen[name] == descriptor, 'duplicate resource identity conflict')
            if name not in seen:
                result.append(descriptor)
                seen[name] = descriptor
        return result

    def normalize(self, *, raw, spec, runtime, live=True, retain_unreviewed=False):
        raw = deepcopy(raw)
        validate_no_credentials(raw)
        index_hash = raw_index(raw)
        sid = raw['session']['id']
        rid = raw['run']['id']
        bind_json(raw, 'session', '/api/v1/sessions')
        bind_json(raw, 'upload', f'/api/v1/sessions/{sid}/attachments')
        bind_json(raw, 'attachment', f'/api/v1/sessions/{sid}/attachments/{raw["attachment"]["id"]}')
        bind_json(raw, 'submission', f'/api/v1/sessions/{sid}/questions')
        run = bind_json(raw, 'run', f'/api/v1/runs/{rid}')
        context = bind_json(raw, 'context', f'/api/v1/runs/{rid}/context')
        from live import SSECollector
        events = raw.get('events')
        require(isinstance(events,dict) and events.get('status_code') == 200, 'retained terminal SSE response missing')
        event_path = f'/api/v1/runs/{rid}/events'
        records = [r for r in raw['http_journal'] if r.get('path') == event_path and r.get('method') == 'GET']
        require(records and records[-1].get('status_code') == 200 and records[-1]['response_body_base64'] == events.get('body_base64'), 'SSE bytes not retained in HTTP journal')
        event_bytes = base64.b64decode(events['body_base64'],validate=True)
        require(digest(event_bytes) == events.get('sha256'), 'SSE body hash mismatch')
        parser = SSECollector(rid)
        parser.feed(event_bytes)
        require(parser.terminal and parser.session_id == sid, 'terminal SSE run/session unknown')
        terminal = parser.events[-1]
        terminal_state = terminal['envelope']['data'].get('run_state') if terminal['event'] == 'run_finished' else terminal['envelope']['data']['message'].get('run_state')
        require(terminal_state == run['run_state'] and parser.last_seq == run['last_seq'], 'terminal event differs from final run snapshot')
        require(events.get('events') == parser.events and events.get('terminal_seen') is True, 'parsed SSE differs from retained events')

        snapshot = raw['attachment']
        ident = attachment_identity(snapshot, response=True)
        require(ident['session_id'] == sid and snapshot['source_hash'] == spec['source_expectation']['sha256'], 'fixture/session identity mismatch')
        require(snapshot['filename'] == spec['source_expectation']['upload_filename'], 'uploaded filename mismatch')
        require(snapshot['format'] == spec['source_expectation']['format'], 'uploaded canonical format mismatch')
        require(snapshot['parser'] in ('lightweight','builtin','markitdown','mineru_cloud'), 'unknown attachment parser')
        require(snapshot['parser'] != 'mineru_cloud' or spec['extension'] not in ('docx','pptx'), 'closed DOCX/PPTX MinerU route')

        manifest, upload = raw['upload_manifest'], raw['upload']
        require(upload['request_id'] == manifest['request_id'] and len(upload['items']) == len(manifest['client_ids']) == 1, 'upload request/item identity mismatch')
        uploads = [r for r in raw['http_journal'] if r.get('method') == 'POST' and r.get('path') == f'/api/v1/sessions/{sid}/attachments']
        require(uploads and uploads[-1].get('request_content_type','').startswith('multipart/form-data; boundary='), 'raw multipart request/content type absent')
        from email.parser import BytesParser
        from email.policy import default
        upload_request = uploads[-1]
        message = BytesParser(policy=default).parsebytes(('Content-Type: '+upload_request['request_content_type']+chr(13)+chr(10)*2).encode()+base64.b64decode(upload_request['request_body_base64'],validate=True))
        parts = list(message.iter_parts())
        require(len(parts) == 2 and parts[0].get_param('name',header='content-disposition') == 'manifest' and parts[1].get_param('name',header='content-disposition') == 'files', 'unexpected multipart shape')
        require(json.loads(parts[0].get_payload(decode=True)) == manifest, 'upload manifest differs from retained request bytes')
        require(parts[1].get_filename() == snapshot['filename'] and digest(parts[1].get_payload(decode=True)) == ident['source_hash'], 'uploaded original bytes/hash/filename mismatch')
        item = upload['items'][0]
        require(item['client_id'] == manifest['client_ids'][0] and item.get('error') is None and item.get('attachment'), 'per-item upload failed')
        identity_equal(attachment_identity(item['attachment'], response=True), ident)
        require(run['session_id'] == sid and run['role'] == 'assistant' and run['run_state'] == 'succeeded', 'run incomplete or belongs to another session: '+str(run.get('run_state'))+' '+str(run.get('error',{}).get('code','')))
        require(raw['submission']['assistant_message']['id'] == rid and raw['submission']['assistant_message']['session_id'] == sid, 'submitted assistant run identity mismatch')
        question = raw['question']
        require(question['attachment_ids'] == [ident['attachment_id']] and question['knowledge_base_ids'] == [] and question['question'] == spec['question'], 'positive case submitted scope/question mismatch')
        posted = [r for r in raw['http_journal'] if r.get('path') == f'/api/v1/sessions/{sid}/questions' and r.get('method') == 'POST']
        require(posted and json.loads(base64.b64decode(posted[-1]['request_body_base64'], validate=True)) == question, 'question differs from retained request bytes')
        execution = run['execution_context']
        require(execution.get('version') == 2 and execution.get('mode') == 'attachment' and execution.get('knowledge_base_ids') == [] and execution.get('attachment_ids') == [ident['attachment_id']], 'execution scope/mode mismatch')
        selections = execution.get('attachment_selections')
        require(isinstance(selections, list) and len(selections) == 1, 'submitted attachment selection unknown')
        identity_equal(selections[0], ident)
        require(context['version'] == 2 and context['run_id'] == rid and context['mode'] == 'attachment' and context['state'] == 'frozen', 'wrong turn context version/run/mode/state')
        require(context['selected_attachment_ids'] == [ident['attachment_id']] and context['selected_knowledge_base_ids'] == [], 'context selection mismatch')
        require(run.get('turn_context') == context, 'run/context frozen snapshots differ')
        for key in ('retrieved', 'included', 'skipped', 'cited_ref_nos'):
            require(isinstance(context.get(key), list), 'separate '+key+' set required')
        observations = raw.get('observations')
        if not isinstance(observations, dict):
            raise ContractBlocked('run observations missing')
        require(observations.get('schema_version') == 1 and observations.get('profile') == PROFILE and observations.get('run_id') == rid, 'wrong observations profile/run')
        provenance = 'live_observation' if live else 'synthetic_observation'
        scope = dict(run_id=rid, session_id=sid, runtime=runtime, provenance=provenance)
        capture, count, model_hash = model_capture(observations, run_id=rid, session_id=sid, runtime=runtime, live=live)
        validate_prompt(context, capture)
        require(context['coverage'].get('prompt_messages_sha256') == capture['messages_sha256'], 'public context canonical prompt hash differs from model call')
        source = raw['source']
        identity_equal(source, ident)
        require(source['filename'] == snapshot['filename'] and source['format'] == snapshot['format'], 'source filename/format mismatch')
        source_records = [r for r in raw['http_journal'] if r.get('method') == 'GET' and urlsplit(r.get('path', '')).path == f'/api/v1/sessions/{sid}/attachments/{ident["attachment_id"]}/source']
        require(source_records and json.loads(base64.b64decode(source_records[-1]['response_body_base64'], validate=True)) == source, 'source does not match retained HTTP bytes')
        require(parse_qs(urlsplit(source_records[-1]['path']).query) == {k:[ident[v]] for k,v in (('version','source_hash'),('attempt_id','attempt_id'),('generation_id','generation_id'))}, 'source request not frozen to selection')
        bundles = []
        for blob in observations.get('source_context_receipts', []):
            value = scoped(blob, 'source_context', **scope)
            identity_equal(value, ident)
            bundles.append(value)
        if len(bundles) != 1:
            raise ContractBlocked('exact retained __context.json source bundle required; normalized full text cannot be guessed from unit concatenation')
        bundle = bundles[0]['bundle']
        require(isinstance(bundle.get('text'), str) and bundle.get('content_hash') == digest(bundle['text'].encode('utf-8')), 'normalized full-text body/hash mismatch')
        for key in ('units', 'segments', 'diagnostics', 'resources', 'manifest'):
            require(bundle.get(key) == source.get(key), 'HTTP source differs from retained bundle '+key)
        require(isinstance(bundle.get('locations'), list), 'bundle full-text locations absent')
        coverage, rule = coverage_projection(snapshot, source, bundle, warnings=bundles[0].get('warnings'))
        source['coverage'] = deepcopy(coverage)
        source['normalization_evidence'] = {k:deepcopy(bundle[k]) for k in ('text','content_hash','locations')}
        original = self._binary(raw['original'], raw, path=f'/api/v1/sessions/{sid}/attachments/{ident["attachment_id"]}/original')
        require(original['sha256'] == ident['source_hash'] and original.get('etag') == '"'+ident['source_hash']+'"', 'A1 original byte hash/strong ETag mismatch')
        resources = []
        descriptors = self.resource_descriptors(source)
        require(len(raw.get('resources', [])) == len(descriptors), 'stored resource bytes missing/extra')
        for descriptor in descriptors:
            matches = [v for v in raw['resources'] if v.get('name') == descriptor['name']]
            require(len(matches) == 1, 'resource bytes missing/duplicated')
            value = self._binary(matches[0], raw, path=f'/api/v1/sessions/{sid}/attachments/{ident["attachment_id"]}/resources/'+descriptor['name'])
            require(value['sha256'] == descriptor['sha256'], 'resource body differs from declared SHA256')
            require(value['response_headers'].get('Content-Type', '').split(';')[0] == descriptor['media_type'], 'resource media_type mismatch')
            resources.append(dict(value, **ident, name=descriptor['name'], evidence_kind='http_resource', etag_contract=descriptor['etag_contract']))
        known_names = {v['name'] for v in resources}
        for blob in observations.get('artifact_receipts', []):
            value = scoped(blob, 'artifact', **scope)
            identity_equal(value, ident)
            name = safe_resource(value['name'])
            data = blob_bytes(value)
            if name in known_names:
                retained = next(r for r in resources if r['name'] == name)
                require(retained['sha256'] == digest(data) and base64.b64decode(retained['body_base64'], validate=True) == data, 'artifact/resource bytes conflict')
                retained.setdefault('artifact_receipt_sha256s', []).append(blob['sha256'])
            else:
                resources.append(dict(**ident, name=name, sha256=digest(data), body_base64=value['body_base64'], computed_from_bytes=True, evidence_kind='coordinator_readonly_artifact', receipt_sha256=blob['sha256'], artifact_receipt_sha256s=[blob['sha256']]))
                known_names.add(name)
        expected = spec['source_expectation']
        if source.get('manifest'):
            for artifact in source['manifest'].get('derived', []):
                if artifact['filename'] not in known_names:
                    raise ContractBlocked('manifest derived artifact actual bytes absent: '+artifact['filename'])
        source['archive_member_hashes'] = self._archive_members(original, expected)
        validate_manifest(source, original, resources, expected)
        included = context['included']
        numbers = [r.get('ref_no') for r in included]
        require(numbers and all(type(n) is int and n > 0 for n in numbers) and len(numbers) == len(set(numbers)), 'global included ref_no invalid/duplicate')
        require(run.get('source_references') == included, 'run source_references differ from frozen included')
        for item in context['retrieved'] + included:
            identity_equal(item, ident)
            require(item.get('version') == 2 and item.get('source_kind') == 'attachment' and not item.get('document_id') and not item.get('knowledge_base_id'), 'attachment source kind/version/identity invalid')
            require(item.get('source_format') == source['format'] and item.get('filename') == source['filename'], 'reference file metadata mismatch')
            start, end = item.get('span_start'), item.get('span_end')
            require(type(start) is int and type(end) is int and 0 <= start < end <= len(bundle['text']), 'retrieved/included span out of bounds')
            body = bundle['text'][start:end]
            require(item.get('content_hash') == digest(body.encode('utf-8')), 'retrieved/included text hash mismatch')
            candidate_coverage = item.get('coverage',{})
            require(all(candidate_coverage.get(k) == v for k,v in coverage.items()), 'candidate parsing coverage differs from retained source')
            require(candidate_coverage.get('full_text_characters') == len(bundle['text']) and candidate_coverage.get('included_characters') == end-start and candidate_coverage.get('text_complete') == (start == 0 and end == len(bundle['text'])), 'candidate excerpt coverage mismatch')
            require(item.get('text_offset_basis') == 'normalized_full_text', 'retrieved offset basis unknown')
            candidate_locations = [loc for loc in bundle['locations'] if type(loc.get('start')) is int and type(loc.get('end')) is int and loc['start'] < end and loc['end'] > start]
            require(item.get('source_locations') == candidate_locations, 'retrieved/included locations differ from retained full-text mapping')
            partial = start != 0 or end != len(bundle['text'])
            status = ('partial' if partial else 'located') if candidate_locations else 'unavailable'
            precise = bool(candidate_locations) and not partial and not any(loc.get('partial') or loc.get('mapping') == 'region' for loc in candidate_locations)
            require(item.get('location_status') == status and item.get('precise_location') is precise, 'candidate location status/precision mismatch')
            for loc in candidate_locations:
                require(type(loc.get('start')) is int and type(loc.get('end')) is int and 0 <= loc['start'] < loc['end'] <= len(bundle['text']), 'candidate full-text location out of bounds')
                locator(loc)

            if 'actual_text' in item:
                require(item['actual_text'] == body, 'included text differs from candidate span')

        projected_refs = []
        for ref in included:
            require(any(all(ref.get(k) == item.get(k) for k in (*IDENTITY, 'content_hash', 'span_start', 'span_end')) for item in context['retrieved']), 'included span was never retrieved')
            require(ref['actual_text'] and any(ref['actual_text'] in m['content'] for m in context['prompt_messages']), 'included body absent from actual final prompt')
            result = deepcopy(ref)
            result['source_locations'] = project_locations(ref, source, bundle)
            validate_locations(result, source, expected)
            projected_refs.append(result)
        for skipped in context['skipped']:
            require(skipped.get('reason'), 'skipped source reason missing')
            if skipped.get('attachment_id'):
                require(skipped['attachment_id'] == ident['attachment_id'], 'skipped unselected attachment')
                if any(k in skipped for k in ('attempt_id','generation_id','source_hash')):
                    identity_equal(skipped,ident)
                if 'actual_text' in skipped:
                    a,b = skipped.get('span_start'),skipped.get('span_end')
                    require(type(a) is int and type(b) is int and 0 <= a < b <= len(bundle['text']) and skipped['actual_text'] == bundle['text'][a:b] and skipped.get('content_hash') == digest(skipped['actual_text'].encode('utf-8')), 'skipped text/body identity mismatch')

        cited = {int(n) for n in CITATION.findall(run['content'])}
        require(cited and cited == set(context['cited_ref_nos']) and cited <= set(numbers), 'answer citation numbers differ from frozen cited set')
        details = context['coverage'].get('attachments')
        require(isinstance(details, list) and len(details) == 1 and details[0]['attachment_id'] == ident['attachment_id'], 'context attachment coverage unknown')
        detail = details[0]
        require(detail.get('coverage') == coverage and detail.get('parsing_complete') == coverage['complete'], 'context parsing coverage differs from source')
        spans = sorted((r['span_start'], r['span_end']) for r in included)
        require(detail.get('included_spans') == [dict(start=a,end=b) for a,b in spans], 'context included coverage spans mismatch')
        cursor = 0
        for a,b in spans:
            if a > cursor:
                break
            cursor = max(cursor,b)
        complete = coverage['complete'] and cursor == len(bundle['text'])
        require(detail.get('complete') == complete and context['coverage'].get('complete') == complete, 'context falsely claims full-document coverage')
        retrieval = self._observation(observations, 'retrieval_receipt', 'retrieval', scope)
        counts = ('kb_retrieval_calls','embedding_calls','vector_search_calls')
        require(all(type(retrieval.get(k)) is int and retrieval[k] >= 0 for k in counts), 'unknown retrieval count; null is not zero')
        require(all(retrieval[k] == 0 for k in counts), 'KB[] run performed knowledge retrieval')
        database = self._observation(observations, 'database_receipt', 'database', scope)
        for phase in ('before','after'):
            for key in ('document_ids','hidden_kb_ids'):
                values = database.get(phase,{}).get(key)
                require(isinstance(values,list) and all(isinstance(v,str) and v for v in values) and len(values)==len(set(values)), 'unknown/invalid DB '+phase+' '+key)
        database['new_document_ids'] = sorted(set(database['after']['document_ids']) - set(database['before']['document_ids']))
        database['new_hidden_kb_ids'] = sorted(set(database['after']['hidden_kb_ids']) - set(database['before']['hidden_kb_ids']))
        require(not database['new_document_ids'] and not database['new_hidden_kb_ids'], 'attachment created Document/hiddenKB')
        review = None
        blockers = []
        if 'semantic_review_receipt' in observations:
            review = self._observation(observations, 'semantic_review_receipt', 'semantic_review', scope)
            require(review.get('verdict') in ('pass','fail','blocked') and review.get('reviewer') and review.get('notes'), 'semantic review incomplete')
        elif retain_unreviewed:
            blockers.append('semantic_review_receipt missing; unknown observation cannot be fabricated')
        else:
            raise ContractBlocked('semantic_review_receipt missing; unknown observation cannot be fabricated')
        context['included'] = projected_refs
        context['truncated'] = not complete
        result = dict(case_id=spec['id'], extension=spec['extension'], provenance='live_http' if live else 'synthetic_wire_fixture',
            status='completed', input_kind='parsed_text', run_id=rid, model_calls=dict(main_model=count, synthetic=not live),
            attachment=dict(**ident, parse_status=snapshot['parse_status'], parser=snapshot['parser'], coverage=coverage),
            submitted_selection={k:selections[0][k] for k in IDENTITY}, source=source, context=context, prompt_capture=capture,
            answer_state=run['run_state'], answer=run['content'], source_references=projected_refs, original=original, resources=resources,
            claims_full_document=context['coverage'].get('task') == 'full_text', raw_evidence_index_sha256=index_hash,
            model_call_receipt_sha256=model_hash, retrieval_observation=retrieval, database_observation=database, acceptance_blockers=blockers,
            adapter_projection=dict(contract_id=self.contract_id,coverage_rule=rule,source_offsets='normalized_full_text Unicode -> excerpt-relative + unit-relative exact slices',
                source_context_receipt_sha256=observations['source_context_receipts'][0]['sha256'],wire_context_sha256=digest(canonical_bytes(raw['context']))))
        if review is not None:
            result['semantic_review'] = review
        validate_no_credentials(result)
        return result

    @staticmethod
    def _observation(observations, key, kind, scope):
        if key not in observations:
            raise ContractBlocked(key+' missing; unknown observation cannot be fabricated')
        value = scoped(observations[key], kind, **scope)
        value['evidence_sha256'] = observations[key]['sha256']
        return value

    @staticmethod
    def _binary(value, raw, *, path):
        data = base64.b64decode(value.get('body_base64',''), validate=True)
        require(value.get('status_code') == 200 and value.get('sha256') == digest(data), 'binary retained bytes/status/hash mismatch')
        matches = [r for r in raw['http_journal'] if r.get('method') == 'GET' and unquote(urlsplit(r.get('path','')).path) == path]
        require(matches and matches[-1].get('status_code') == 200 and matches[-1]['response_sha256'] == digest(data) and matches[-1]['response_body_base64'] == value['body_base64'], 'binary bytes absent from raw HTTP journal')
        require(matches[-1]['response_headers'] == value.get('response_headers'), 'binary response metadata differs from raw HTTP')
        require(value.get('etag') == value['response_headers'].get('ETag'), 'binary ETag differs from actual response header')

        identity = attachment_identity(raw['source'])
        query = parse_qs(urlsplit(matches[-1]['path']).query)
        expected = {'version':[identity['source_hash']]}
        if '/resources/' in path:
            expected.update(attempt_id=[identity['attempt_id']],generation_id=[identity['generation_id']])
        require(query == expected, 'binary request identity/version mismatch')
        return dict(status_code=200,sha256=digest(data),body_base64=value['body_base64'],computed_from_bytes=True,
            etag=value.get('etag'),response_headers=deepcopy(value['response_headers']))

    @staticmethod
    def _archive_members(original, expectation):
        expected = expectation.get('archive_member_hashes', {})
        if not expected:
            return {}
        from io import BytesIO
        from zipfile import ZipFile, is_zipfile
        data = base64.b64decode(original['body_base64'], validate=True)
        members = {}
        if is_zipfile(BytesIO(data)):
            with ZipFile(BytesIO(data)) as archive:
                require(len(archive.namelist()) == len(set(archive.namelist())), 'duplicate original archive members')
                for name in expected:
                    info = archive.getinfo(safe_resource(name))
                    require(info.file_size <= 32*1024*1024, 'archive member byte budget exceeded')
                    require(not info.flag_bits & 1 and info.file_size <= max(1048576,info.compress_size*300), 'archive member encrypted/expansion budget exceeded')
                    members[name] = digest(archive.read(info))
        elif expectation['extension'] == 'mhtml':
            import email
            from email.policy import default
            index = 0
            for part in email.message_from_bytes(data, policy=default).walk():
                if part.is_multipart():
                    continue
                index += 1
                ext = {'image/png':'png','text/html':'html'}.get(part.get_content_type())
                if ext:
                    members['mime/part-'+str(index).zfill(4)+'.'+ext] = digest(part.get_payload(decode=True))
        else:
            raise ContractBlocked('unknown original archive member verification shape')
        require(all(members.get(k) == v for k,v in expected.items()), 'original archive member bytes/hash mismatch')
        return members
