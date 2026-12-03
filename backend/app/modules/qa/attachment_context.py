"""Attachment scope identity and local lexical evidence selection, without embeddings."""
from copy import deepcopy
import hashlib
import json
import re
from uuid import UUID

from sqlalchemy import select

from app.core.errors import ApiError
from app.core.qa_errors import QAFailure
from app.modules.attachments import service as attachments
from app.modules.attachments.models import AttachmentAttempt, AttachmentGeneration


async def freeze_selection(db, sid, ids, settings):
    if not ids:
        return []
    attachments.enabled(settings)
    rows = await attachments.validate_attachment_scope(db, sid, [UUID(value) for value in ids])
    result = []
    for item in rows:
        attempt = await db.get(AttachmentAttempt, item.current_attempt_id) if item.current_attempt_id else None
        generation = await db.get(AttachmentGeneration, item.current_generation_id) if item.current_generation_id else None
        if not attempt or not generation or attempt.attachment_id != item.id or (generation.attachment_id,
                generation.attempt_id, generation.source_hash) != (item.id, attempt.id, item.source_hash):
            raise ApiError(409, 'source_version_mismatch', '附件解析身份不完整，请重新选择附件。')
        result.append(dict(source_kind='attachment', attachment_id=str(item.id), session_id=str(sid),
            filename=item.filename, source_format=item.format, source_hash=item.source_hash,
            attempt_id=str(attempt.id), generation_id=str(generation.id),
            expires_at=item.expires_at.isoformat(), parse_status=item.parse_status))
    return result


def verify_collection(collection, selections):
    expected = {row['attachment_id']: row for row in selections}
    seen = set()
    for candidate in collection.candidates:
        key = str(candidate.attachment_id)
        item = expected.get(key)
        if not item or key in seen or any(str(getattr(candidate, field)) != item[field]
                for field in ('session_id', 'attempt_id', 'generation_id', 'source_hash')) or (item and
                    (candidate.filename != item['filename'] or candidate.format != item['source_format'])):
            raise QAFailure('attachment_identity_changed', '附件返回的尝试、代次或原件身份与提交时不同，请重新发起问题。')
        if not candidate.text.strip() or candidate.content_hash != hashlib.sha256(candidate.text.encode('utf-8')).hexdigest():
            raise QAFailure('attachment_content_changed', '附件文字校验失败，请重新发起问题。')
        seen.add(key)
    skipped = {str(item.attachment_id) for item in collection.skipped}
    if len(skipped) != len(collection.skipped) or not skipped <= expected.keys() or skipped & seen or seen | skipped != expected.keys():
        raise QAFailure('attachment_identity_changed', '附件采集集合与提交时不同，请重新发起问题。')
    return collection


async def revalidate_candidates(db, settings, sid, candidates):
    """Re-read pinned artifact bytes inside the same final qualification snapshot."""
    if not candidates:
        return
    from app.integrations.minio import MinioObjectStore
    import asyncio
    store = await asyncio.to_thread(MinioObjectStore, settings)
    try:
        for candidate in candidates:
            try:
                item = await attachments.attachment(db, UUID(sid), candidate.attachment_id)
                if (item.current_attempt_id, item.current_generation_id, item.source_hash,
                        item.filename, item.format) != (candidate.attempt_id, candidate.generation_id,
                        candidate.source_hash, candidate.filename, candidate.format):
                    raise ValueError('attachment_identity_changed')
                generation = await attachments.resolve_generation(db, item, candidate.source_hash,
                    candidate.attempt_id, candidate.generation_id)
                bundle = await attachments.read_bundle(db, store, generation)
                if (bundle.get('text') != candidate.text or bundle.get('content_hash') != candidate.content_hash
                        or hashlib.sha256(candidate.text.encode()).hexdigest() != candidate.content_hash
                        or bundle.get('locations') != candidate.source_locations
                        or bundle.get('units', []) != candidate.units
                        or bundle.get('segments', []) != candidate.segments
                        or generation.coverage != candidate.coverage.model_dump(mode='json')):
                    raise ValueError('attachment_content_changed')
            except (ApiError, ValueError, KeyError):
                raise QAFailure('evidence_changed', '附件身份、解析正文或覆盖状态已变化，请重新选择资料。') from None
    finally:
        await asyncio.to_thread(store.close)


