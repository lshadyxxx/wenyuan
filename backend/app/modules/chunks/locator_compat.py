"""Read-only compatibility for builtin-v1 DOCX's one-based block locators.

Resolve the draft's own attempt, never the document's current parser. Stored
revisions, checks and frozen messages stay unchanged. Unknown versions are not
shifted. New responses carry an explicit coordinate marker to avoid double shifts.
"""
from copy import deepcopy

from app.modules.ingestion.models import ParsingAttempt


async def legacy_docx_blocks(session, document, drafts):
    return bool(drafts and await legacy_docx_attempt(session, document, drafts.attempt_id))


async def legacy_docx_attempt(session, document, attempt_id):
    if document.format != 'docx':
        return False
    attempt = await session.get(ParsingAttempt, attempt_id)
    return bool(attempt and attempt.parser == 'builtin' and
        attempt.config_snapshot.get('parser_runtime', {}).get('adapter_version') == 'builtin-v1')


def corrected_locations(locations):
    result = deepcopy(locations)
    for location in result:
        locator = location.get('locator') or {}
        index = locator.get('block_index')
        if locator.get('kind') == 'block' and type(index) is int and index > 0:
            locator['block_index'] = index - 1
    return result


async def project_references(session, references):
    """Project frozen references by their revision/attempt, without DB writes."""
    from uuid import UUID
    from sqlalchemy import select
    from app.modules.chunks.models import Chunk, ChunkRevision, DraftSet
    from app.modules.documents.models import Document

    result = deepcopy(references)
    identifiers = set()
    for ref in result:
        if ref.get('source_format') != 'docx' or ref.get('docx_block_index_base') == 0:
            continue
        for part in ref.get('segments') or [ref]:
            try:
                identifiers.add(UUID(part['revision_id']))
            except (KeyError, ValueError, TypeError):
                pass
    if not identifiers:
        return result
    rows = (await session.execute(select(ChunkRevision.id, Document.format, ParsingAttempt.parser,
        ParsingAttempt.config_snapshot).join(Chunk, Chunk.id == ChunkRevision.chunk_id)
        .join(DraftSet, DraftSet.id == Chunk.draft_set_id)
        .join(Document, Document.id == DraftSet.document_id)
        .join(ParsingAttempt, ParsingAttempt.id == DraftSet.attempt_id)
        .where(ChunkRevision.id.in_(identifiers)))).all()
    legacy = {str(identifier) for identifier, format, engine, snapshot in rows
        if format == 'docx' and engine == 'builtin' and
        snapshot.get('parser_runtime', {}).get('adapter_version') == 'builtin-v1'}
    for ref in result:
        if ref.get('source_format') != 'docx' or ref.get('docx_block_index_base') == 0:
            continue
        parts = ref.get('segments') or [ref]
        changed = False
        for part in parts:
            if part.get('revision_id') in legacy:
                part['source_locations'] = corrected_locations(part.get('source_locations', []))
                changed = True
        if changed:
            if ref.get('segments'):
                # A group belongs to one draft. Preserve its original structural
                # deduplication and offsets rather than rebuilding from row spans.
                if all(part.get('revision_id') in legacy for part in parts):
                    ref['source_locations'] = corrected_locations(ref.get('source_locations', []))
                else:
                    # Missing provenance cannot establish one coordinate system.
                    ref['source_locations'] = []
                    ref['location_status'] = 'partial'
            ref['docx_block_index_base'] = 0
    return result


async def project_message(session, message):
    from app.modules.conversations.views import MessageResponse
    result = MessageResponse.model_validate(message)
    result.knowledge_references = await project_references(session, result.knowledge_references)
    result.source_references = await project_sources(session, result.source_references)
    if result.turn_context:
        result.turn_context = deepcopy(result.turn_context)
        for private_key in ('skill_resume','skill_operations'):
            result.turn_context.pop(private_key,None)
        for key in ("retrieved", "included"):
            result.turn_context[key] = await project_sources(session, result.turn_context.get(key, []))
    if result.role == 'user':
        from sqlalchemy import select
        from app.modules.memory.models import MemoryReceipt
        from app.modules.memory.service import receipt_view
        receipt = await session.scalar(select(MemoryReceipt).where(MemoryReceipt.message_id == result.id))
        if receipt is not None:
            value = receipt_view(receipt)
            result.memory_receipt = {key: (str(item) if key in ('id', 'message_id') else
                item.isoformat() if key in ('created_at', 'updated_at') and item is not None else item)
                for key, item in value.items()}
    return result


async def project_sources(session, references):
    """Project only KB coordinates; attachments already freeze their own basis."""
    result = deepcopy(references)
    indices = [i for i, ref in enumerate(result) if ref.get('source_kind') == 'knowledge_base']
    projected = await project_references(session, [result[i] for i in indices])
    for i, ref in zip(indices, projected):
        result[i] = ref
    return result
