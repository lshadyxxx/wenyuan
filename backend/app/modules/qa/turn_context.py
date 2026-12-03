"""Exact logical model input, committed before generation; legacy reads never write."""
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import json

from app.modules.attachments.contracts import TurnContext, read_execution_context


def logical_messages(messages):
    roles = {'human': 'user', 'ai': 'assistant', 'system': 'system'}
    result = []
    for message in messages:
        role = roles[message.type]
        if not isinstance(message.content, str):
            raise ValueError('Only logical text messages are supported')
        result.append({'role': role, 'content': message.content})
    return result


def messages_hash(messages):
    return hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def model_messages(messages):
    from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
    types = {'system': SystemMessage, 'user': HumanMessage, 'assistant': AIMessage}
    return [types[item['role']](content=item['content']) for item in messages]


def pending(run_id, execution_context):
    execution = read_execution_context(execution_context)
    return TurnContext(run_id=run_id, mode=execution['mode'],
        selected_knowledge_base_ids=execution['knowledge_base_ids'],
        selected_attachment_ids=execution['attachment_ids']).model_dump(mode='json')


def freeze_turn_context(message, *, retrieved, included, skipped, messages, coverage):
    if (message.turn_context or {}).get('state') == 'frozen':
        raise ValueError('Turn context is immutable after freezing')
    context = pending(message.id, message.execution_context)
    context.update(state='frozen', retrieved=deepcopy(retrieved), included=deepcopy(included),
        skipped=deepcopy(skipped), prompt_messages=deepcopy(messages),
        coverage={**coverage, 'prompt_messages_sha256': messages_hash(messages)},
        frozen_at=datetime.now(UTC).isoformat())
    context = TurnContext.model_validate(context).model_dump(mode='json')
    message.turn_context = context
    return context


def append_citations(message, numbers):
    context = deepcopy(message.turn_context or {})
    if context.get('state') == 'frozen':
        context['cited_ref_nos'] = sorted(set(context.get('cited_ref_nos', [])) | set(numbers))
        message.turn_context = context
    return context


async def get_context(db, run_id):
    from app.modules.qa.service import get_run
    from app.modules.chunks.locator_compat import project_sources
    message = await get_run(db, run_id)
    context = deepcopy(message.turn_context) if message.turn_context else pending(message.id, message.execution_context)
    for private_key in ('skill_resume','skill_operations'):
        context.pop(private_key,None)
    if not message.turn_context:
        # We cannot reconstruct what an old model actually received.
        context['coverage'] = {'legacy_context_unavailable': True, 'complete': False}
    for key in ('retrieved', 'included'):
        context[key] = await project_sources(db, context[key])
    return context