def terms(text):
    text = text.casefold()
    words = re.findall(r'[a-z0-9_]+', text)
    for part in re.findall(r'[一-鿿]+', text):
        words.extend(part[i:i+2] for i in range(max(1, len(part)-1)))
    return set(words)


def relevance(query, text):
    tokens = terms(query)
    return len(tokens & terms(text)) / max(1, len(tokens))


def task_kind(question):
    if re.search(r'全文|整篇|整份|全部内容|完整总结|穷尽|总结|概括|full[ -]?text|entire|whole document|summari[sz]e', question, re.I):
        return 'full_text'
    if re.search(r'比较|对比|差异|异同|compare|comparison|versus|vs', question, re.I):
        return 'comparison'
    return 'focused'


def candidate_spans(candidate, question, limit=1200, *, full_document=False):
    """Keep exact normalized full-text offsets, never claim original file bytes."""
    if full_document or task_kind(question) == 'full_text' or len(candidate.text) <= limit:
        spans = [(0, len(candidate.text))]
    else:
        spans = [(start, min(start + limit, len(candidate.text))) for start in range(0, len(candidate.text), limit)]
    return [_span_reference(candidate, start, end) for start, end in spans]


def _span_reference(candidate, start, end):
    text = candidate.text[start:end]
    locations = [deepcopy(loc) for loc in candidate.source_locations
        if isinstance(loc.get('start'), int) and isinstance(loc.get('end'), int)
        and loc['start'] < end and loc['end'] > start]
    partial = start != 0 or end != len(candidate.text)
    return dict(source_kind='attachment', attachment_id=str(candidate.attachment_id),
        session_id=str(candidate.session_id), filename=candidate.filename, source_format=candidate.format,
        source_hash=candidate.source_hash, attempt_id=str(candidate.attempt_id), generation_id=str(candidate.generation_id),
        actual_text=text, content_hash=hashlib.sha256(text.encode('utf-8')).hexdigest(),
        source_locations=locations, location_status=('partial' if partial else 'located') if locations else 'unavailable',
        precise_location=bool(locations) and not partial and not any(loc.get('partial') or loc.get('mapping') == 'region' for loc in locations),
        text_offset_basis='normalized_full_text', span_start=start, span_end=end,
        coverage={**candidate.coverage.model_dump(mode='json'), 'text_complete': not partial,
            'full_text_characters': len(candidate.text), 'included_characters': end-start},
        version=2)


def _section_key(value):
    return re.sub(r'\s+', '', value).casefold()


def _headings(candidate):
    # Only explicit ATX headings or standalone chapter-labelled lines; never pages.
    headings, offset, fence = [], 0, None
    for line in candidate.text.splitlines(keepends=True):
        body = line.rstrip(chr(13) + chr(10))
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', body)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
        elif fence is None:
            atx = re.fullmatch(r' {0,3}(#{1,6})[ 	]+(.+?)(?:[ 	]+#+)?[ 	]*', body)
            chapter = re.match(r'^第\s*[0-9一二三四五六七八九十百零〇两]+\s*章(?:\s|[：:]|$)', body.strip())
            if atx or chapter:
                title = atx.group(2) if atx else body.strip()
                inline = re.match(r'^第\s*[0-9一二三四五六七八九十百零〇两]+\s*章[ \t]*[：:]', body) if not atx else None
                headings.append(dict(title=title, start=offset, heading_end=offset+len(body),
                    body_start=offset+inline.end() if inline else offset+len(line),
                    level=len(atx.group(1)) if atx else 1))
        offset += len(line)
    return headings


def _located_heading(candidate, heading):
    from app.processing.normalization.source import source_locator, visible
    for loc in candidate.source_locations:
        if (type(loc.get('start')) is not int or type(loc.get('end')) is not int
                or loc['start'] > heading['start'] or loc['end'] < heading['heading_end']
                or loc.get('partial') or loc.get('mapping') != 'exact'):
            continue
        try:
            locator = source_locator(loc).model_dump(exclude_none=True)
        except (ValueError, TypeError):
            continue
        if any(unit.get('locator') == locator and visible(heading['title'])[0] in visible(unit.get('text', ''))[0]
                for unit in candidate.units):
            return True
    return False


def _mapped_text(candidate, start, end):
    """Whitespace between exact source units is allowed; unexplained body is not."""
    from app.processing.normalization.source import source_locator
    intervals = []
    for loc in candidate.source_locations:
        left, right = loc.get('start'), loc.get('end')
        if (type(left) is not int or type(right) is not int or left < 0 or right > len(candidate.text)
                or right <= left or loc.get('mapping') != 'exact' or loc.get('partial')):
            continue
        try:
            locator = source_locator(loc).model_dump(exclude_none=True)
        except (ValueError, TypeError):
            continue
        if not any(segment.get('locator') == locator and segment.get('status') == 'ok'
                and segment.get('provider_status') != 'unverified' for segment in candidate.segments):
            continue
        intervals.append((max(start, left), min(end, right)))
    cursor = start
    for left, right in sorted(intervals):
        if right <= cursor:
            continue
        if candidate.text[cursor:left].strip():
            return False
        cursor = max(cursor, right)
    return not candidate.text[cursor:end].strip()


def select_named_sections(candidates, selections, sections):
    """Resolve source-backed headings before budgeting; never substitute whole text."""
    scope = dict(requested_sections=list(sections), resolved=[], gaps=[])
    references = []
    by_id = {str(item.attachment_id): item for item in candidates}
    for selection in selections:
        aid = selection['attachment_id']
        candidate = by_id.get(aid)
        if candidate is None or not candidate.coverage.complete:
            scope['gaps'].append(dict(attachment_id=aid, reason='section_source_incomplete'))
            continue
        headings = _headings(candidate)
        chosen = []
        for requested in sections:
            key = _section_key(requested)
            matches = [(index, item) for index, item in enumerate(headings)
                if _section_key(item['title']) == key or
                (re.fullmatch(r'第[0-9一二三四五六七八九十百零〇两]+章', key)
                 and (label := re.match(r'第\s*[0-9一二三四五六七八九十百零〇两]+\s*章(?:\s|[：:]|$)', item['title']))
                 and _section_key(label.group().rstrip('：:')) == key)]
            if len(matches) != 1:
                scope['gaps'].append(dict(attachment_id=aid, section=requested, reason='section_missing_or_ambiguous'))
                continue
            index, heading = matches[0]
            following = next((item for item in headings[index+1:] if item['level'] <= heading['level']), None)
            end = following['start'] if following else len(candidate.text)
            if (not _located_heading(candidate, heading) or
                    (following and not _located_heading(candidate, following)) or
                    not candidate.text[heading['body_start']:end].strip() or
                    not _mapped_text(candidate, heading['start'], end)):
                scope['gaps'].append(dict(attachment_id=aid, section=requested, reason='section_boundary_unverified'))
                continue
            ref = _span_reference(candidate, heading['start'], end)
            ref['section'] = dict(requested=requested, title=heading['title'], level=heading['level'])
            ref['full_text_hash'] = candidate.content_hash
            chosen.append(ref)
        for ref in sorted(chosen, key=lambda item: item['span_start']):
            references.append(ref)
            scope['resolved'].append({key: deepcopy(ref[key]) for key in (
                'attachment_id', 'source_hash', 'attempt_id', 'generation_id', 'content_hash',
                'span_start', 'span_end', 'text_offset_basis', 'full_text_hash', 'section')})
    return references, scope


def section_coverage(scope, included):
    resolved = scope['resolved']
    included_keys = {(ref.get('attachment_id'), ref.get('span_start'), ref.get('span_end'), ref.get('content_hash'))
        for ref in included}
    missing = [ref for ref in resolved if (ref['attachment_id'], ref['span_start'], ref['span_end'], ref['content_hash'])
        not in included_keys]
    complete = bool(resolved) and not scope['gaps'] and not missing
    coverage = {**deepcopy(scope), 'complete': complete, 'omitted_ranges': deepcopy(missing),
        'manifest_sha256': hashlib.sha256(json.dumps(resolved, ensure_ascii=False,
            sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()}
    return coverage


def describe_source(reference):
    """Retrieval metadata is distinct from included body and cited references."""
    return {key: deepcopy(value) for key, value in reference.items() if key not in ('actual_text', 'segments')}


def coverage_result(*, question, selections, candidates, included, skipped, kb_ids, section_scope=None, full_document=False):
    by_id = {str(candidate.attachment_id): candidate for candidate in candidates}
    details, notices = [], []
    for selection in selections:
        aid = selection['attachment_id']
        candidate = by_id.get(aid)
        spans = sorted((ref['span_start'], ref['span_end']) for ref in included if ref.get('attachment_id') == aid)
        cursor = 0
        for start, end in spans:
            if start > cursor:
                break
            cursor = max(cursor, end)
        complete = bool(candidate and candidate.coverage.complete and cursor == len(candidate.text))
        detail = dict(attachment_id=aid, filename=selection['filename'], complete=complete,
            parsing_complete=bool(candidate and candidate.coverage.complete),
            included_spans=[{'start': start, 'end': end} for start, end in spans],
            coverage=candidate.coverage.model_dump(mode='json') if candidate else {})
        details.append(detail)
        if not candidate:
            reason = next((item.get('reason', 'unavailable') for item in skipped if item.get('attachment_id') == aid), 'unavailable')
            text = '已完成识别，未发现可提取文字' if reason == 'no_text_content' else '本轮未取得可用文字'
            notices.append(f"附件《{selection['filename']}》{text}（{reason}），未读取该附件内容。")
        elif not complete:
            notices.append(f"附件《{selection['filename']}》只取得或采用部分内容；解析缺失单位：{candidate.coverage.missing}；覆盖限制：{candidate.coverage.limitations}。不能据此声称已阅读全文。")
    if section_scope is not None:
        scoped = section_coverage(section_scope, included)
        complete = scoped['complete']
        notices = ['本轮仅采用指定章节；不表示已阅读全文。'] if complete else [
            '指定章节缺失、边界无法核验、解析不完整或未完整纳入预算；未发送正文给回答模型。']
        answer = '' if complete else '本轮无法完成指定章节分析（coverage_gap）。请确认章节标题、补充完整资料或缩小范围。'
        return dict(complete=False, requested_scope_complete=complete, task='named_sections',
            sections=scoped, attachments=details, limitations=notices,
            history_role='reference_resolution_only', offset_basis='normalized_full_text'), notices, answer
    kind = 'full_text' if full_document else task_kind(question)
    all_complete = all(detail['complete'] for detail in details) and bool(details) and not kb_ids
    included_aids = {ref.get('attachment_id') for ref in included if ref.get('source_kind') == 'attachment'}
    included_kbs = {ref.get('knowledge_base_id') for ref in included if ref.get('source_kind') == 'knowledge_base'}
    if kb_ids and not included_kbs:
        notices.append('所选知识库本轮没有可用证据。')
    for kb in kb_ids:
        if kb not in included_kbs:
            notices.append('未采用所选知识库：' + kb + '。')
    answer = ''
    if kind == 'full_text' and (selections or kb_ids) and not all_complete:
        answer = '本轮无法完成全文分析：所选资料未全部完整解析并纳入上下文预算。请缩小范围，等待解析完成或重新上传缺失资料。'
    elif kind == 'comparison' and (selections or kb_ids) and (any(not detail['complete'] for detail in details)
            or any(kb not in included_kbs for kb in kb_ids)
            or len(included_aids) + len({ref.get('document_id') for ref in included if ref.get('source_kind') == 'knowledge_base'}) < 2):
        answer = '本轮无法完成比较：比较所需的至少一方资料缺失或覆盖不足，不能根据单边资料给出完整比较结论。'
    elif selections and not included_aids and not included_kbs:
        reasons = {item.get('reason') for item in skipped}
        guidance = '请确认原件包含可提取文字或重新上传。' if reasons == {'no_text_content'} else '请等待解析完成；原件过期或缺失时请重新上传。'
        answer = '本轮没有取得可用于回答的附件内容，依据不足，无法判断文件中的事实。' + guidance
    elif not included and kb_ids:
        answer = '当前知识库中没有可用于回答此问题的合格证据。请先确认并完成相关分块索引，或补充更具体的问题。'
    if answer and notices:
        answer += chr(10) + chr(10).join(notices)
    return {'complete': all_complete, 'task': kind, 'attachments': details,
        'limitations': notices, 'history_role': 'reference_resolution_only',
        'offset_basis': 'normalized_full_text'}, notices, answer
